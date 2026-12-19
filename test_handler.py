# test_handler.py
import pytest
from handler import execute_action, handle_webhook

# --------------------------------------------------------------------------- #
# Sample payloads
# --------------------------------------------------------------------------- #
DEFAULT_PAYLOAD = {
    "deal_value_usd": 15000,
    "days_in_stage": 14,
    "stage_name": "Proposal Sent",
    "last_activity_type": "Email Opened",
    "competitor_involved": True,
    "decision_maker_engaged": False,
}

EDGE_PAYLOAD = {
    "deal_value_usd": 25000,
    "days_in_stage": 40,
    "stage_name": "Negotiation",
    "last_activity_type": "Call Missed",
    "competitor_involved": True,
    "decision_maker_engaged": False,
}

ZERO_PAYLOAD = {
    "deal_value_usd": 0,
    "days_in_stage": 0,
    "stage_name": "Initial Contact",
    "last_activity_type": "email bounced",
    "competitor_involved": False,
    "decision_maker_engaged": True,
}


# --------------------------------------------------------------------------- #
# 1. Primary action – calculate_stagnation_risk on default payload
# --------------------------------------------------------------------------- #
def test_calculate_stagnation_risk_default_payload():
    result = execute_action(
        action="calculate_stagnation_risk",
        payload=DEFAULT_PAYLOAD,
        tenant_ctx={},
    )
    # Expected calculations
    expected_risk = 38  # 28 (days) +15 (competitor) -5 (activity)
    assert result["risk_score"] == expected_risk
    breakdown = result["risk_breakdown"]
    assert breakdown["days_factor"] == 28
    assert breakdown["value_factor"] == 0
    assert breakdown["competitor_factor"] == 15
    assert breakdown["decision_factor"] == 0
    assert breakdown["activity_factor"] == -5


# --------------------------------------------------------------------------- #
# 2. Secondary actions – generate_rescue_script and export_pipeline_health_report
# --------------------------------------------------------------------------- #
def test_generate_rescue_script_edge_case():
    payload = {
        "deal_value_usd": 8000,
        "days_in_stage": 5,
        "stage_name": "Qualification",
        "last_activity_type": "Call Made",
        "competitor_involved": False,
        "decision_maker_engaged": True,
    }
    result = execute_action(
        action="generate_rescue_script",
        payload=payload,
        tenant_ctx={},
    )
    script = result["rescue_script"].split("\n")
    # First two mandatory lines
    assert script[0] == "Hi, I noticed your deal is currently in 'Qualification'."
    assert script[1] == "Last activity: Call Made."
    # No competitor line, no decision‑maker missing line
    assert "competitor" not in "\n".join(script).lower()
    assert "decision maker hasn't engaged yet" not in "\n".join(script).lower()
    # Final line always present
    assert script[-1] == "Ask for next steps and set a follow‑up reminder."


def test_export_pipeline_health_report_high_risk():
    # Edge payload yields a high risk (>70)
    result = execute_action(
        action="export_pipeline_health_report",
        payload=EDGE_PAYLOAD,
        tenant_ctx={},
    )
    # The function treats the payload as a single‑deal list
    assert result["total_deals"] == 1
    # Compute expected risk manually
    # base 80 (40*2) capped at 100, +10 (value>20k), +15 (competitor), -5 (activity), no decision reduction
    expected_risk = min(100, 80 + 10 + 15 - 5)  # = 100 (capped)
    assert result["average_risk"] == expected_risk
    assert result["stagnant_deals"] == 1
    assert result["risk_distribution"]["high"] == 1
    assert result["risk_distribution"]["low"] == 0
    assert result["risk_distribution"]["medium"] == 0


# --------------------------------------------------------------------------- #
# 3. Webhook handling – successful path
# --------------------------------------------------------------------------- #
def test_handle_webhook_deal_creation_success():
    response = handle_webhook(
        event_type="deal.creation",
        payload=DEFAULT_PAYLOAD,
        tenant_ctx={},
    )
    assert response["handled"] is True
    assert response["event_type"] == "deal.creation"
    assert response["action"] == "calculate_stagnation_risk"
    # Result should contain the same risk_score as direct execution
    direct = execute_action("calculate_stagnation_risk", DEFAULT_PAYLOAD, {})
    assert response["result"]["risk_score"] == direct["risk_score"]


# --------------------------------------------------------------------------- #
# 4. Validation – missing key, type errors, and zero‑boundary handling
# --------------------------------------------------------------------------- #
def test_execute_action_missing_key_raises():
    incomplete = DEFAULT_PAYLOAD.copy()
    incomplete.pop("deal_value_usd")
    with pytest.raises(ValueError) as exc:
        execute_action("calculate_stagnation_risk", incomplete, {})
    assert "Missing required key: deal_value_usd" in str(exc.value)


def test_execute_action_type_error_raises():
    bad_type = DEFAULT_PAYLOAD.copy()
    bad_type["days_in_stage"] = "fourteen"
    with pytest.raises(TypeError) as exc:
        execute_action("calculate_stagnation_risk", bad_type, {})
    assert "Key days_in_stage must be of type" in str(exc.value)


def test_calculate_stagnation_risk_zero_boundary():
    result = execute_action(
        action="calculate_stagnation_risk",
        payload=ZERO_PAYLOAD,
        tenant_ctx={},
    )
    # Expected: base 0, +5 (value<5k), -10 (decision engaged), +5 (email bounced) => 0 after clamping
    assert result["risk_score"] == 0
    breakdown = result["risk_breakdown"]
    assert breakdown["days_factor"] == 0
    assert breakdown["value_factor"] == 5
    assert breakdown["competitor_factor"] == 0
    assert breakdown["decision_factor"] == -10
    assert breakdown["activity_factor"] == 5