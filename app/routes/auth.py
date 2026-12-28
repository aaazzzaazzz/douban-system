"""注册、登录、退出与 CSRF Token。"""
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.auth import (
    SESSION_USER_KEY,
    SESSION_VERSION_KEY,
    CurrentUser,
    get_current_user,
    require_csrf,
)
from app.db import connection
from app.schemas import (
    CsrfResponse,
    LoginRequest,
    LoginResponse,
    RegisterRequest,
    UserOut,
)
from app.security import derive_csrf_token
from app.services.accounts import (
    DuplicateUsername,
    SessionVersionUpdateError,
    authenticate_user,
    logout_user,
    register_user,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", response_model=UserOut, status_code=201)
def register(payload: RegisterRequest, request: Request):
    factory = request.app.state.connection_factory
    with connection(factory) as conn:
        try:
            return register_user(conn, payload.username, payload.password, payload.nickname)
        except DuplicateUsername:
            raise HTTPException(status_code=409, detail="用户名已存在") from None


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, request: Request):
    factory = request.app.state.connection_factory
    with connection(factory) as conn:
        result = authenticate_user(conn, payload.username, payload.password)
    if result is None:
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    request.session.clear()
    request.session[SESSION_USER_KEY] = result["user"]["user_id"]
    request.session[SESSION_VERSION_KEY] = result["session_version"]
    csrf_token = derive_csrf_token(
        request.app.state.settings.session_secret,
        result["user"]["user_id"],
        result["session_version"],
    )
    return {"user": result["user"], "csrf_token": csrf_token}


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    user: CurrentUser = Depends(require_csrf),
):
    factory = request.app.state.connection_factory
    with connection(factory) as conn:
        try:
            logout_user(conn, user.user_id)
        except SessionVersionUpdateError:
            raise HTTPException(status_code=401, detail="需要登录或登录已失效") from None
    request.session.clear()
    return Response(status_code=204)


@router.get("/csrf", response_model=CsrfResponse)
def csrf_token(request: Request, user: CurrentUser = Depends(get_current_user)):
    return {
        "csrf_token": derive_csrf_token(
            request.app.state.settings.session_secret,
            user.user_id,
            user.session_version,
        )
    }
