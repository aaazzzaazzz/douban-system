"""用户注册、登录查询、退出和当前用户读取。"""
import psycopg2

from app.security import dummy_verify, hash_password, verify_password


class DuplicateUsername(Exception):
    """数据库唯一约束确认用户名已存在。"""


class SessionVersionUpdateError(Exception):
    """退出时 session_version 没有更新恰好一个用户。"""


def public_user(row) -> dict:
    return {
        "user_id": row[0],
        "username": row[1],
        "nickname": row[2],
        "registered_at": row[3],
    }


def register_user(conn, username: str, password: str, nickname: str) -> dict:
    password_hash = hash_password(password)
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO users(username, password_hash, nickname)
                       VALUES (%s, %s, %s)
                       RETURNING user_id, username, nickname, registered_at""",
                    (username, password_hash, nickname),
                )
                row = cur.fetchone()
    except psycopg2.errors.UniqueViolation as exc:
        if exc.diag.constraint_name == "users_username_key":
            raise DuplicateUsername() from None
        raise
    return public_user(row)


def authenticate_user(conn, username: str, password: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            """SELECT user_id, username, nickname, registered_at,
                      password_hash, session_version
               FROM users WHERE username = %s""",
            (username,),
        )
        row = cur.fetchone()
    if row is None:
        dummy_verify(password)
        return None
    if not verify_password(row[4], password):
        return None
    return {"user": public_user(row), "session_version": row[5]}


def get_user(conn, user_id: int) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            """SELECT user_id, username, nickname, registered_at, session_version
               FROM users WHERE user_id = %s""",
            (user_id,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return {
        "user_id": row[0],
        "username": row[1],
        "nickname": row[2],
        "registered_at": row[3],
        "session_version": row[4],
    }


def logout_user(conn, user_id: int) -> None:
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE users SET session_version = session_version + 1 "
                "WHERE user_id = %s RETURNING session_version",
                (user_id,),
            )
            if cur.fetchone() is None:
                raise SessionVersionUpdateError()
