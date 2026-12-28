"""本机网页和接口演示。只接受 PostgreSQL 工具目录，不使用开发库连接。"""
import argparse
from contextlib import closing, contextmanager
import os
from pathlib import Path
import secrets
import sys

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from import_data import FORMAL_MOVIES_SHA256, import_batch, load_source
from verify_db import disposable
from verify_import import deployed

DATABASE = "xinteractions"


@contextmanager
def demo_app(pg_bin, report):
    # app.main 同时导出常规 ASGI 实例，导入时必须有密钥。本演示使用独立密钥及工厂。
    os.environ.setdefault("DOUBAN_SESSION_SECRET", secrets.token_urlsafe(48))
    from app.config import Settings
    from app.main import create_app

    with disposable(pg_bin.resolve(), report) as pg:
        deployed(pg, DATABASE)
        batch = load_source(expected_sha256=FORMAL_MOVIES_SHA256)
        with closing(pg.connect(DATABASE, "lab_import")) as conn:
            report["imported"] = import_batch(conn, batch)["inserted"]

        def connect():
            return pg.connect(DATABASE, "lab_app")

        # 同一主机的不同端口共享 Cookie 命名空间，不能覆盖开发库的会话。
        settings = Settings(session_secret=secrets.token_urlsafe(48), environment="test",
                            session_cookie="new_douban_demo_session")
        app = create_app(settings, connect)
        app.title += " · 临时演示库（退出即清理）"
        # 临时集群仅交给测试夹具。请求处理始终使用上面的 lab_app 工厂。
        yield app, pg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", required=True, type=Path)
    parser.add_argument("--port", type=int, default=8010)
    args = parser.parse_args()
    report = {}
    with demo_app(args.pg_bin, report) as (app, _):
        print(f"临时演示首页 http://127.0.0.1:{args.port}/　接口文档 /docs，按 Ctrl+C 正常退出。")
        uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)
    print("临时集群已清理", report["temporary_cluster_removed"])


if __name__ == "__main__":
    main()
