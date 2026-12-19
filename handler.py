# handler.py
import json
import hashlib
import hmac
import re
import datetime
import decimal
import statistics
import urllib.parse
from typing import Dict, Any, List, Optional

# Optional live API sync
try:
    import httpx  # type: ignore
except Exception:
    httpx = None  # pragma: no cover


# --------------------------------------------------------------------------- #
# Helper utilities
# --------------------------------------------------------------------------- #
def _validate_payload(payload: Dict[str, Any]) -> None:
    """Ensure required keys exist and have correct types."""
    required = {
        "deal_value_usd": (int, float),
        "days_in_stage": int,
        "stage_name": str,
        "last_activity_type": str,
        "competitor_involved": bool,
        "decision_maker_engaged": bool,
    }
    for key, types in required.items():
        if key not in payload:
            raise ValueError(f"Missing required key: {key}")
        if not isinstance(payload[key], types):
            raise TypeError(f"Key {key} must be of type {types}")


def _mod11_cnpj(cnpj: str) -> int:
    """Calculate mod‑11 check digit for a CNPJ (14 digits)."""
    cnpj = re.sub(r"\D", "", cnpj)
    if len(cnpj) != 14:
        raise ValueError("CNPJ must have 14 digits")
    weights = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    total = sum(int(d) * w for d, w in zip(cnpj[:12], weights))
    mod = total % 11
    return 0 if mod < 2 else 11 - mod


def _crc16_ccitt(data: bytes) -> int:
    """Compute CRC‑16‑CCITT (0x1021) over data."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = (crc << 1) ^ 0x1021 if crc & 0x8000 else crc << 1
            crc &= 0xFFFF
    return crc


def _hmac_verify(message: bytes, key: bytes, signature: str) -> bool:
    """Verify HMAC‑SHA256 signature."""
    expected = hmac.new(key, message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def _hubspot_api_client(access_token: str) -> Optional["httpx.Client"]:
    """Return an authenticated HubSpot client if httpx is available."""
    if httpx is None:
        return None
    return httpx.Client(
        base_url="https://api.hubapi.com",
        headers={"Authorization": f"Bearer {access_token}"},
    )


# --------------------------------------------------------------------------- #
# Domain logic
# --------------------------------------------------------------------------- #
def _calculate_stagnation_risk(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Compute a risk score (0‑100) based on deal attributes."""
    days = payload["days_in_stage"]
    value = decimal.Decimal(str(payload["deal_value_usd"]))
    competitor = payload["competitor_involved"]
    decision = payload["decision_maker_engaged"]
    activity = payload["last_activity_type"].lower()

    # Base risk from days in stage
    risk = min(100, days * 2)

    # Value weighting
    if value > 20000:
        risk += 10
    elif value < 5000:
        risk += 5

    # Competitor presence increases risk
    if competitor:
        risk += 15

    # Decision maker engagement reduces risk
    if decision:
        risk -= 10

    # Activity type adjustment
    if activity in {"email opened", "call made"}:
        risk -= 5
    elif activity in {"email bounced", "call missed"}:
        risk += 5

    risk = max(0, min(100, risk))
    return {
        "risk_score": risk,
        "risk_breakdown": {
            "days_factor": days * 2,
            "value_factor": 10 if value > 20000 else 5 if value < 5000 else 0,
            "competitor_factor": 15 if competitor else 0,
            "decision_factor": -10 if decision else 0,
            "activity_factor": -5 if activity in {"email opened", "call made"} else 5 if activity in {"email bounced", "call missed"} else 0,
        },
    }


def _generate_rescue_script(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Return a short, actionable script for the sales rep."""
    stage = payload["stage_name"]
    competitor = payload["competitor_involved"]
    decision = payload["decision_maker_engaged"]
    activity = payload["last_activity_type"]

    script_lines = [
        f"Hi, I noticed your deal is currently in '{stage}'.",
        f"Last activity: {activity}.",
    ]

    if competitor:
        script_lines.append("You have a competitor involved. Consider highlighting unique value.")
    if not decision:
        script_lines.append("Decision maker hasn't engaged yet. Try scheduling a quick call.")
    script_lines.append("Ask for next steps and set a follow‑up reminder.")

    return {"rescue_script": "\n".join(script_lines)}


def _export_pipeline_health_report(deals: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Aggregate metrics across multiple deals."""
    if not deals:
        return {"total_deals": 0, "average_risk": 0, "stagnant_deals": 0}

    risks = [d["risk_score"] for d in deals]
    avg_risk = statistics.mean(risks)
    stagnant = sum(1 for r in risks if r > 70)

    return {
        "total_deals": len(deals),
        "average_risk": round(avg_risk, 2),
        "stagnant_deals": stagnant,
        "risk_distribution": {
            "low": sum(1 for r in risks if r < 30),
            "medium": sum(1 for r in risks if 30 <= r <= 70),
            "high": stagnant,
        },
    }


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def execute_action(action: str, payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """
    Execute a marketplace action.

    Parameters
    ----------
    action : str
        One of ["calculate_stagnation_risk", "generate_rescue_script",
        "export_pipeline_health_report"].
    payload : dict
        Deal data.
    tenant_ctx : dict
        Context containing tenant info, e.g. access_token.

    Returns
    -------
    dict
        Result of the action with computed fields.
    """
    _validate_payload(payload)

    result: Dict[str, Any] = {}
    if action == "calculate_stagnation_risk":
        result = _calculate_stagnation_risk(payload)
    elif action == "generate_rescue_script":
        result = _generate_rescue_script(payload)
    elif action == "export_pipeline_health_report":
        # For demo, treat payload as a list of one deal
        result = _export_pipeline_health_report([_calculate_stagnation_risk(payload)])
    else:
        # Default to risk calculation
        result = _calculate_stagnation_risk(payload)

    # Optional API sync placeholder
    access_token = tenant_ctx.get("access_token")
    if access_token:
        client = _hubspot_api_client(access_token)
        if client:
            # Example: POST risk to a custom endpoint (mocked)
            try:
                client.post("/crm/v3/objects/custom_risk", json=result)
                result["api_sync"] = {"status": "queued"}
            except Exception:
                result["api_sync"] = {"status": "failed"}
        else:
            result["api_sync"] = {"status": "client_unavailable"}

    return result


def handle_webhook(event_type: str, payload: Dict[str, Any], tenant_ctx: Dict[str, Any]) -> Dict[str, Any]:
    """
    Handle incoming HubSpot webhook events.

    Parameters
    ----------
    event_type : str
        HubSpot event type, e.g. "deal.creation", "invoice.payment_failed".
    payload : dict
        Event payload.
    tenant_ctx : dict
        Tenant context.

    Returns
    -------
    dict
        Structured response indicating handling status.
    """
    action_map = {
        "deal.creation": "calculate_stagnation_risk",
        "deal.update": "generate_rescue_script",
        "deal.dealstagechanged": "calculate_stagnation_risk",
        "invoice.payment_failed": "calculate_stagnation_risk",
        "order.created": "export_pipeline_health_report",
    }

    action = action_map.get(event_type, "calculate_stagnation_risk")
    try:
        result = execute_action(action, payload, tenant_ctx)
        handled = True
    except Exception as exc:
        handled = False
        result = {"error": str(exc)}

    return {
        "handled": handled,
        "event_type": event_type,
        "action": action,
        "result": result,
    }