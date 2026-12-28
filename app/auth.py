"""服务端认证依赖与 CSRF 校验。"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime

from fastapi import Depends, Header, HTTPException, Request
from psycopg2.extras import RealDictCursor

from app.db import connection
from app.security import CSRF_HEADER, csrf_token_matches, derive_csrf_token
from app.services.accounts import get_user

SESSION_USER_KEY = "user_id"
SESSION_VERSION_KEY = "session_version"


@dataclass(frozen=True)
class CurrentUser:
    user_id: int
    username: str
    nickname: str
    registered_at: datetime
    session_version: int


def unauthorized() -> HTTPException:
    return HTTPException(status_code=401, detail="需要登录或登录已失效")


def get_current_user(request: Request) -> CurrentUser:
    """只从签名 Session Cookie + 数据库 session_version 得到身份。"""
    user_id = request.session.get(SESSION_USER_KEY)
    version = request.session.get(SESSION_VERSION_KEY)
    if (
        not isinstance(user_id, int) or isinstance(user_id, bool) or user_id <= 0
        or not isinstance(version, int) or isinstance(version, bool) or version < 0
    ):
        raise unauthorized()

    factory = request.app.state.connection_factory
    with connection(factory) as conn:
        account = get_user(conn, user_id)
    if account is None or account["session_version"] != version:
        request.session.clear()
        raise unauthorized()
    return CurrentUser(
        user_id=account["user_id"],
        username=account["username"],
        nickname=account["nickname"],
        registered_at=account["registered_at"],
        session_version=account["session_version"],
    )


def require_csrf(
    request: Request,
    user: CurrentUser = Depends(get_current_user),
    token: str | None = Header(None, alias=CSRF_HEADER,
                               description="必填，取自登录响应或 GET /api/auth/csrf"),
) -> CurrentUser:
    """所有 Cookie 认证的执行写操作路由都必须依赖本函数。"""
    expected = derive_csrf_token(
        request.app.state.settings.session_secret,
        user.user_id,
        user.session_version,
    )
    if not csrf_token_matches(expected, token):
        raise HTTPException(status_code=403, detail="CSRF 校验失败")
    return user


@contextmanager
def user_write(request: Request, user: CurrentUser):
    """先复核会话并锁住用户版本，业务写入在同一事务内完成。"""
    if {"user_id", "owner_id"}.intersection(request.query_params):
        raise HTTPException(422, "身份由当前登录会话确定")
    with connection(request.app.state.connection_factory) as conn, conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("""SELECT 1 FROM users WHERE user_id=%s AND session_version=%s
                           FOR SHARE""", (user.user_id, user.session_version))
            if cur.fetchone() is None:
                raise unauthorized()
            yield cur
