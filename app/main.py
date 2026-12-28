"""FastAPI 应用入口。"""
from contextlib import closing
import mimetypes

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.sessions import SessionMiddleware

from app.config import Settings
from app.db import ConnectionFactory, default_connection_factory
from app.routes.auth import router as auth_router
from app.routes.me import router as me_router
from app.routes.movies import router as movies_router
from app.routes.interactions import router as interactions_router
from app.routes.lists import router as lists_router
from app.routes.social import router as social_router
from app.routes.web import router as web_router, STATIC
from fastapi.staticfiles import StaticFiles


def create_app(
    settings: Settings | None = None,
    connection_factory: ConnectionFactory | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    factory = connection_factory or default_connection_factory

    application = FastAPI(
        title="新豆瓣电影系统",
        version="0.14.0",
        redoc_url=None,
    )
    application.state.settings = settings
    application.state.connection_factory = factory
    application.include_router(auth_router)
    application.include_router(me_router)
    application.include_router(movies_router)
    application.include_router(interactions_router)
    application.include_router(lists_router)
    application.include_router(social_router)
    application.include_router(web_router)
    # 部分 Windows 环境未注册 WebP，静态服务会将其当作纯文本。
    mimetypes.add_type("image/webp", ".webp")
    application.mount("/static", StaticFiles(directory=STATIC), name="static")
    application.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        session_cookie=settings.session_cookie,
        max_age=settings.session_max_age,
        same_site="lax",
        https_only=settings.session_secure,
    )

    @application.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError):
        # FastAPI 默认会回显 input；密码等请求字段不得进入响应、日志或异常。
        safe = [
            {key: item[key] for key in ("loc", "msg", "type") if key in item}
            for item in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": safe})

    @application.get("/health", tags=["system"])
    def health(request: Request):
        """公开只读健康检查；不暴露数据库连接信息。"""
        try:
            with closing(request.app.state.connection_factory()) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                    if cur.fetchone() != (1,):
                        raise RuntimeError("数据库检查返回值不符")
        except Exception:
            return JSONResponse(status_code=503, content={"status": "unavailable"})
        return {"status": "ok"}

    return application


app = create_app()
