import copy
import json
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from fastapi import HTTPException
from google.auth.exceptions import RefreshError, TransportError
from requests import Response
from requests.exceptions import HTTPError
from app.services import tool_policy as policy


@pytest.fixture(autouse=True)
def reset_policy():
    saved = copy.deepcopy(policy._tools)
    policy._tools = {key: {"enabled": True, "credit_cost": cost} for key, cost in policy.DEFAULT_COSTS.items()}
    yield
    policy._tools = saved


def parameter(value):
    return {"defaultValue": {"value": value}}


@pytest.mark.parametrize("tool", policy.DEFAULT_COSTS)
def test_every_tool_can_be_disabled(tool):
    policy.apply_parameters({f"tool_{tool}_enabled": parameter("false")})
    with pytest.raises(HTTPException) as error:
        policy.authorize(tool, policy.snapshot()["revision"])
    assert error.value.status_code == 503


@pytest.mark.parametrize("tool", policy.DEFAULT_COSTS)
def test_each_tool_supports_zero_cost(tool):
    policy.apply_parameters({f"tool_{tool}_credit_cost": parameter("0")})
    assert policy.authorize(tool, policy.snapshot()["revision"]) == 0


@pytest.mark.parametrize("value", ["-1", "1.5", "no", "100001", None, True, 2])
def test_invalid_prices_keep_last_valid_value(value):
    policy.apply_parameters({"tool_logo_credit_cost": parameter("8")})
    policy.apply_parameters({"tool_logo_credit_cost": parameter(value)})
    assert policy.snapshot()["tools"]["logo"]["credit_cost"] == 8


def test_conditions_are_not_used_for_global_prices():
    policy.apply_parameters({"tool_logo_credit_cost": {**parameter("2"), "conditionalValues": {"vip": {"value": "0"}}}})
    assert policy.authorize("logo", None) == 1


def test_price_change_rejects_old_and_legacy_submissions():
    old = policy.snapshot()["revision"]
    policy.apply_parameters({"tool_text_to_image_credit_cost": parameter("9")})
    for revision in (old, None):
        with pytest.raises(HTTPException) as error:
            policy.authorize("text_to_image", revision)
        assert error.value.status_code == 409
    assert policy.authorize("text_to_image", policy.snapshot()["revision"]) == 9


def test_snapshot_cost_does_not_change_for_accepted_job():
    accepted = policy.authorize("text_to_video", policy.snapshot()["revision"])
    policy.apply_parameters({"tool_text_to_video_credit_cost": parameter("19")})
    assert accepted == 5


def test_wrong_tool_for_endpoint_is_rejected():
    with pytest.raises(HTTPException) as error:
        policy.authorize("compress", None, allowed={"text_to_image"})
    assert error.value.status_code == 400


def test_missing_parameters_keep_last_valid_snapshot():
    policy.apply_parameters({"tool_avatar_enabled": parameter("false")})
    before = policy.snapshot()
    assert policy.apply_parameters({}) == before


def test_status_endpoint_does_not_expose_credentials():
    diagnostics = policy.status()
    assert set(diagnostics) == {"source", "last_refresh", "last_error", "project"}
    assert "private" not in json.dumps(diagnostics).lower()


@pytest.fixture
def remote_session(monkeypatch, tmp_path):
    from app.core import firebase
    from google.auth.transport import requests

    credential = object()
    app = SimpleNamespace(project_id="test-project", credential=SimpleNamespace(get_credential=lambda: credential))
    monkeypatch.setattr(firebase, "initialize_firebase_app", lambda: app)
    session = MagicMock()
    monkeypatch.setattr(requests, "AuthorizedSession", lambda value: session)
    monkeypatch.setattr(policy, "_cache", tmp_path / "policy.json")
    return session.__enter__.return_value


def test_refresh_success_updates_policy_and_cache(remote_session, caplog):
    response = remote_session.get.return_value
    response.json.return_value = {"parameters": {"tool_logo_credit_cost": parameter("7")}}
    with caplog.at_level("INFO", logger=policy.logger.name):
        policy.refresh()
    assert policy.snapshot()["tools"]["logo"]["credit_cost"] == 7
    assert json.loads(policy._cache.read_text()) == policy.snapshot()
    assert "Tool policy refreshed successfully" in caplog.text


@pytest.mark.parametrize("error, diagnostic", [
    (RefreshError("invalid_grant: Invalid JWT Signature. private-secret"), "invalid_jwt_signature"),
    (RefreshError("invalid_grant: private-secret"), "invalid_grant"),
    (RefreshError("private-secret"), "reason=unknown"),
    (TransportError("private-secret"), "network failure"),
])
def test_refresh_failure_retains_policy_without_leaking_error(remote_session, caplog, error, diagnostic):
    policy.apply_parameters({"tool_logo_credit_cost": parameter("7")})
    before = policy.snapshot()
    remote_session.get.side_effect = error
    policy.refresh()
    assert policy.snapshot() == before
    assert diagnostic in caplog.text
    assert "private-secret" not in caplog.text


def test_refresh_http_error_retains_policy(remote_session, caplog):
    response = Response()
    response.status_code = 403
    remote_session.get.return_value.raise_for_status.side_effect = HTTPError("private-secret", response=response)
    before = policy.snapshot()
    policy.refresh()
    assert policy.snapshot() == before
    assert "HTTP 403" in caplog.text
    assert "private-secret" not in caplog.text
