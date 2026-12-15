from fastapi import APIRouter
from app.services.tool_policy import snapshot, status

router = APIRouter()


@router.get("")
async def tool_policy_route():
    return snapshot()


@router.get("/status")
async def tool_policy_status_route():
    return status()
