"""第 08 轮后端测试夹具：一次性 PostgreSQL 集群和真实 FastAPI 应用。

测试不连接正式库 new_douban_dev；每个测试进程新建并销毁独立集群。
"""
from contextlib import closing
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

os.environ.setdefault(
    "DOUBAN_SESSION_SECRET",
    "test-only-session-secret-not-a-production-secret-0123456789",
)

from verify_db import ADMIN, disposable  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


@dataclass
class TestDatabase:
    pg: object
    name: str

    def connect(self, role):
        return self.pg.connect(self.name, role)


@pytest.fixture(scope="session")
def pg_bin():
    value = os.getenv("DOUBAN_TEST_PG_BIN")
    if not value:
        found = shutil.which("initdb")
        if found:
            value = str(Path(found).parent)
    if not value:
        pytest.fail(
            "需要 PostgreSQL 14 工具：请设置 DOUBAN_TEST_PG_BIN 指向 bin 目录，"
            "或把 initdb 加入 PATH。"
        )
    path = Path(value).resolve()
    executable = "initdb.exe" if os.name == "nt" else "initdb"
    if not (path / executable).is_file():
        pytest.fail(f"{path} 下找不到 {executable}")
    return path


@pytest.fixture(scope="session")
def pg_cluster(pg_bin):
    report = {}
    with disposable(pg_bin, report) as pg:
        yield pg


@pytest.fixture(scope="session")
def auth_database(pg_cluster):
    db = "xauth_test"
    pg = pg_cluster
    pg.prepare(db)
    with closing(pg.connect(db, ADMIN)) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("REVOKE CREATE, USAGE ON SCHEMA public FROM PUBLIC")
            cur.execute("GRANT USAGE, CREATE ON SCHEMA public TO lab_owner")
    pg.psql(db, "schema.sql")
    # 与正式初始化一致：由超级用户执行授权，PUBLIC 已无力转授 USAGE。
    log = pg.command(
        "psql", "-X", "-w", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1",
        "-p", str(pg.port), "-U", ADMIN, "-d", db,
        "-v", "app_role=lab_app", "-v", "import_role=lab_import",
        "-f", str(ROOT / "sql/roles.sql"), user=ADMIN,
    )
    assert "WARNING:" not in log, log
    return TestDatabase(pg, db)


@pytest.fixture(scope="session")
def connection_factory(auth_database):
    return lambda: auth_database.connect("lab_app")


@pytest.fixture(scope="session")
def test_settings():
    return Settings(
        session_secret="test-only-session-secret-not-a-production-secret-0123456789",
        session_secure=False,
        environment="test",
    )


@pytest.fixture(scope="session")
def test_app(test_settings, connection_factory):
    return create_app(settings=test_settings, connection_factory=connection_factory)


@pytest.fixture
def client(test_app):
    from fastapi.testclient import TestClient

    with TestClient(test_app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def sample_movies(auth_database):
    """仅测试库的最小电影数据，另含一条豆瓣外部短评。"""
    movie_a = movie_b = external_review = None
    with closing(auth_database.connect("lab_owner")) as conn:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO movies(title, raw_title, release_year, summary)
                       VALUES (%s, %s, %s, %s) RETURNING movie_id""",
                    ("测试电影甲", "测试电影甲", 2020, "用于个人记录测试的电影甲。"),
                )
                movie_a = cur.fetchone()[0]
                cur.execute(
                    """INSERT INTO movies(title, raw_title, release_year, summary)
                       VALUES (%s, %s, %s, %s) RETURNING movie_id""",
                    ("测试电影乙", "测试电影乙", 2021, "用于个人记录测试的电影乙。"),
                )
                movie_b = cur.fetchone()[0]
                cur.execute(
                    """INSERT INTO movie_sources(
                           movie_id, douban_id, source_url, source_mode, captured_at,
                           time_basis, sha256, douban_rating, rating_scale)
                       VALUES (%s, %s, %s, 'offline', %s, 'confirmed_file_mtime',
                               %s, 9.1, 10)""",
                    (
                        movie_b, "990000001",
                        "https://movie.douban.com/subject/990000001/",
                        "2026-01-01T00:00:00+00:00", "a" * 64,
                    ),
                )
                cur.execute(
                    """INSERT INTO reviews(
                           movie_id, origin, user_id, source_id, body,
                           published_at, updated_at)
                       VALUES (%s, 'douban', NULL, %s, %s, NULL, NULL)
                       RETURNING review_id""",
                    (movie_b, "9900000001", "这是豆瓣外部短评，不得进入个人记录。"),
                )
                external_review = cur.fetchone()[0]
    return {"a": movie_a, "b": movie_b, "external_review": external_review}
