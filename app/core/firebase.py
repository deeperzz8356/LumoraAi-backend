from __future__ import annotations

from functools import lru_cache
import json
import logging
import os
from pathlib import Path

import firebase_admin
from firebase_admin import credentials, firestore, storage

from app.core.config import get_settings


logger = logging.getLogger(__name__)
_BACKEND_ROOT = Path(__file__).resolve().parents[2]


class FirebaseConfigurationError(RuntimeError):
    """Raised when Firebase credentials/configuration are explicitly invalid."""


def _resolve_credentials_path(raw_path: str) -> Path | None:
    """Resolve an absolute or backend-relative service-account path."""
    candidate = Path(raw_path).expanduser()
    if candidate.is_file():
        return candidate.resolve()

    candidate = _BACKEND_ROOT / raw_path
    if candidate.is_file():
        return candidate.resolve()

    # This also handles values such as ./firebase-credentials.json when the
    # process is started from a different working directory.
    candidate = _BACKEND_ROOT / Path(raw_path).name
    if candidate.is_file():
        return candidate.resolve()
    return None


def _credential_from_value(value: str, source_name: str):
    """Load a Firebase service account from JSON text or a file path."""
    value = value.strip()
    if not value:
        return None

    if value.startswith("{"):
        try:
            payload = json.loads(value)
        except json.JSONDecodeError as exc:
            raise FirebaseConfigurationError(
                f"{source_name} contains invalid JSON."
            ) from exc
        try:
            return credentials.Certificate(payload)
        except Exception as exc:  # noqa: BLE001 - normalize SDK-specific errors
            raise FirebaseConfigurationError(
                f"{source_name} does not contain a valid Firebase service account."
            ) from exc

    path = _resolve_credentials_path(value)
    if path is None:
        raise FirebaseConfigurationError(
            f"{source_name} points to a missing credentials file."
        )
    try:
        return credentials.Certificate(str(path))
    except Exception as exc:  # noqa: BLE001 - normalize SDK-specific errors
        raise FirebaseConfigurationError(
            f"{source_name} points to an invalid Firebase service account file."
        ) from exc


def _firebase_options(settings) -> dict[str, str]:
    options: dict[str, str] = {}
    if settings.firebase_project_id:
        # Explicitly pin the Firebase project. Without this, ADC can select a
        # different gcloud project than the one used by the mobile app.
        options["projectId"] = settings.firebase_project_id
    if settings.firebase_storage_bucket:
        options["storageBucket"] = settings.firebase_storage_bucket
    return options

@lru_cache
def initialize_firebase_app() -> firebase_admin.App:
    settings = get_settings()
    if firebase_admin._apps:
        app = firebase_admin.get_app()
        if settings.firebase_project_id and app.project_id and app.project_id != settings.firebase_project_id:
            raise FirebaseConfigurationError(
                "Firebase is already initialized for a different project. "
                "Restart the process after correcting the Firebase credentials."
            )
        return app

    # Accept both names used by the project and deployment documentation.
    # Each variable may contain either JSON text or a path to a JSON file.
    cred = None
    for env_name in ("FIREBASE_CREDENTIALS_JSON", "FIREBASE_SERVICE_ACCOUNT_JSON"):
        raw_value = os.getenv(env_name, "")
        if raw_value.strip():
            cred = _credential_from_value(raw_value, env_name)
            break

    if cred is None and settings.firebase_credentials_path:
        path = _resolve_credentials_path(settings.firebase_credentials_path)
        if path is not None:
            cred = _credential_from_value(str(path), "FIREBASE_CREDENTIALS_PATH")
        else:
            logger.warning(
                "Firebase credentials path is configured but missing; falling back "
                "to Application Default Credentials."
            )

    if cred is None and any(
        os.getenv(name, "").strip()
        for name in ("GOOGLE_APPLICATION_CREDENTIALS_JSON", "IMAGE_GENERATION_CREDENTIALS_JSON")
    ):
        raise FirebaseConfigurationError(
            "Firebase credentials are not configured. Refusing to use Vertex AI "
            "credentials for Firebase; set FIREBASE_CREDENTIALS_JSON or "
            "FIREBASE_SERVICE_ACCOUNT_JSON."
        )

    options = _firebase_options(settings)
    try:
        if cred is not None:
            return firebase_admin.initialize_app(cred, options)
        # ADC is appropriate on Google-managed hosts and for local gcloud ADC.
        # The explicit projectId above prevents ADC from silently selecting the
        # wrong project when the local gcloud default differs from Firebase.
        return firebase_admin.initialize_app(options=options)
    except Exception as exc:  # noqa: BLE001 - expose a stable configuration error
        raise FirebaseConfigurationError(
            "Firebase initialization failed. Check the Firebase project ID, "
            "service-account credentials, and Firestore/Auth permissions."
        ) from exc


def get_firestore_client():
    initialize_firebase_app()
    return firestore.client()


def get_storage_bucket():
    initialize_firebase_app()
    return storage.bucket()
