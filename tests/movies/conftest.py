"""电影 API 测试只连一次性集群。分开安放真实批次与边界夹具。"""
from contextlib import closing
import os
from pathlib import Path
import secrets
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
os.environ.setdefault("DOUBAN_SESSION_SECRET", secrets.token_urlsafe(48))

from app.config import Settings
from app.main import create_app
from import_data import FORMAL_MOVIES_SHA256, import_batch, load_source
from verify_db import disposable
from verify_import import deployed


@pytest.fixture(scope="session")
def cluster():
    report = {}
    with disposable(Path(os.environ["DOUBAN_TEST_PG_BIN"]), report) as pg:
        for name in ("xmovies", "xedge"):
            deployed(pg, name)
        with closing(pg.connect("xmovies", "lab_import")) as conn:
            import_batch(conn, load_source(expected_sha256=FORMAL_MOVIES_SHA256))
        yield pg
    assert report["temporary_cluster_removed"]


def app_for(pg, name):
    settings = Settings(session_secret=secrets.token_urlsafe(48), environment="test")
    return create_app(settings, lambda: pg.connect(name, "lab_app"))


@pytest.fixture
def visitor(cluster):
    with TestClient(app_for(cluster, "xmovies")) as client:
        yield client


@pytest.fixture(scope="session")
def edge(cluster):
    with closing(cluster.connect("xedge", "lab_owner")) as conn, conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO movies(title,raw_title,original_title,release_year,summary)
                       VALUES ('试验100%_!','试验100%_!','Edge Case',2020,'仅用于测试'),
                              ('试验100%_!','试验100%_!',NULL,2021,'同名不同 ID'),
                              ('试验100X!','试验100X!',NULL,2022,'对照')
                       RETURNING movie_id""")
        (one,), (two,), _ = cur.fetchall()
        cur.execute("INSERT INTO directors(name) VALUES ('后署名'),('先署名') RETURNING director_id")
        (last,), (first,) = cur.fetchall()
        cur.execute("INSERT INTO movie_directors VALUES (%s,%s,2),(%s,%s,1)", (one,last,one,first))
        cur.execute("INSERT INTO genres(name) VALUES ('类型甲'),('类型乙') RETURNING genre_id")
        (g,), (h,) = cur.fetchall()
        cur.execute("INSERT INTO movie_genres VALUES (%s,%s),(%s,%s)", (one,g,one,h))
        cur.execute("""INSERT INTO users(username,password_hash,nickname)
                       VALUES ('author','unused','甲'),('reader','unused','乙') RETURNING user_id""")
        (a,), (b,) = cur.fetchall()
        cur.execute("INSERT INTO ratings(user_id,movie_id,stars) VALUES (%s,%s,4),(%s,%s,4)",
                    (a,one,b,one))
        cur.execute("""INSERT INTO reviews(movie_id,origin,user_id,body,published_at,updated_at)
                       VALUES (%s,'local',%s,'测试正文',now(),now()),
                              (%s,'local',%s,'另一条',now(),now()) RETURNING review_id""",
                    (one,a,one,a))
        review = cur.fetchone()[0]
        cur.execute("INSERT INTO review_likes(review_id,user_id) VALUES (%s,%s)", (review,b))
    with TestClient(app_for(cluster, "xedge")) as client:
        yield client, one, two
