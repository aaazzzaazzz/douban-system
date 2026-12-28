"""第 08 轮认证、Session、CSRF 与权限测试。"""
import base64
from contextlib import closing
from datetime import datetime
import json
import logging
import secrets

from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner

from app.config import Settings
from app.main import create_app


PASSWORD = "Correct-Horse-9!"


def _account(prefix="user"):
    token = secrets.token_hex(4)
    return {
        "username": f"{prefix}_{token}",
        "password": f"Correct-Horse-{token}!",
        "nickname": f"测试昵称{token}",
    }


def _register(client, account):
    return client.post("/api/auth/register", json=account)


def _login(client, account):
    return client.post(
        "/api/auth/login",
        json={"username": account["username"], "password": account["password"]},
    )


def _db_one(auth_database, query, params=()):
    with closing(auth_database.connect("lab_owner")) as conn:
        with conn.cursor() as cur:
            cur.execute(query, params)
            return cur.fetchone()


def _db_user(auth_database, username):
    return _db_one(
        auth_database,
        "SELECT user_id, password_hash, session_version FROM users WHERE username=%s",
        (username,),
    )


def test_register_success_hashes_password_and_does_not_login(auth_database, client):
    account = _account("register")
    response = _register(client, account)

    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"user_id", "username", "nickname", "registered_at"}
    assert body["username"] == account["username"]
    assert body["nickname"] == account["nickname"]
    assert account["password"] not in response.text
    assert "password_hash" not in body
    assert "session_version" not in body
    assert datetime.fromisoformat(body["registered_at"]).tzinfo is not None
    assert response.headers.get("set-cookie") is None

    user_id, password_hash, version = _db_user(auth_database, account["username"])
    assert user_id == body["user_id"]
    assert password_hash != account["password"]
    assert password_hash.startswith("$argon2id$")
    assert PasswordHasher().verify(password_hash, account["password"])
    assert version == 0
    assert client.get("/api/me").status_code == 401


def test_duplicate_username_returns_409_without_second_row(auth_database, client):
    account = _account("duplicate")
    assert _register(client, account).status_code == 201
    second = dict(account, password="Another-Correct-Horse-8!", nickname="另一个昵称")
    response = _register(client, second)
    assert response.status_code == 409
    assert response.json()["detail"] == "用户名已存在"
    assert second["password"] not in response.text
    assert _db_one(
        auth_database,
        "SELECT count(*) FROM users WHERE username=%s",
        (account["username"],),
    ) == (1,)


def test_login_rejects_extra_fields(client):
    account = _account("loginextra")
    assert _register(client, account).status_code == 201
    response = client.post(
        "/api/auth/login",
        json={"username": account["username"], "password": account["password"],
              "user_id": 1},
    )
    assert response.status_code == 422
    assert "set-cookie" not in response.headers
    assert account["password"] not in response.text


def test_registration_input_policy(client):
    cases = [
        {"username": "ab"},
        {"username": "a" * 33},
        {"password": "short7"},
        {"password": "p" * 129},
        {"nickname": "   "},
        {"nickname": "n" * 51},
        {"username": "has space"},
    ]
    for case in cases:
        account = _account("policy")
        account.update(case)
        response = _register(client, account)
        assert response.status_code == 422, case
        assert account["password"] not in response.text


def test_validation_never_echoes_password_or_accepts_user_id(client, auth_database):
    account = _account("invalid")
    secret_password = "never-echo-" + secrets.token_urlsafe(18)
    account["password"] = secret_password
    account["username"] = "bad name"
    before = _db_one(auth_database, "SELECT count(*) FROM users")[0]
    response = _register(client, account)
    assert response.status_code == 422
    assert secret_password not in response.text
    assert "input" not in response.text
    assert _db_one(auth_database, "SELECT count(*) FROM users")[0] == before

    extra = _account("extra")
    extra["user_id"] = 1
    response = _register(client, extra)
    assert response.status_code == 422
    assert extra["password"] not in response.text
    assert _db_one(
        auth_database, "SELECT count(*) FROM users WHERE username=%s", (extra["username"],)
    ) == (0,)


def test_login_sets_signed_http_only_cookie_and_csrf(client, test_settings):
    account = _account("login")
    assert _register(client, account).status_code == 201
    response = _login(client, account)

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"user", "csrf_token"}
    assert body["user"]["username"] == account["username"]
    assert "password_hash" not in body["user"]
    assert "session_version" not in body
    assert len(body["csrf_token"]) == 64
    assert account["password"] not in response.text

    set_cookie = response.headers.get("set-cookie", "")
    lowered = set_cookie.lower()
    assert "new_douban_session=" in lowered
    assert "httponly" in lowered
    assert "samesite=lax" in lowered
    assert "max-age=28800" in lowered
    assert "secure" not in lowered

    cookie_value = client.cookies.get("new_douban_session")
    assert cookie_value
    assert account["password"] not in cookie_value
    raw_payload = TimestampSigner(test_settings.session_secret).unsign(
        cookie_value, max_age=test_settings.session_max_age
    )
    payload = json.loads(base64.b64decode(raw_payload))
    assert set(payload) == {"user_id", "session_version"}
    assert payload["session_version"] == 0
    assert payload["user_id"] == body["user"]["user_id"]

    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["username"] == account["username"]
    assert "session_version" not in me.text
    assert "password_hash" not in me.text
    csrf = client.get("/api/auth/csrf")
    assert csrf.status_code == 200
    assert csrf.json()["csrf_token"] == body["csrf_token"]


def test_passwords_are_not_in_application_logs(client, caplog):
    caplog.set_level(logging.DEBUG)
    secret_password = "Log-Leak-Canary-" + secrets.token_urlsafe(16)
    account = _account("logcanary")
    account["password"] = secret_password
    account["username"] = "invalid name"
    assert _register(client, account).status_code == 422
    assert _login(client, _account("logcanary2")).status_code == 401
    assert secret_password not in caplog.text
    assert secret_password not in client.post(
        "/api/auth/login",
        json={"username": "no_such_user", "password": secret_password},
    ).text


def test_login_failure_is_uniform_401(client):
    account = _account("wrongpass")
    assert _register(client, account).status_code == 201
    wrong = client.post(
        "/api/auth/login",
        json={"username": account["username"], "password": "Definitely-Wrong-1!"},
    )
    unknown = client.post(
        "/api/auth/login",
        json={"username": _account("missing")["username"], "password": PASSWORD},
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"detail": "用户名或密码错误"}
    assert "set-cookie" not in wrong.headers
    assert "set-cookie" not in unknown.headers


def test_guest_cannot_read_identity_records_or_csrf(client):
    for path in ("/api/me", "/api/me/records", "/api/auth/csrf"):
        assert client.get(path).status_code == 401, path
    assert client.post("/api/auth/logout").status_code == 401


def test_identity_query_and_header_do_not_override_cookie(client, auth_database):
    a, b = _account("identity_a"), _account("identity_b")
    a_body = _register(client, a).json()
    b_body = _register(client, b).json()
    assert _login(client, a).status_code == 200

    direct = client.get("/api/me")
    by_query = client.get(f"/api/me?user_id={b_body['user_id']}")
    by_header = client.get("/api/me", headers={"X-User-Id": str(b_body["user_id"])})
    assert direct.status_code == by_query.status_code == by_header.status_code == 200
    assert direct.json()["user_id"] == a_body["user_id"]
    assert by_query.json()["user_id"] == a_body["user_id"]
    assert by_header.json()["user_id"] == a_body["user_id"]

    # 写请求同样不能借 client user_id 退出另一个用户。
    csrf = client.get("/api/auth/csrf").json()["csrf_token"]
    logout = client.post(
        f"/api/auth/logout?user_id={b_body['user_id']}",
        headers={"X-CSRF-Token": csrf, "X-User-Id": str(b_body["user_id"])},
    )
    assert logout.status_code == 204
    assert _db_user(auth_database, a["username"])[2] == 1
    assert _db_user(auth_database, b["username"])[2] == 0
    assert client.get("/api/me").status_code == 401


def test_tampered_cookie_is_rejected(client, test_app):
    account = _account("tamper")
    assert _register(client, account).status_code == 201
    assert _login(client, account).status_code == 200
    value = client.cookies.get("new_douban_session")
    tampered = value[:-1] + ("x" if value[-1] != "x" else "y")

    with TestClient(test_app) as other:
        response = other.get(
            "/api/me",
            headers={"Cookie": f"new_douban_session={tampered}"},
        )
    assert response.status_code == 401


def test_stale_session_version_rejects_old_cookie(client, auth_database):
    account = _account("stale")
    assert _register(client, account).status_code == 201
    assert _login(client, account).status_code == 200
    user_id = _db_user(auth_database, account["username"])[0]
    with closing(auth_database.connect("lab_owner")) as conn:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE users SET session_version = session_version + 1 WHERE user_id=%s",
                    (user_id,),
                )
    assert client.get("/api/me").status_code == 401


def test_logout_requires_csrf_and_old_cookie_fails_afterwards(
    client, auth_database, test_app
):
    account = _account("logout")
    registration = _register(client, account)
    user_id = registration.json()["user_id"]
    login = _login(client, account)
    csrf = login.json()["csrf_token"]
    old_cookie = client.cookies.get("new_douban_session")

    without_token = client.post("/api/auth/logout")
    wrong_token = client.post("/api/auth/logout", headers={"X-CSRF-Token": "wrong"})
    assert without_token.status_code == wrong_token.status_code == 403
    assert _db_user(auth_database, account["username"])[2] == 0
    assert client.get("/api/me").status_code == 200

    response = client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    assert response.status_code == 204
    assert _db_user(auth_database, account["username"])[2] == 1
    assert _db_user(auth_database, account["username"])[0] == user_id
    assert client.get("/api/me").status_code == 401

    with TestClient(test_app) as replay:
        response = replay.get(
            "/api/me",
            headers={"Cookie": f"new_douban_session={old_cookie}"},
        )
    assert response.status_code == 401


def test_logout_invalidates_all_sessions_of_same_user(client, test_app):
    account = _account("devices")
    assert _register(client, account).status_code == 201
    first_login = _login(client, account)
    assert first_login.status_code == 200
    csrf = first_login.json()["csrf_token"]

    with TestClient(test_app) as second:
        second_login = _login(second, account)
        assert second_login.status_code == 200
        assert second.get("/api/me").status_code == 200
        logout = client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
        assert logout.status_code == 204
        assert second.get("/api/me").status_code == 401


def test_session_secure_flag_can_be_enabled(connection_factory):
    settings = Settings(
        session_secret="test-only-session-secret-not-a-production-secret-0123456789",
        session_secure=True,
        environment="test",
    )
    app = create_app(settings=settings, connection_factory=connection_factory)
    account = _account("secure")
    with TestClient(app) as secure_client:
        assert _register(secure_client, account).status_code == 201
        response = _login(secure_client, account)
    assert response.status_code == 200
    set_cookie = response.headers.get("set-cookie", "").lower()
    assert "secure" in set_cookie
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
