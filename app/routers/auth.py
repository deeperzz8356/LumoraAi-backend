import logging

from fastapi import APIRouter, HTTPException, Depends
from firebase_admin import auth as firebase_auth
from google.api_core.exceptions import GoogleAPICallError, PermissionDenied, ServiceUnavailable
from app.core.security import get_current_user
from app.services.auth_service import verify_and_sync_user
from pydantic import BaseModel

router = APIRouter()
logger = logging.getLogger(__name__)

class SyncUserRequest(BaseModel):
    id_token: str

@router.post("/sync")
async def sync_user_route(body: SyncUserRequest):
    """
    Syncs a user from frontend to backend.
    The frontend should call this after any successful Firebase login (Google, Guest, Email)
    and pass the Firebase ID token in the body.
    """
    try:
        result = await verify_and_sync_user(body.id_token)
        return {"status": "success", "user": result}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except (firebase_auth.InvalidIdTokenError, firebase_auth.ExpiredIdTokenError,
            firebase_auth.RevokedIdTokenError) as e:
        raise HTTPException(status_code=401, detail="Invalid Firebase ID Token")
    except (PermissionDenied, ServiceUnavailable, GoogleAPICallError) as e:
        logger.error("Firebase account sync unavailable: %s", type(e).__name__)
        raise HTTPException(
            status_code=503,
            detail="Firebase is unavailable or the backend service account is not authorized.",
        )
    except Exception as e:
        logger.exception("Firebase account sync failed")
        raise HTTPException(status_code=500, detail="Unable to sync the account with Firebase.")


@router.get("/me")
async def get_my_profile(user: dict = Depends(get_current_user)):
    """
    Protected endpoint to verify Firebase Token and get current user details.
    Requires a valid Firebase ID Token in the Authorization header: `Bearer <token>`
    """
    return {
        "message": "Token verified successfully! This is official Firebase Auth.",
        "uid": user.get("uid"),
        "email": user.get("email"),
        "firebase_details": user
    }
