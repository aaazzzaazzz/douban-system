"""每次 pytest 在临时 PostgreSQL 集群上启动真实 Uvicorn 及独立 HTTP 会话。"""
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time

import httpx
import pytest
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from demo_interactions import DATABASE, demo_app


def pytest_addoption(parser):
    parser.addoption("--interaction-report", type=Path, help="新建脱敏测试证据文件")
    parser.addoption("--web-report", type=Path, help="新建独立网页测试证据文件")


class Lab:
    def __init__(self, app, url, report):
        self.connect = app.state.connection_factory
        self.url = url
        self.report = report

    def sql(self, query, params=()):
        with closing(self.connect()) as conn, conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute(query, params)
            return cur.fetchall()

    def client(self):
        return httpx.Client(base_url=self.url, trust_env=False, timeout=15)

    def member(self, client, nickname):
        credentials = {"username": "user_"+secrets.token_hex(6),
                       "password": secrets.token_urlsafe(24)}
        response = client.post("/api/auth/register", json={**credentials, "nickname": nickname})
        assert response.status_code == 201
        login = client.post("/api/auth/login", json=credentials)
        assert login.status_code == 200
        client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
        return response.json()["user_id"]


@pytest.fixture(scope="session")
def lab(request):
    yield from start_lab(request.config.getoption("--interaction-report"))


@pytest.fixture(scope="module")
def web_lab(request):
    # 网页需要独立初态，避免同一进程先运行社区测试后出现已有评分和关注。
    yield from start_lab(request.config.getoption("--web-report"))


def start_lab(path):
    if path and path.exists():
        pytest.fail("证据文件已存在")
    report = {"started": datetime.now().astimezone().isoformat(), "timeline": []}
    with demo_app(Path(os.environ["DOUBAN_TEST_PG_BIN"]), report) as (app, pg), socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        address = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic()+15
            while not server.started and time.monotonic() < deadline and thread.is_alive():
                time.sleep(0.03)
            assert server.started
            env = Lab(app, address, report)
            env.fixture_connection = lambda: pg.connect(DATABASE, "lab_owner")
            identity, = env.sql("SELECT current_database(),current_user,inet_server_port()")
            assert identity == (DATABASE, "lab_app", report["port"])
            report["identity"] = identity
            report["http"] = address
            env.mid = env.sql("SELECT movie_id FROM movie_sources WHERE douban_id='1889243'")[0][0]
            env.path = f"/api/movies/{env.mid}"
            env.mine = f"/api/me/movies/{env.mid}"
            yield env
        finally:
            server.should_exit = True
            thread.join(timeout=15)
            assert not thread.is_alive()
    assert report["temporary_cluster_removed"]
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x",encoding="utf8") as f:
            json.dump(report,f,ensure_ascii=False,indent=2)


@pytest.fixture(scope="module")
def pair(lab):
    with lab.client() as a, lab.client() as b:
        aid = lab.member(a, "临时甲")
        bid = lab.member(b, "临时乙")
        yield a,b,aid,bid
