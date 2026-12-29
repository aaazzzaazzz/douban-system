"""本机网页和接口演示。可选现场解析离线片段，不使用开发库连接。"""
import argparse
from contextlib import closing, contextmanager
import os
from pathlib import Path
import secrets
import sys

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from import_data import CLEAN_DIR, FORMAL_MOVIES_SHA256, import_batch, load_source
from verify_db import disposable
from verify_import import deployed

DATABASE = "xinteractions"


def prepare_report_demo(app):
    """仅给新建的临时演示库准备报告中的双账号场景，所有写入都经过业务 API。"""
    from fastapi.testclient import TestClient

    if not getattr(app.state, "temporary_demo", False):
        raise RuntimeError("双账号演示只能在临时库中运行")

    def request(client, method, path, expected=200, **payload):
        response = client.request(method, "/api/" + path, json=payload or None)
        if response.status_code != expected:
            raise RuntimeError(f"演示准备失败：{method} {path} 返回 {response.status_code}")
        return response.json()

    accounts = {}

    def register(client, username, nickname):
        credentials = dict(username=username, password=secrets.token_urlsafe(12))
        user = request(client, "POST", "auth/register", 201, nickname=nickname, **credentials)
        login = request(client, "POST", "auth/login", **credentials)
        client.headers["X-CSRF-Token"] = login["csrf_token"]
        accounts[nickname] = credentials
        return user["user_id"]

    with TestClient(app) as lin, TestClient(app) as qing:
        movies = request(lin, "GET", "movies?page_size=100")["items"]
        ids = {m["douban_id"]: m["movie_id"] for m in movies}
        target = ids["1889243"]
        movie = f"movies/{target}"
        owner = register(lin, "xiaolin", "小林")
        request(lin, "PUT", movie + "/status", status="watched")
        request(lin, "POST", movie + "/rating", 201, stars=3)
        request(lin, "POST", movie + "/rating", 409, stars=1)
        request(lin, "PATCH", movie + "/rating", stars=5)
        review = request(lin, "POST", movie + "/reviews", 201,
                         body="重看时，最打动我的还是父女之间的时间差。")
        weekend = request(lin, "POST", "lists", 201, name="周末重看", description="关于时间，也关于希望。")
        items = f"lists/{weekend['list_id']}/items"
        request(lin, "POST", items, 201, movie_id=target, recommendation="留意手表的细节。")
        request(lin, "POST", items, 201, movie_id=ids["1291546"], recommendation="周末细看。")
        register(qing, "aqing", "阿青")
        request(qing, "PUT", f"me/likes/{review['review_id']}")
        request(qing, "POST", f"me/following/{owner}", 201)
    return accounts


@contextmanager
def demo_app(pg_bin, report, *, replay=False):
    # app.main 同时导出常规 ASGI 实例，导入时必须有密钥。本演示使用独立密钥及工厂。
    os.environ.setdefault("DOUBAN_SESSION_SECRET", secrets.token_urlsafe(48))
    from app.config import Settings
    from app.main import create_app

    source = CLEAN_DIR
    if replay:
        from scripts.replay_sample import replay as replay_sample
        source = replay_sample()
    batch = load_source(source, expected_sha256=FORMAL_MOVIES_SHA256)
    with disposable(pg_bin.resolve(), report) as pg:
        deployed(pg, DATABASE)
        with closing(pg.connect(DATABASE, "lab_import")) as conn:
            report["imported"] = import_batch(conn, batch)["inserted"]
        print("临时 PostgreSQL 导入并核验通过", report["imported"])

        def connect():
            return pg.connect(DATABASE, "lab_app")

        # 同一主机的不同端口共享 Cookie 命名空间，不能覆盖开发库的会话。
        settings = Settings(session_secret=secrets.token_urlsafe(48), environment="test",
                            session_cookie="new_douban_demo_session")
        app = create_app(settings, connect)
        app.state.temporary_demo = True
        app.title += " · 临时演示库（退出即清理）"
        # 临时集群仅交给测试夹具。请求处理始终使用上面的 lab_app 工厂。
        yield app, pg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", required=True, type=Path)
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--replay", action="store_true", help="从随附 HTML 片段重新解析、清洗后导入")
    parser.add_argument("--report-demo", action="store_true",
                        help="复验 HTML 并在临时库中准备小林和阿青的评分、短评、片单及关注动态")
    args = parser.parse_args()
    report = {}
    with demo_app(args.pg_bin, report, replay=args.replay or args.report_demo) as (app, _):
        if args.report_demo:
            accounts = prepare_report_demo(app)
            print("以下为本次临时账号，请在普通窗口和无痕窗口分别登录。")
            for name, account in accounts.items():
                print(f"{name}　用户名 {account['username']}　临时密码 {account['password']}")
            print("小林打开“我的记录”查看评分和片单，阿青打开“动态”查看关注内容。")
        print(f"临时演示首页 http://127.0.0.1:{args.port}/　接口文档 /docs，按 Ctrl+C 正常退出。")
        uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)
    print("临时集群已清理", report["temporary_cluster_removed"])


if __name__ == "__main__":
    main()
