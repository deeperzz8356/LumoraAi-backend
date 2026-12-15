"""Global Remote Config tool policy. Charges always use this server snapshot."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
from threading import Lock

from fastapi import HTTPException
from google.auth.exceptions import RefreshError, TransportError
from requests.exceptions import HTTPError, RequestException

DEFAULT_COSTS = {
    "text_to_image": 1, "image_to_image": 1, "logo": 1, "avatar": 1,
    "text_to_video": 5, "image_to_video": 5, "promo_video": 5,
    "background_removal": 1, "background_replace": 1,
    "photo_enhance": 0, "compress": 0,
}
ALIASES = {"image_generation": "text_to_image", "video_generation": "text_to_video"}
_lock = Lock()
_tools = {key: {"enabled": True, "credit_cost": cost} for key, cost in DEFAULT_COSTS.items()}
_cache = Path(os.getenv("TOOL_POLICY_CACHE", ".cache/tool-policy.json"))
logger = logging.getLogger("uvicorn.error").getChild("tool_policy")
_status = {
    "source": "defaults",
    "last_refresh": None,
    "last_error": None,
    "project": None,
}


def _oauth_reason(exc: RefreshError) -> str:
    """Return only known, non-sensitive OAuth diagnostics, never raw errors."""
    message = str(exc).lower()
    for phrase, reason in (
        ("invalid jwt signature", "invalid_jwt_signature"),
        ("invalid jwt: token must be a short-lived token", "invalid_jwt_time"),
        ("account not found", "account_not_found"),
        ("invalid_grant", "invalid_grant"),
        ("invalid_client", "invalid_client"),
        ("invalid_scope", "invalid_scope"),
        ("unauthorized_client", "unauthorized_client"),
        ("invalid_rapt", "invalid_rapt"),
        ("access_denied", "access_denied"),
    ):
        if phrase in message:
            return reason
    return "unknown"


def snapshot() -> dict:
    with _lock:
        tools = {key: dict(value) for key, value in _tools.items()}
    revision = hashlib.sha256(json.dumps(tools, sort_keys=True).encode()).hexdigest()[:20]
    return {"revision": revision, "tools": tools}


def status() -> dict:
    """Return safe refresh diagnostics without exposing credentials or tokens."""
    with _lock:
        return dict(_status)


def _set_status(**updates: str | None) -> None:
    with _lock:
        _status.update(updates)


def apply_parameters(parameters: dict) -> dict:
    """Invalid or conditionally-priced values retain their last valid value."""
    with _lock:
        for tool, current in _tools.items():
            for suffix, field in (("enabled", "enabled"), ("credit_cost", "credit_cost")):
                parameter = parameters.get(f"tool_{tool}_{suffix}", {})
                if parameter.get("conditionalValues"):
                    continue
                value = parameter.get("defaultValue", {}).get("value")
                if field == "enabled" and str(value).lower() in ("true", "false"):
                    current[field] = str(value).lower() == "true"
                elif field == "credit_cost" and isinstance(value, str) and value.isascii() and value.isdecimal():
                    cost = int(value)
                    if cost <= 100000:
                        current[field] = cost
    return snapshot()


def refresh() -> None:
    """Read the published client template with server credentials, never client amounts."""
    project = "unknown"
    credential_type = "unknown"
    try:
        from app.core.firebase import initialize_firebase_app
        from google.auth.credentials import with_scopes_if_required
        from google.auth.transport.requests import AuthorizedSession
        app = initialize_firebase_app()
        project = app.project_id or os.getenv("FIREBASE_PROJECT_ID", "")
        if not project:
            raise RuntimeError("firebase_project_id_missing")
        _set_status(project=project)
        credential = app.credential.get_credential()
        if getattr(credential, "requires_scopes", False):
            credential = with_scopes_if_required(
                credential,
                [
                    "https://www.googleapis.com/auth/cloud-platform",
                    "https://www.googleapis.com/auth/firebase.remoteconfig",
                ],
            )
        credential_type = type(credential).__module__
        with AuthorizedSession(credential) as session:
            response = session.get(
                f"https://firebaseremoteconfig.googleapis.com/v1/projects/{project}/remoteConfig",
                timeout=15,
            )
            response.raise_for_status()
            payload = response.json()
            parameters = payload.get("parameters", {})
            if not isinstance(parameters, dict):
                raise ValueError("remote_config_parameters_invalid")
        policy = apply_parameters(parameters)
        _cache.parent.mkdir(parents=True, exist_ok=True)
        temporary = _cache.with_suffix(".tmp")
        temporary.write_text(json.dumps(policy), encoding="utf-8")
        temporary.replace(_cache)
        _set_status(
            source="remote_config",
            last_refresh=datetime.now(timezone.utc).isoformat(),
            last_error=None,
        )
        logger.info("Tool policy refreshed successfully: project=%s revision=%s", project, policy["revision"])
    except RefreshError as exc:
        _set_status(last_error=f"authentication:{_oauth_reason(exc)}")
        logger.error(
            "Tool policy authentication failed: reason=%s project=%s credential_type=%s; retaining last valid policy",
            _oauth_reason(exc), project, credential_type,
        )
    except HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else "unknown"
        error_code = "remote_config_permission_denied" if status == 403 else f"remote_config_http_{status}"
        _set_status(last_error=error_code)
        if status == 403:
            logger.error(
                "Tool policy Remote Config request failed: HTTP 403 project=%s; "
                "grant cloudconfig.configs.get (Firebase Remote Config Viewer) "
                "to the Firebase service account; retaining last valid policy",
                project,
            )
        else:
            logger.error(
                "Tool policy Remote Config request failed: HTTP %s project=%s; "
                "retaining last valid policy",
                status,
            )
    except (TransportError, RequestException) as exc:
        _set_status(last_error=f"network:{type(exc).__name__}")
        logger.warning("Tool policy network failure (%s) project=%s; retaining last valid policy", type(exc).__name__, project)
    except Exception as exc:
        _set_status(last_error=type(exc).__name__)
        logger.warning("Tool policy refresh unavailable (%s); retaining last valid policy", type(exc).__name__)


def restore_cache() -> None:
    try:
        saved = json.loads(_cache.read_text(encoding="utf-8"))["tools"]
        parameters = {}
        for tool, values in saved.items():
            for key, value in values.items():
                parameters[f"tool_{tool}_{key}"] = {"defaultValue": {"value": str(value).lower()}}
        apply_parameters(parameters)
        _set_status(source="cache", last_error=None)
    except (OSError, ValueError, KeyError, TypeError):
        pass


async def refresh_loop() -> None:
    while True:
        await asyncio.to_thread(refresh)
        await asyncio.sleep(45)


def authorize(tool: str, expected_revision: str | None, *, allowed: set[str] | None = None) -> int:
    tool = ALIASES.get(tool, tool)
    policy = snapshot()
    entry = policy["tools"].get(tool)
    if entry is None or (allowed is not None and tool not in allowed):
        raise HTTPException(400, detail="Unknown tool for this operation.")
    if not entry["enabled"]:
        raise HTTPException(503, detail="Temporarily unavailable.")
    # Legacy apps can run only at their original price. They must update before
    # using remotely changed prices, including a newly free operation.
    stale = expected_revision != policy["revision"] if expected_revision else entry["credit_cost"] != DEFAULT_COSTS[tool]
    if stale:
        raise HTTPException(409, detail="Tool settings changed. Review the updated price and try again.")
    return entry["credit_cost"]
