"""密码哈希、校验与 CSRF Token。"""
from functools import lru_cache
import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

CSRF_HEADER = "X-CSRF-Token"
_PASSWORD_HASHER = PasswordHasher()


def hash_password(password: str) -> str:
    return _PASSWORD_HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _PASSWORD_HASHER.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


@lru_cache(maxsize=1)
def _dummy_hash():
    # 对不存在的用户也运行一次同一代价的 Argon2id 验证。
    return _PASSWORD_HASHER.hash(secrets.token_urlsafe(32))


def dummy_verify(password: str) -> None:
    verify_password(_dummy_hash(), password)


def derive_csrf_token(secret: str, user_id: int, session_version: int) -> str:
    """生成绑定 user_id 和 session_version 的确定性 CSRF Token。

    Token 不写入 Session Cookie；服务端根据已签名的会话字段重新推导。
    """
    message = f"new-douban-csrf-v1:{int(user_id)}:{int(session_version)}".encode("ascii")
    return hmac.new(secret.encode("utf8"), message, hashlib.sha256).hexdigest()


def csrf_token_matches(expected: str, provided: str | None) -> bool:
    if not isinstance(provided, str):
        return False
    try:
        return hmac.compare_digest(expected.encode("ascii"), provided.encode("utf8"))
    except (TypeError, UnicodeError):
        return False
