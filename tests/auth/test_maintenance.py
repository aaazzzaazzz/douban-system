"""第 08.1 轮。数据库写入全部使用 pg_cluster，实例管理只用临时文件。"""
from contextlib import closing
import json
import os
import subprocess
import sys

import psycopg2
import pytest

import db_config
import dev_db
import import_data
import verify_import as checks


@pytest.mark.skipif(os.name != "nt", reason="Windows 用户级 DPAPI")
def test_dpapi_child_module_path(tmp_path, monkeypatch):
    monkeypatch.setenv("PSModulePath", str(tmp_path))
    monkeypatch.setenv("PGPASSWORD", "test-only")
    run = subprocess.run

    def inspect(command, **kwargs):
        assert "roundtrip-test" not in " ".join(map(str, command))
        assert kwargs["env"]["PSModulePath"] == str(command[0].parent / "Modules")
        assert not any(key.upper().startswith(("DOUBAN_", "PGPASSWORD"))
                       for key in kwargs["env"])
        return run(command, **kwargs)

    monkeypatch.setattr(db_config.subprocess, "run", inspect)
    encrypted = db_config.protect("roundtrip-test")
    assert encrypted != "roundtrip-test"
    assert db_config.protect(encrypted, decrypt=True) == "roundtrip-test"
    assert os.environ["PSModulePath"] == str(tmp_path)


@pytest.mark.parametrize("status", [0, 3, 4, 1])
def test_start_preserves_pid(monkeypatch, tmp_path, status):
    marker = tmp_path / "instance.json"
    marker.write_text(json.dumps(dict(db=dev_db.DB, port=dev_db.PORT, bin=str(tmp_path))),
                      encoding="utf8")
    (tmp_path / "PG_VERSION").write_text("14", encoding="ascii")
    pid = tmp_path / "postmaster.pid"
    pid.write_bytes(b"sentinel")
    monkeypatch.setattr(dev_db, "MARK", marker)
    monkeypatch.setattr(dev_db, "DATA", tmp_path)
    monkeypatch.setattr(sys, "argv", ["dev_db.py", "start"])
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess([], status))
    starts = []
    monkeypatch.setattr(dev_db, "start", starts.append)
    monkeypatch.setattr(dev_db, "admin", lambda db: pytest.fail("不应连接真实实例"))
    if status == 0:
        assert dev_db.server_running(tmp_path)
    elif status == 3:
        # 模拟启动调用返回后仍然停止。
        assert dev_db.main() == 1
    else:
        with pytest.raises(RuntimeError, match="无法确认实例状态"):
            dev_db.main()
    assert starts == ([tmp_path] if status == 3 else [])
    assert pid.read_bytes() == b"sentinel"


def test_readonly_transaction_is_scoped(connection_factory):
    with closing(connection_factory()) as conn:
        with pytest.raises(psycopg2.errors.ReadOnlySqlTransaction):
            with db_config.read_snapshot(conn) as cur:
                cur.execute("SHOW transaction_isolation")
                assert cur.fetchone() == ("repeatable read",)
                cur.execute("UPDATE users SET session_version=session_version WHERE false")
        with conn.cursor() as cur:
            cur.execute("SHOW transaction_read_only")
            assert cur.fetchone() == ("off",)


def test_reconnect_and_stats_after_registration(pg_cluster, monkeypatch):
    pg, db = pg_cluster, "xmaintenance"
    checks.deployed(pg, db)
    batch = import_data.load_source(expected_sha256=import_data.FORMAL_MOVIES_SHA256)
    with closing(pg.connect(db, "lab_import")) as conn:
        import_data.import_batch(conn, batch)

    def app_only(role):
        assert role == "app"
        return pg.connect(db, "lab_app")

    monkeypatch.setattr(import_data, "connect", app_only)
    monkeypatch.setattr(checks, "formal_connect", app_only)
    # lab_* 与正式角色名不同，正式角色目录在 T09 独立检查。
    monkeypatch.setattr(checks, "formal_baseline", lambda: {})
    assert checks.t09(batch, "initial")["data_survived_reconnect"]
    assert checks.t11(batch, "initial")["null_average"] == 10
    with closing(app_only("app")) as conn, conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO users(username,password_hash,nickname)
                       VALUES ('test_one','test-only','甲'), ('test_two','test-only','乙')
                       RETURNING user_id""")
        (a,), (b,) = cur.fetchall()
        cur.execute("SELECT movie_id FROM movies ORDER BY movie_id LIMIT 2")
        (x,), (y,) = cur.fetchall()
        cur.execute("""INSERT INTO ratings(user_id,movie_id,stars)
                       VALUES (%s,%s,5),(%s,%s,3),(%s,%s,4)""", (a, x, b, x, a, y))
        cur.execute("""INSERT INTO reviews(movie_id,origin,user_id,body,published_at,updated_at)
                       VALUES (%s,'local',%s,'临时测试',now(),now()) RETURNING review_id""", (x, a))
        cur.execute("INSERT INTO review_likes(review_id,user_id) VALUES (%s,%s)",
                    (cur.fetchone()[0], b))
    assert checks.t09(batch)["connection_2"]["tables"]["users"] == 2
    stats = checks.t11(batch)
    assert (stats["local_reviews"], stats["zero_likes"], stats["zero_rating"],
            stats["ranking_rows"]) == (1, 30, 8, 2)
    with pytest.raises(AssertionError):
        checks.t09(batch, "initial")
    with pytest.raises(AssertionError):
        checks.t11(batch, "initial")
    with closing(pg.connect(db, "lab_owner")) as conn, conn, conn.cursor() as cur:
        cur.execute("UPDATE reviews SET body='故意更改' WHERE origin='douban'")
    with pytest.raises(import_data.ConflictError, match="短评正文不一致"):
        checks.t09(batch)
