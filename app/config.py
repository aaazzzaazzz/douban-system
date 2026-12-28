"""后端运行配置。只从进程环境读取，不自动加载 .env。"""
from dataclasses import dataclass, field
import os


def _boolean(value, name):
    normalized = value.strip().lower()
    if normalized in ("1", "true", "yes", "on"):
        return True
    if normalized in ("0", "false", "no", "off"):
        return False
    raise RuntimeError(f"{name} 必须是 true 或 false")


@dataclass(frozen=True)
class Settings:
    session_secret: str = field(repr=False)
    session_cookie: str = "new_douban_session"
    session_max_age: int = 8 * 60 * 60
    session_secure: bool = False
    environment: str = "development"

    def __post_init__(self):
        if not isinstance(self.session_secret, str) or len(self.session_secret) < 32:
            raise RuntimeError("DOUBAN_SESSION_SECRET 至少需要 32 个字符")
        if self.environment not in ("development", "production", "test"):
            raise RuntimeError("DOUBAN_ENV 只能是 development、production 或 test")
        if self.environment == "production" and not self.session_secure:
            raise RuntimeError("production 环境必须启用 DOUBAN_SESSION_SECURE")
        if not isinstance(self.session_max_age, int) or self.session_max_age <= 0:
            raise RuntimeError("Session 有效期必须为正整数")
        if not self.session_cookie:
            raise RuntimeError("Session Cookie 名称不能为空")

    @classmethod
    def from_env(cls):
        secret = os.getenv("DOUBAN_SESSION_SECRET")
        if not secret:
            raise RuntimeError("缺少 DOUBAN_SESSION_SECRET，拒绝启动")
        environment = (os.getenv("DOUBAN_ENV") or "development").strip().lower()
        secure = _boolean(os.getenv("DOUBAN_SESSION_SECURE") or "false",
                          "DOUBAN_SESSION_SECURE")
        return cls(
            session_secret=secret,
            session_secure=secure,
            environment=environment,
        )
