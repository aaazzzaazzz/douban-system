"""当前用户和只读个人记录。"""
from fastapi import APIRouter, Depends, Request

from app.auth import CurrentUser, get_current_user
from app.db import connection
from app.schemas import RecordsResponse, UserOut
from app.services.records import get_personal_records

router = APIRouter(prefix="/api/me", tags=["me"])


@router.get("", response_model=UserOut)
def current_user(user: CurrentUser = Depends(get_current_user)):
    return {
        "user_id": user.user_id,
        "username": user.username,
        "nickname": user.nickname,
        "registered_at": user.registered_at,
    }


@router.get("/records", response_model=RecordsResponse)
def personal_records(request: Request, user: CurrentUser = Depends(get_current_user)):
    factory = request.app.state.connection_factory
    with connection(factory) as conn:
        return get_personal_records(conn, user.user_id)
