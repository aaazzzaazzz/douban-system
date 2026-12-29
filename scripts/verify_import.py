"""第 07 轮真实 PostgreSQL 数据导入验收。破坏性测试只使用一次性测试库。"""
import argparse
import ast
import copy
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import psycopg2

from db_cases import check_catalog, require
from db_config import DB as FORMAL_DB, HOST as FORMAL_HOST, PORT as FORMAL_PORT
from db_config import APP, IMPORT, connect as formal_connect, read_snapshot
from import_data import (
    ALL_TABLES, FORMAL_MOVIES_SHA256, LOCK_CLASS, LOCK_KEY, TABLES, Batch,
    ConflictError, SourceError, import_batch, load_source, table_counts,
    validate_movies, verify_batch, verify_only,
)
from verify_db import ADMIN, ROOT, disposable

OWNER = "lab_owner"
TEST_IMPORT = "lab_import"

TEST_A, TEST_B, TEST_C, TEST_D = (
    "ximport_a", "ximport_b", "ximport_c", "ximport_d",
)
EMPTY_COUNTS = {
    "movies": 0, "movie_sources": 0, "directors": 0, "movie_directors": 0,
    "genres": 0, "movie_genres": 0, "reviews": 0, "users": 0,
    "movie_statuses": 0, "ratings": 0, "review_likes": 0, "movie_lists": 0,
    "movie_list_items": 0, "follows": 0,
}
IMPORTED_COUNTS = {
    "movies": 10, "movie_sources": 10, "directors": 10, "movie_directors": 10,
    "genres": 15, "movie_genres": 29, "reviews": 30, "users": 0,
    "movie_statuses": 0, "ratings": 0, "review_likes": 0, "movie_lists": 0,
    "movie_list_items": 0, "follows": 0,
}
STEPS = {
    "T01": ["在一次性空库部署 schema.sql 与 sql/roles.sql 并核对 14 表结构",
            "以 lab_import 导入正式清洗文件，同一事务内逐字段核验",
            "以 lab_owner 独立核对 14 张表行数、内容 SQL、逐片字段和三条抽样"],
    "T02": ["记录首次导入后的 14 表逐行摘要", "连续两次重新导入同一文件",
            "复核行数、主键、外键关联和 14 表完整行摘要注意不变"],
    "T03": ["深拷贝正式 JSON，逐项只破坏一个字段或关联", "调用公开校验函数，核对拒绝原因",
            "在临时目录复制正式文件并改一个字节，核对固定 SHA-256 校验拒绝"],
    "T04": ["构造重复电影 douban_id、片内外评 ID、跨片外评 ID",
            "核对校验层在写入前拒绝", "保留数据库唯一索引作为最后防线"],
    "T05": ["在已导入库中记录表快照", "构造同来源 ID 但正文不同、来源哈希不同的批次",
            "确认抛出冲突、事务回滚、原正文和表快照不变"],
    "T06": ["在独立空库安装只用于本测试的短评触发器",
            "运行正式导入，让已在事务中写入电影、来源、导演和类型后触发失败",
            "捕获真实 SQLSTATE，核对 14 张表全部回到 0 行"],
    "T07": ["在独立库中建立本地电影、用户、状态、评分、本地短评、点赞、片单、明细和关注",
            "执行正式导入并再次核验导入字段", "比对导入前后全部已有业务行和点赞统计"],
    "T08": ["检查两个受限角色的模式 USAGE/CREATE 与 PUBLIC 权限",
            "正式库只读检查角色、列权限及 RLS", "仅在临时库执行越权写入和用户权限探针"],
    "T09": ["通过新连接读取正式库 14 表计数并逐字段核验",
            "关闭连接后重新建立另一条连接", "比较两次结果并核对正式数据持久存在"],
    "T10": ["在独立空库由第三连接持有事务级导入锁",
            "两个独立导入连接开始导入并在 pg_stat_activity 中观察到真实锁等待",
            "释放锁，两个导入都结束后核对只有 10 部、30 条且无重复"],
    "T11": ["在同一个只读快照内查询统计视图、榜单与原表",
            "独立核对逐片五档票数、均分、逐评点赞数及榜单顺序",
            "临时库始终检查首次导入零互动，正式库按所选模式验收"],
    "T12": ["执行采集清洗测试，单列缺少本地原件的跳过项", "重新执行 217 项 PostgreSQL 数据库检查",
            "执行第 06 轮文档一致性核对并核对三组均 0 失败"],
}


def deployed(pg, db):
    """新建测试库，按正式结构部署；public 权限收紧到与正式实例一致。"""
    initial = pg.prepare(db)
    with closing(pg.connect(db, ADMIN)) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("REVOKE CREATE, USAGE ON SCHEMA public FROM PUBLIC")
            cur.execute("GRANT USAGE, CREATE ON SCHEMA public TO " + OWNER)
    pg.psql(db, "schema.sql")
    role_log = pg.command(
        "psql", "-X", "-w", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1",
        "-p", str(pg.port), "-U", ADMIN, "-d", db,
        "-v", "app_role=lab_app", "-v", "import_role=lab_import",
        "-f", str(ROOT / "sql/roles.sql"), user=ADMIN,
    )
    require("WARNING:" not in role_log, role_log)
    with closing(pg.connect(db, OWNER)) as conn, conn.cursor() as cur:
        cur.execute((ROOT / "tests/db/catalog.sql").read_text(encoding="utf8"))
        catalog = cur.fetchone()[0]
        counts = check_catalog(catalog)
        cur.execute(
            """SELECT count(*) FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid
               JOIN pg_namespace n ON n.oid=t.relnamespace
               WHERE n.nspname='public' AND c.contype='c'"""
        )
        checks = cur.fetchone()[0]
        require(checks == 27, checks)
    return {
        "database": db,
        "initial_tables": initial["initial_tables"],
        "version": initial["version"],
        "schema": initial["schema"],
        "catalog_counts": counts,
        "check_constraints": checks,
        "roles_sql_warnings": 0,
    }


def row_digest(cur, query):
    cur.execute(query)
    rows = cur.fetchall()
    payload = json.dumps(rows, ensure_ascii=False, default=str)
    return {"rows": len(rows), "sha256": sha256(payload.encode("utf8")).hexdigest()}


def database_snapshot(cur):
    queries = {
        "movies": "SELECT * FROM movies ORDER BY movie_id",
        "movie_sources": "SELECT * FROM movie_sources ORDER BY movie_id",
        "directors": "SELECT * FROM directors ORDER BY director_id",
        "movie_directors": "SELECT * FROM movie_directors ORDER BY movie_id, billing_order",
        "genres": "SELECT * FROM genres ORDER BY genre_id",
        "movie_genres": "SELECT * FROM movie_genres ORDER BY movie_id, genre_id",
        "reviews": "SELECT * FROM reviews ORDER BY review_id",
        "users": "SELECT * FROM users ORDER BY user_id",
        "movie_statuses": "SELECT * FROM movie_statuses ORDER BY user_id, movie_id",
        "ratings": "SELECT * FROM ratings ORDER BY user_id, movie_id",
        "review_likes": "SELECT * FROM review_likes ORDER BY review_id, user_id",
        "movie_lists": "SELECT * FROM movie_lists ORDER BY list_id",
        "movie_list_items": "SELECT * FROM movie_list_items ORDER BY list_id, movie_id",
        "follows": "SELECT * FROM follows ORDER BY follower_id, followed_id",
    }
    return {name: row_digest(cur, query) for name, query in queries.items()}


def samples(cur):
    result = []
    for douban_id in ("1292052", "1292001", "1292223"):
        cur.execute(
            """SELECT m.movie_id, m.title, m.raw_title, m.original_title,
                      m.release_year, m.summary, s.douban_rating, s.rating_scale,
                      s.douban_id, s.source_url, s.source_mode, s.captured_at,
                      s.time_basis, s.sha256
               FROM movies m JOIN movie_sources s USING (movie_id)
               WHERE s.douban_id = %s""", (douban_id,)
        )
        row = cur.fetchone()
        require(row is not None, douban_id)
        movie_id = row[0]
        cur.execute(
            """SELECT d.name FROM movie_directors md JOIN directors d USING (director_id)
               WHERE md.movie_id=%s ORDER BY md.billing_order""", (movie_id,)
        )
        directors = [r[0] for r in cur.fetchall()]
        cur.execute(
            """SELECT g.name FROM movie_genres mg JOIN genres g USING (genre_id)
               WHERE mg.movie_id=%s ORDER BY g.name""", (movie_id,)
        )
        genres = [r[0] for r in cur.fetchall()]
        cur.execute(
            """SELECT source_id, body FROM reviews
               WHERE movie_id=%s AND origin='douban' ORDER BY source_id""", (movie_id,)
        )
        reviews = [{"source_id": r[0], "body": r[1]} for r in cur.fetchall()]
        result.append({
            "movie_id": movie_id, "title": row[1], "raw_title": row[2],
            "original_title": row[3], "release_year": row[4], "summary": row[5],
            "douban_rating": row[6], "rating_scale": row[7], "douban_id": row[8],
            "source_url": row[9], "source_mode": row[10], "captured_at": row[11],
            "time_basis": row[12], "source_sha256": row[13],
            "directors": directors, "genres": genres, "reviews": reviews,
        })
    return result


def content_queries(cur):
    checks = {
        "movies_without_source": "SELECT count(*) FROM movies m WHERE NOT EXISTS (SELECT 1 FROM movie_sources s WHERE s.movie_id=m.movie_id)",
        "movies_without_director": "SELECT count(*) FROM movies m WHERE NOT EXISTS (SELECT 1 FROM movie_directors d WHERE d.movie_id=m.movie_id)",
        "movies_without_genre": "SELECT count(*) FROM movies m WHERE NOT EXISTS (SELECT 1 FROM movie_genres g WHERE g.movie_id=m.movie_id)",
        "sources_without_movie": "SELECT count(*) FROM movie_sources s LEFT JOIN movies m USING (movie_id) WHERE m.movie_id IS NULL",
        "orphan_movie_directors": "SELECT count(*) FROM movie_directors md LEFT JOIN movies m USING (movie_id) LEFT JOIN directors d ON d.director_id=md.director_id WHERE m.movie_id IS NULL OR d.director_id IS NULL",
        "orphan_movie_genres": "SELECT count(*) FROM movie_genres mg LEFT JOIN movies m USING (movie_id) LEFT JOIN genres g ON g.genre_id=mg.genre_id WHERE m.movie_id IS NULL OR g.genre_id IS NULL",
        "external_reviews_without_source": "SELECT count(*) FROM reviews r LEFT JOIN movie_sources s ON s.movie_id=r.movie_id WHERE r.origin='douban' AND s.movie_id IS NULL",
        "duplicate_douban_id": "SELECT count(*) FROM (SELECT douban_id FROM movie_sources GROUP BY douban_id HAVING count(*)>1) x",
        "duplicate_external_source_id": "SELECT count(*) FROM (SELECT source_id FROM reviews WHERE origin='douban' GROUP BY source_id HAVING count(*)>1) x",
        "duplicate_movie_douban_id": "SELECT count(*) FROM (SELECT movie_id FROM movie_sources GROUP BY movie_id HAVING count(*)>1) x",
        "external_reviews_with_author_or_time": "SELECT count(*) FROM reviews WHERE origin='douban' AND (user_id IS NOT NULL OR published_at IS NOT NULL OR updated_at IS NOT NULL)",
        "external_reviews_wrong_generated_source": "SELECT count(*) FROM reviews WHERE origin='douban' AND source_movie_id IS DISTINCT FROM movie_id",
        "movies_story_genre": "SELECT count(DISTINCT m.movie_id) FROM movies m JOIN movie_genres mg USING (movie_id) JOIN genres g USING (genre_id) WHERE g.name='剧情'",
        "movies_crime_genre": "SELECT count(DISTINCT m.movie_id) FROM movies m JOIN movie_genres mg USING (movie_id) JOIN genres g USING (genre_id) WHERE g.name='犯罪'",
        "seven_genres": "SELECT count(*) FROM movies m JOIN movie_genres mg USING (movie_id) WHERE m.title='七宗罪 Se7en'",
        "review_565268377_chars": "SELECT char_length(body) FROM reviews WHERE origin='douban' AND source_id='565268377'",
        "offline_confirmed_sources": "SELECT count(*) FROM movie_sources WHERE source_mode='offline' AND time_basis='confirmed_file_mtime'",
        "all_title_status_unsplit": "SELECT count(*) FROM movies WHERE original_title IS NULL",
        "douban_reviews": "SELECT count(*) FROM reviews WHERE origin='douban'",
    }
    expected = {
        "movies_without_source": 0, "movies_without_director": 0,
        "movies_without_genre": 0, "sources_without_movie": 0,
        "orphan_movie_directors": 0, "orphan_movie_genres": 0,
        "external_reviews_without_source": 0, "duplicate_douban_id": 0,
        "duplicate_external_source_id": 0, "duplicate_movie_douban_id": 0,
        "external_reviews_with_author_or_time": 0,
        "external_reviews_wrong_generated_source": 0, "movies_story_genre": 10,
        "movies_crime_genre": 3, "seven_genres": 4, "review_565268377_chars": 348,
        "offline_confirmed_sources": 10, "all_title_status_unsplit": 10,
        "douban_reviews": 30,
    }
    actual = {}
    for name, query in checks.items():
        cur.execute(query)
        actual[name] = cur.fetchone()[0]
        require(actual[name] == expected[name], (name, actual[name], expected[name]))
    return {"expected": expected, "actual": actual}


def local_snapshot(cur, seed_movie_id):
    result = {
        "seed_movie": row_digest(
            cur, f"SELECT * FROM movies WHERE movie_id={int(seed_movie_id)}"
        ),
        "users": row_digest(cur, "SELECT * FROM users ORDER BY user_id"),
        "movie_statuses": row_digest(
            cur, "SELECT * FROM movie_statuses ORDER BY user_id, movie_id"
        ),
        "ratings": row_digest(cur, "SELECT * FROM ratings ORDER BY user_id, movie_id"),
        "local_reviews": row_digest(
            cur, "SELECT * FROM reviews WHERE origin='local' ORDER BY review_id"
        ),
        "review_likes": row_digest(
            cur, "SELECT * FROM review_likes ORDER BY review_id, user_id"
        ),
        "movie_lists": row_digest(cur, "SELECT * FROM movie_lists ORDER BY list_id"),
        "movie_list_items": row_digest(
            cur, "SELECT * FROM movie_list_items ORDER BY list_id, movie_id"
        ),
        "follows": row_digest(
            cur, "SELECT * FROM follows ORDER BY follower_id, followed_id"
        ),
        "local_like_stats": row_digest(
            cur,
            "SELECT review_id, like_count FROM review_like_stats WHERE review_id IN "
            "(SELECT review_id FROM reviews WHERE origin='local') ORDER BY review_id"
        ),
    }
    return result


def expected_fragment(exc, fragment):
    return fragment in str(exc)


def t01(pg, batch, db, out):
    deploy = deployed(pg, db)
    with closing(pg.connect(db, TEST_IMPORT)) as conn:
        result = import_batch(conn, batch)
    with closing(pg.connect(db, OWNER)) as conn, conn.cursor() as cur:
        counts = table_counts(cur, ALL_TABLES)
        require(counts == IMPORTED_COUNTS, (counts, IMPORTED_COUNTS))
        verified = verify_batch(cur, batch)
        content = content_queries(cur)
        sample_rows = samples(cur)
    require(result["inserted"] == {t: IMPORTED_COUNTS[t] for t in TABLES}, result)
    require(result["reused"] == {t: 0 for t in TABLES}, result)
    require(result["batch"] == {
        "movies": 10, "sources": 10, "directors": 10, "genres": 15,
        "movie_genres": 29, "reviews": 30,
    }, result)
    out["databases"].append(deploy)
    return {
        "role": "lab_import 写入；lab_owner 独立读取",
        "baseline": deploy["catalog_counts"],
        "check_constraints": deploy["check_constraints"],
        "inserted": result["inserted"],
        "table_counts": counts,
        "programmatic_verification": verified,
        "content_checks": content,
        "samples": sample_rows,
        "source_sha256": result["source_sha256"],
    }


def snapshot_after_t01(pg, db):
    with closing(pg.connect(db, OWNER)) as conn, conn.cursor() as cur:
        return database_snapshot(cur)


def t02(pg, batch, db, before):
    first = second = None
    for index in (1, 2):
        with closing(pg.connect(db, TEST_IMPORT)) as conn:
            result = import_batch(conn, batch)
        require(all(v == 0 for v in result["inserted"].values()), result)
        require(result["batch"] == {
            "movies": 10, "sources": 10, "directors": 10, "genres": 15,
            "movie_genres": 29, "reviews": 30,
        }, result)
        if index == 1:
            first = result
        else:
            second = result
    with closing(pg.connect(db, OWNER)) as conn, conn.cursor() as cur:
        after = database_snapshot(cur)
        counts = table_counts(cur, ALL_TABLES)
        verify_batch(cur, batch)
    require(after == before, "重导后 14 表行快照发生变化")
    require(counts == IMPORTED_COUNTS, counts)
    return {
        "runs": [
            {"inserted": first["inserted"], "reused": first["reused"]},
            {"inserted": second["inserted"], "reused": second["reused"]},
        ],
        "before_sha": before, "after_sha": after,
        "table_counts": counts,
        "primary_keys_and_rows_stable": True,
    }


def t03(raw_movies, batch):
    cases = []

    def reject(name, mutate, fragment):
        raw = copy.deepcopy(raw_movies)
        mutate(raw)
        try:
            validate_movies(raw)
        except SourceError as exc:
            require(expected_fragment(exc, fragment), (name, str(exc)))
            cases.append({"case": name, "error": str(exc), "result": "PASS"})
        else:
            raise AssertionError(f"未拒绝: {name}")

    reject("缺少 summary 字段", lambda r: r[0].pop("summary"), "顶层字段")
    reject("评分超过量程 10.04", lambda r: r[0].__setitem__("douban_rating", Decimal("10.04")), "douban_rating")
    reject("评分量表不是 10", lambda r: r[0].__setitem__("rating_scale", 5), "rating_scale")
    reject("年份晚于运行当前年", lambda r: r[0].__setitem__("release_year", 2099), "release_year")
    reject("标题状态与原名为空矛盾", lambda r: r[0].__setitem__("title_status", "explicit"), "title_status")
    reject("标题为纯空白", lambda r: r[0].__setitem__("title", " \t"), "title")
    reject("source_url 与豆瓣号不符", lambda r: r[0].__setitem__("source_url", "https://movie.douban.com/subject/1/"), "source_url")
    reject("非本批 offline 采集", lambda r: r[0].__setitem__("source_mode", "online"), "source_mode")
    reject("时间依据不是已确认方式", lambda r: r[0].__setitem__("time_basis", "request_time"), "time_basis")
    reject("哈希长度不足", lambda r: r[0].__setitem__("sha256", "abc"), "sha256")
    reject("采集时间缺少时区", lambda r: r[0].__setitem__("captured_at", "2026-12-23T06:37:06"), "时区")
    reject("短评正文纯空白", lambda r: r[0]["comments"][0].__setitem__("text", " \n "), "text")
    reject("短评来源号含前导零", lambda r: r[0]["comments"][0].__setitem__("source_id", "0123"), "source_id")
    reject("片内类型重复", lambda r: r[0]["genres"].append(r[0]["genres"][0]), "重复类型")
    reject("错误归属：跨片复用外部短评ID", lambda r: r[1]["comments"][0].__setitem__(
        "source_id", r[0]["comments"][0]["source_id"]), "重复")
    # 文件级 SHA 校验：只用临时副本，正式 data/clean 不变。
    import shutil
    with tempfile.TemporaryDirectory(prefix="db07-source-") as temp:
        path = Path(temp)
        for name in ("movies.json", "quality_report.json", "rejected_records.json"):
            shutil.copy2(ROOT / "data/clean" / name, path / name)
        with (path / "movies.json").open("ab") as stream:
            stream.write(b" ")
        try:
            load_source(path, expected_sha256=FORMAL_MOVIES_SHA256)
        except SourceError as exc:
            require("SHA-256 不符" in str(exc), str(exc))
            cases.append({"case": "正式清洗文件 SHA 不符的隔离副本", "error": str(exc), "result": "PASS"})
        else:
            raise AssertionError("SHA 不符未拒绝")
    return {"cases": cases, "file_copy_removed": True}


def t04(raw_movies):
    cases = []

    def reject(name, mutate, fragment):
        raw = copy.deepcopy(raw_movies)
        mutate(raw)
        try:
            validate_movies(raw)
        except SourceError as exc:
            require(fragment in str(exc), (name, str(exc)))
            cases.append({"case": name, "error": str(exc), "result": "PASS"})
        else:
            raise AssertionError(f"未拒绝: {name}")

    reject("重复电影来源ID", lambda r: r.__setitem__(1, copy.deepcopy(r[0])), "重复 douban_id")
    reject("同一电影内重复外部短评ID", lambda r: r[0]["comments"].append(
        copy.deepcopy(r[0]["comments"][0])), "重复外部短评 ID")
    reject("跨电影重复外部短评ID", lambda r: r[1]["comments"][0].__setitem__(
        "source_id", r[0]["comments"][0]["source_id"]), "在不同电影间重复")
    return {"cases": cases, "duplicate_guard": "校验层拒绝，数据库唯一索引作最后防线"}


def t05(pg, batch, db):
    with closing(pg.connect(db, OWNER)) as conn, conn.cursor() as cur:
        before = database_snapshot(cur)
    movie = batch.movies[0]
    review = replace(movie.comments[0], body=movie.comments[0].body + "【测试冲突】")
    changed_movie = replace(movie, comments=(review,) + movie.comments[1:])
    review_batch = Batch((changed_movie,) + batch.movies[1:], batch.movies_sha256,
                         batch.quality_after, batch.rejected_count)
    source_hash = sha256(b"changed-source-evidence").hexdigest()
    changed_source = replace(movie, source_sha256=source_hash)
    source_batch = Batch((changed_source,) + batch.movies[1:], batch.movies_sha256,
                         batch.quality_after, batch.rejected_count)
    errors = []
    for label, candidate in (("短评正文", review_batch), ("来源哈希", source_batch)):
        with closing(pg.connect(db, TEST_IMPORT)) as conn:
            try:
                import_batch(conn, candidate)
            except ConflictError as exc:
                errors.append({"kind": label, "error": str(exc)})
            else:
                raise AssertionError(f"未报告冲突: {label}")
    with closing(pg.connect(db, OWNER)) as conn, conn.cursor() as cur:
        after = database_snapshot(cur)
        verify_batch(cur, batch)
        cur.execute(
            "SELECT body FROM reviews WHERE origin='douban' AND source_id=%s",
            (batch.movies[0].comments[0].source_id,),
        )
        original_body = cur.fetchone()[0]
    require(original_body == batch.movies[0].comments[0].body, "原短评正文被覆盖")
    require(before == after, "冲突后数据库发生变化")
    return {
        "conflicts": errors, "body_not_overwritten": True,
        "database_unchanged": True,
    }


def t06(pg, batch, db, out):
    deploy = deployed(pg, db)
    with closing(pg.connect(db, OWNER)) as conn, conn.cursor() as cur:
        cur.execute(
            """CREATE FUNCTION public.test_fail_after_write() RETURNS trigger
               LANGUAGE plpgsql AS $$
               BEGIN
                   RAISE EXCEPTION 'forced failure after writes: movies=%',
                       (SELECT count(*) FROM public.movies)
                       USING ERRCODE='P0799', CONSTRAINT='test_forced_failure';
               END;
               $$"""
        )
        cur.execute(
            """CREATE TRIGGER test_fail_after_write BEFORE INSERT ON public.reviews
               FOR EACH ROW EXECUTE FUNCTION public.test_fail_after_write()"""
        )
        conn.commit()
    error = None
    with closing(pg.connect(db, TEST_IMPORT)) as conn:
        try:
            import_batch(conn, batch)
        except psycopg2.Error as exc:
            error = {
                "sqlstate": exc.pgcode,
                "constraint": getattr(exc.diag, "constraint_name", None),
                "message": getattr(exc.diag, "message_primary", None) or str(exc),
            }
            conn.rollback()
        else:
            raise AssertionError("强制失败未触发")
    require(error["sqlstate"] == "P0799", error)
    require("movies=1" in error["message"], error)
    with closing(pg.connect(db, OWNER)) as conn, conn.cursor() as cur:
        counts = table_counts(cur, ALL_TABLES)
    require(counts == EMPTY_COUNTS, counts)
    out["databases"].append(deploy)
    return {
        "trigger_failure": error,
        "already_written_before_failure": True,
        "all_table_counts_after_rollback": counts,
        "temporary_test_trigger_only": True,
    }


def t07(pg, batch, db, out):
    deploy = deployed(pg, db)
    with closing(pg.connect(db, OWNER)) as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO movies(title, raw_title, release_year, summary)
               VALUES (%s, %s, %s, %s) RETURNING movie_id""",
            ("本地互动测试片", "本地互动测试片", 2025, "此记录只用于验证已有站内互动不受导入影响。"),
        )
        seed = cur.fetchone()[0]
        conn.commit()
    with closing(pg.connect(db, "lab_app")) as conn:
        with conn.cursor() as cur:
            users = []
            for username, nickname in (("local_a", "本地甲"), ("local_b", "本地乙")):
                cur.execute(
                    "INSERT INTO users(username,password_hash,nickname) VALUES (%s,%s,%s) RETURNING user_id",
                    (username, "test-only-not-a-real-password-hash", nickname),
                )
                users.append(cur.fetchone()[0])
            a, b = users
            cur.execute(
                "INSERT INTO movie_statuses(user_id,movie_id,status) VALUES (%s,%s,'want'),(%s,%s,'watched')",
                (a, seed, b, seed),
            )
            cur.execute(
                "INSERT INTO ratings(user_id,movie_id,stars) VALUES (%s,%s,5),(%s,%s,3)",
                (a, seed, b, seed),
            )
            review_ids = []
            for user_id, body in ((a, "甲的第一条站内短评"), (a, "甲的第二条站内短评"),
                                  (b, "乙的站内短评")):
                cur.execute(
                    """INSERT INTO reviews(movie_id,origin,user_id,source_id,body,published_at,updated_at)
                       VALUES (%s,'local',%s,NULL,%s,now(),now()) RETURNING review_id""",
                    (seed, user_id, body),
                )
                review_ids.append(cur.fetchone()[0])
            a1, a2, b1 = review_ids
            cur.execute(
                """INSERT INTO review_likes(review_id,user_id)
                   VALUES (%s,%s),(%s,%s),(%s,%s)""",
                (a1, b, a2, b, b1, a),
            )
            cur.execute(
                "INSERT INTO movie_lists(owner_id,name,description) VALUES (%s,%s,%s),(%s,%s,%s) RETURNING list_id",
                (a, "甲的本地片单", "已有片单", b, "乙的本地片单", "已有片单"),
            )
            lists = [r[0] for r in cur.fetchall()]
            cur.execute(
                """INSERT INTO movie_list_items(list_id,movie_id,recommendation)
                   VALUES (%s,%s,%s),(%s,%s,%s)""",
                (lists[0], seed, "甲的推荐语", lists[1], seed, "乙的推荐语"),
            )
            cur.execute(
                "INSERT INTO follows(follower_id,followed_id) VALUES (%s,%s),(%s,%s)",
                (a, b, b, a),
            )
        conn.commit()
    with closing(pg.connect(db, OWNER)) as conn, conn.cursor() as cur:
        before = local_snapshot(cur, seed)
        counts_before = table_counts(cur, ALL_TABLES)
    with closing(pg.connect(db, TEST_IMPORT)) as conn:
        result = import_batch(conn, batch)
    with closing(pg.connect(db, OWNER)) as conn, conn.cursor() as cur:
        after = local_snapshot(cur, seed)
        counts_after = table_counts(cur, ALL_TABLES)
        verify_batch(cur, batch)
        cur.execute(
            """SELECT r.review_id, s.like_count FROM reviews r
               JOIN review_like_stats s USING (review_id)
               WHERE r.origin='local' ORDER BY r.review_id"""
        )
        local_stats = cur.fetchall()
    require(before == after, "已有站内数据被修改")
    expected_after = {
        "movies": 11, "movie_sources": 10, "directors": 10, "movie_directors": 10,
        "genres": 15, "movie_genres": 29, "reviews": 33, "users": 2,
        "movie_statuses": 2, "ratings": 2, "review_likes": 3, "movie_lists": 2,
        "movie_list_items": 2, "follows": 2,
    }
    require(counts_after == expected_after, counts_after)
    require(counts_before == {
        "movies": 1, "movie_sources": 0, "directors": 0, "movie_directors": 0,
        "genres": 0, "movie_genres": 0, "reviews": 3, "users": 2,
        "movie_statuses": 2, "ratings": 2, "review_likes": 3, "movie_lists": 2,
        "movie_list_items": 2, "follows": 2,
    }, counts_before)
    out["databases"].append(deploy)
    return {
        "counts_before": counts_before,
        "counts_after": counts_after,
        "pre_existing_business_data_unchanged": True,
        "pre_existing_snapshot": before,
        "pre_existing_like_stats": local_stats,
        "imported": result["inserted"],
    }


def role_queries(conn):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT rolname, rolsuper, rolbypassrls,
                      has_schema_privilege(rolname,'public','USAGE'),
                      has_schema_privilege(rolname,'public','CREATE')
               FROM pg_roles WHERE rolname=ANY(%s) ORDER BY rolname""",
            (["lab_app", "lab_import", "lab_owner"],),
        )
        schema = cur.fetchall()
        cur.execute(
            """SELECT EXISTS (
                   SELECT 1 FROM pg_namespace n, aclexplode(n.nspacl) a
                   WHERE n.nspname='public' AND a.grantee=0)
                """
        )
        public_acl = cur.fetchone()[0]
        rights = {}
        for role in ("lab_app", "lab_import"):
            for table in ALL_TABLES:
                cur.execute(
                    """SELECT has_table_privilege(%s,%s,'SELECT'),
                              has_table_privilege(%s,%s,'INSERT'),
                              has_table_privilege(%s,%s,'UPDATE'),
                              has_table_privilege(%s,%s,'DELETE')""",
                    (role, table, role, table, role, table, role, table),
                )
                rights[role + "." + table] = cur.fetchone()
        cur.execute(
            """SELECT a.attname FROM pg_attribute a
               WHERE a.attrelid='public.users'::regclass AND a.attnum>0
                 AND NOT a.attisdropped
                 AND has_column_privilege('lab_app','public.users',a.attname,'UPDATE')
               ORDER BY a.attnum"""
        )
        users_update_columns = [row[0] for row in cur.fetchall()]
        cur.execute("SELECT row_security_active('reviews')")
        rls_active = cur.fetchone()[0]
    return {"schema_access": schema, "public_has_acl_entries": public_acl,
            "table_rights": rights, "users_update_columns": users_update_columns,
            "rls_active_for_current_role": rls_active}


def attempt_on(pg, db, role, statement, params=()):
    with closing(pg.connect(db, role)) as conn:
        try:
            conn.autocommit = False
            with conn.cursor() as cur:
                cur.execute(statement, params)
                result = {"outcome": "executed", "rowcount": cur.rowcount}
            conn.rollback()
            return result
        except psycopg2.Error as exc:
            conn.rollback()
            return {"outcome": "error", "sqlstate": exc.pgcode,
                    "message": getattr(exc.diag, "message_primary", None) or str(exc)}


def t08(pg, batch, db, out):
    with closing(pg.connect(db, OWNER)) as owner:
        matrix = role_queries(owner)
    require(all(not row[1] and not row[2] for row in matrix["schema_access"]), matrix)
    schema = {row[0]: row[3:5] for row in matrix["schema_access"]}
    require(schema["lab_app"] == (True, False), schema)
    require(schema["lab_import"] == (True, False), schema)
    require(matrix["public_has_acl_entries"] is False, matrix)
    require(matrix["users_update_columns"] == ["session_version"],
            matrix["users_update_columns"])
    for role in ("lab_app", "lab_import"):
        for table in ALL_TABLES:
            select, insert, update, delete = matrix["table_rights"][role + "." + table]
            if role == "lab_import":
                if table in TABLES:
                    require(select and insert and not update and not delete,
                            (role, table, matrix["table_rights"][role + "." + table]))
                else:
                    require(not (select or insert or update or delete),
                            (role, table, matrix["table_rights"][role + "." + table]))
            else:
                if table == "users":
                    require(select and insert and not update and not delete,
                            (role, table, matrix["table_rights"][role + "." + table]))
                elif table == "movie_sources":
                    require(select and not (insert or update or delete),
                            (role, table, matrix["table_rights"][role + "." + table]))
    with closing(pg.connect(db, OWNER)) as owner, owner.cursor() as cur:
        cur.execute(
            "SELECT movie_id FROM movie_sources WHERE douban_id=%s",
            (batch.movies[0].douban_id,),
        )
        movie_id = cur.fetchone()[0]
        cur.execute(
            "SELECT review_id FROM reviews WHERE origin='douban' AND source_id=%s",
            (batch.movies[0].comments[0].source_id,),
        )
        review_id = cur.fetchone()[0]
    attempts = {
        "app_insert_source": attempt_on(
            pg, db, "lab_app",
            """INSERT INTO movie_sources(movie_id,douban_id,source_url,source_mode,captured_at,time_basis,sha256,douban_rating,rating_scale)
               VALUES (%s,%s,%s,'offline',now(),'confirmed_file_mtime',%s,9.0,10)""",
            (movie_id, "999999999", "https://movie.douban.com/subject/999999999/", "a" * 64),
        ),
        "app_update_source": attempt_on(
            pg, db, "lab_app", "UPDATE movie_sources SET source_url=source_url WHERE movie_id=%s", (movie_id,)
        ),
        "app_insert_external_review": attempt_on(
            pg, db, "lab_app",
            """INSERT INTO reviews(movie_id,origin,user_id,source_id,body,published_at,updated_at)
               VALUES (%s,'douban',NULL,%s,%s,NULL,NULL)""",
            (movie_id, "999999999999", "非法写入外部短评"),
        ),
        "app_update_external_review": attempt_on(
            pg, db, "lab_app", "UPDATE reviews SET body=body||'x' WHERE review_id=%s", (review_id,)
        ),
        "app_delete_external_review": attempt_on(
            pg, db, "lab_app", "DELETE FROM reviews WHERE review_id=%s", (review_id,)
        ),
        "import_update_source": attempt_on(
            pg, db, "lab_import", "UPDATE movie_sources SET source_url=source_url WHERE movie_id=%s", (movie_id,)
        ),
    }
    with closing(pg.connect(db, OWNER)) as owner:
        with owner:
            with owner.cursor() as cur:
                cur.execute(
                    "INSERT INTO users(username,password_hash,nickname) "
                    "VALUES ('permission_probe','not-a-real-hash','权限探针') RETURNING user_id"
                )
                permission_user = cur.fetchone()[0]
    attempts.update(
        {
            "app_update_user_nickname": attempt_on(
                pg, db, "lab_app",
                "UPDATE users SET nickname='x' WHERE user_id=%s", (permission_user,),
            ),
            "app_update_user_password_hash": attempt_on(
                pg, db, "lab_app",
                "UPDATE users SET password_hash='x' WHERE user_id=%s", (permission_user,),
            ),
            "app_delete_user": attempt_on(
                pg, db, "lab_app", "DELETE FROM users WHERE user_id=%s", (permission_user,),
            ),
            "app_update_session_version": attempt_on(
                pg, db, "lab_app",
                "UPDATE users SET session_version=session_version WHERE user_id=%s",
                (permission_user,),
            ),
        }
    )
    require(attempts["app_insert_source"]["sqlstate"] == "42501", attempts)
    require(attempts["app_update_source"]["sqlstate"] == "42501", attempts)
    require(attempts["app_update_user_nickname"]["sqlstate"] == "42501", attempts)
    require(attempts["app_update_user_password_hash"]["sqlstate"] == "42501", attempts)
    require(attempts["app_delete_user"]["sqlstate"] == "42501", attempts)
    require(attempts["app_update_session_version"]["outcome"] == "executed"
            and attempts["app_update_session_version"]["rowcount"] == 1, attempts)
    require(attempts["app_insert_external_review"]["sqlstate"] == "42501", attempts)
    require(attempts["app_update_external_review"]["outcome"] == "executed"
            and attempts["app_update_external_review"]["rowcount"] == 0, attempts)
    require(attempts["app_delete_external_review"]["outcome"] == "executed"
            and attempts["app_delete_external_review"]["rowcount"] == 0, attempts)
    require(attempts["import_update_source"]["sqlstate"] == "42501", attempts)
    with closing(pg.connect(db, OWNER)) as owner, owner.cursor() as cur:
        cur.execute("SELECT body FROM reviews WHERE review_id=%s", (review_id,))
        require(cur.fetchone()[0] == batch.movies[0].comments[0].body, "外部短评被修改")
    return {
        "test_database_role_matrix": matrix,
        "denied_attempts": attempts,
    }


def formal_baseline():
    """在正式开发库用业务角色只读核对结构基线，不依赖测试库。"""
    with closing(formal_connect("app")) as conn, read_snapshot(conn) as cur:
        cur.execute(
            """WITH t AS (
                   SELECT oid FROM pg_class
                   WHERE relnamespace='public'::regnamespace AND relkind='r'
               )
               SELECT
                 (SELECT count(*) FROM t),
                 (SELECT count(*) FROM pg_attribute a JOIN t ON t.oid=a.attrelid
                  WHERE a.attnum>0 AND NOT a.attisdropped),
                 (SELECT count(*) FROM pg_attribute a JOIN t ON t.oid=a.attrelid
                  WHERE a.attnum>0 AND NOT a.attisdropped AND NOT a.attnotnull),
                 (SELECT count(*) FROM pg_constraint c JOIN t ON t.oid=c.conrelid WHERE c.contype='p'),
                 (SELECT count(*) FROM pg_constraint c JOIN t ON t.oid=c.conrelid WHERE c.contype='f'),
                 (SELECT count(*) FROM pg_constraint c JOIN t ON t.oid=c.conrelid WHERE c.contype='c'),
                 (SELECT count(*) FROM pg_index i JOIN t ON t.oid=i.indrelid),
                 (SELECT count(*) FROM pg_views WHERE schemaname='public'),
                 (SELECT count(*) FROM pg_trigger g JOIN t ON t.oid=g.tgrelid WHERE NOT g.tgisinternal),
                 (SELECT count(*) FROM pg_policies WHERE schemaname='public'),
                 (SELECT count(*) FROM pg_class c JOIN t ON t.oid=c.oid WHERE c.relrowsecurity)
            """
        )
        counts = cur.fetchone()
        cur.execute(
            """SELECT r.rolname,
                      has_schema_privilege(r.rolname,'public','USAGE'),
                      has_schema_privilege(r.rolname,'public','CREATE')
               FROM pg_roles r WHERE r.rolname=ANY(%s) ORDER BY r.rolname""",
            (["new_douban_app", "new_douban_import", "new_douban_owner"],),
        )
        roles = cur.fetchall()
        cur.execute(
            """SELECT EXISTS (
                   SELECT 1 FROM pg_namespace n, aclexplode(n.nspacl) a
                   WHERE n.nspname='public' AND a.grantee=0)
            """
        )
        public_acl = cur.fetchone()[0]
        cur.execute(
            """SELECT n.nspname, pg_get_userbyid(n.nspowner)
               FROM pg_namespace n WHERE n.nspname='public'"""
        )
        schema = cur.fetchone()
        cur.execute(
            """SELECT current_setting('server_version'),
                      current_setting('server_version_num')::int,
                      current_database()"""
        )
        server = cur.fetchone()
    expected = (14, 63, 7, 14, 19, 27, 26, 2, 2, 5, 1)
    require(counts == expected, counts)
    require(not public_acl, public_acl)
    mapping = {row[0]: row[1:3] for row in roles}
    require(mapping["new_douban_app"] == (True, False), mapping)
    require(mapping["new_douban_import"] == (True, False), mapping)
    return {
        "tables": counts[0], "columns": counts[1], "nullable": counts[2],
        "primary_keys": counts[3], "foreign_keys": counts[4],
        "check_constraints": counts[5], "indexes": counts[6], "views": counts[7],
        "triggers": counts[8], "policies": counts[9], "rls_tables": counts[10],
        "schema": schema, "public_has_acl_entries": public_acl,
        "schema_access": [{"role": row[0], "usage": row[1], "create": row[2]} for row in roles],
        "server_version": server[0], "server_version_num": server[1],
        "database": server[2],
    }


def formal_roles(batch):
    """正式库只查有效权限和策略定义。所有写入探针都在 t08 的一次性库。"""
    roles = {}
    for role, expected in (("app", APP), ("import", IMPORT)):
        with closing(formal_connect(role)) as conn, read_snapshot(conn) as cur:
            cur.execute("""SELECT current_user, current_database(),
                                  has_schema_privilege('public','USAGE'),
                                  has_schema_privilege('public','CREATE'),
                                  row_security_active('reviews')""")
            identity = cur.fetchone()
            require(identity == (expected, FORMAL_DB, True, False, True), identity)
            rights = {}
            for table in ("users", "movie_sources"):
                cur.execute("""SELECT has_any_column_privilege(%s,'SELECT'),
                                      has_any_column_privilege(%s,'INSERT'),
                                      has_any_column_privilege(%s,'UPDATE'),
                                      has_table_privilege(%s,'DELETE')""", (table,) * 4)
                rights[table] = cur.fetchone()
            require(rights["movie_sources"] == (True, role == "import", False, False), rights)
            require(rights["users"] == ((role == "app",) * 3 + (False,)), rights)
            cur.execute("""SELECT attname FROM pg_attribute
                           WHERE attrelid='public.users'::regclass AND attnum>0
                             AND NOT attisdropped
                             AND has_column_privilege('users',attname,'UPDATE')
                           ORDER BY attnum""")
            updates = [row[0] for row in cur.fetchall()]
            require(updates == (["session_version"] if role == "app" else []), updates)
            if role == "app":
                cur.execute("""SELECT has_table_privilege('users','SELECT'),
                                      has_table_privilege('users','INSERT'),
                                      has_table_privilege('users','UPDATE')""")
                require(cur.fetchone() == (True, True, False), "users 表级权限不符")
                cur.execute("""SELECT policyname, cmd, roles, qual, with_check
                               FROM pg_policies WHERE schemaname='public' AND tablename='reviews'""")
                policies = {name: (cmd, sorted(names), using, check)
                            for name, cmd, names, using, check in cur.fetchall()}
                local = "(origin = 'local'::text)"
                require(policies == {
                    "read_reviews": ("SELECT", sorted([APP, IMPORT]), "true", None),
                    "publish_local": ("INSERT", [APP], None, local),
                    "edit_local": ("UPDATE", [APP], local, local),
                    "remove_local": ("DELETE", [APP], local, None),
                    "import_external": ("INSERT", [IMPORT], None, "(origin = 'douban'::text)"),
                }, policies)
            roles[role] = {"identity": identity, "read_only": True,
                           "effective_rights": rights, "users_update_columns": updates}
    return {"roles": roles, "review_policies": policies, "source_sha256": batch.movies_sha256}


def check_counts(counts, mode):
    # 当前项目的目录批次冻结，站内用户和互动可以增长。
    if mode == "initial":
        require(counts == IMPORTED_COUNTS, counts)
    else:
        require(mode == "daily", mode)
        for table in TABLES:
            if table != "reviews":
                require(counts[table] == IMPORTED_COUNTS[table], (table, counts[table]))
        require(counts["reviews"] >= IMPORTED_COUNTS["reviews"], counts["reviews"])


def t09(batch, mode="daily"):
    first = verify_only(batch)
    second = verify_only(batch)
    for result in (first, second):
        check_counts(result["tables"], mode)
        require(result["read_only"], "核对事务必须只读")
    require(first["batch"] == second["batch"], "两次连接核验结果不同")
    keys = ("pid", "database", "user", "tables", "read_only")
    return {
        "mode": mode,
        "connection_1": {k: first[k] for k in keys},
        "connection_2": {k: second[k] for k in keys},
        "formal_schema_baseline": formal_baseline(),
        "data_survived_reconnect": True,
    }



def t10(pg, batch, db, out):
    deploy = deployed(pg, db)
    holder = pg.connect(db, OWNER)
    holder.autocommit = False
    with holder.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s,%s)", (LOCK_CLASS, LOCK_KEY))
    results, errors = [], []
    ready = threading.Event()
    threads = []

    def worker():
        try:
            with closing(pg.connect(db, TEST_IMPORT)) as conn:
                ready.wait()
                result = import_batch(conn, batch)
                results.append({"pid": conn.get_backend_pid(), "inserted": result["inserted"],
                                "reused": result["reused"], "seconds": result["seconds"]})
        except Exception as exc:  # noqa: BLE001 - 把真实失败写入证据
            errors.append({"pid": locals().get("conn").get_backend_pid() if "conn" in locals() else None,
                           "error": repr(exc)})

    wait_rows = []
    query = """SELECT pid, wait_event_type, wait_event, state FROM pg_stat_activity
               WHERE datname=%s AND wait_event_type='Lock'
                 AND query LIKE '%%pg_advisory_xact_lock%%'"""
    try:
        for _ in range(2):
            thread = threading.Thread(target=worker, daemon=True)
            thread.start()
            threads.append(thread)
        ready.set()
        # 两个导入连接已开始等待事务级锁时，记录系统视图中的真实等待。
        deadline = time.time() + 8
        while time.time() < deadline:
            with closing(pg.connect(db, ADMIN)) as observer, observer.cursor() as cur:
                cur.execute(query, (db,))
                wait_rows = cur.fetchall()
            if len(wait_rows) >= 2:
                break
            time.sleep(0.05)
    finally:
        holder.rollback()
        holder.close()
        ready.set()
        for thread in threads:
            thread.join(timeout=30)
    require(len(wait_rows) >= 2, wait_rows)
    require(not any(thread.is_alive() for thread in threads), "并发导入线程未结束")
    require(not errors, errors)
    require(len(results) == 2, results)
    require(sum(r["inserted"]["movies"] for r in results) == 10, results)
    require(sum(r["reused"]["movies"] for r in results) == 10, results)
    with closing(pg.connect(db, OWNER)) as conn, conn.cursor() as cur:
        counts = table_counts(cur, ALL_TABLES)
        verify_batch(cur, batch)
    require(counts == IMPORTED_COUNTS, counts)
    out["databases"].append(deploy)
    return {
        "waiter_sessions": wait_rows,
        "workers": results,
        "all_table_counts": counts,
        "duplicate_rows": 0,
    }


def check_stats(conn, batch, mode):
    """在单个快照中用原表独立计算期望值，不记录用户名、正文或个人评分。"""
    with read_snapshot(conn) as cur:
        counts = table_counts(cur, ALL_TABLES)
        check_counts(counts, mode)
        verify_batch(cur, batch)
        cur.execute("SELECT count(*) FROM reviews WHERE origin='douban' AND user_id IS NULL")
        external = cur.fetchone()[0]
        require(external == IMPORTED_COUNTS["reviews"], external)
        cur.execute("""SELECT movie_id, average_rating, rating_count,
                              star_1, star_2, star_3, star_4, star_5
                       FROM movie_rating_stats ORDER BY movie_id""")
        stats = cur.fetchall()
        cur.execute("""SELECT movie_id, avg(stars), count(stars),
                              count(CASE WHEN stars=1 THEN 1 END),
                              count(CASE WHEN stars=2 THEN 1 END),
                              count(CASE WHEN stars=3 THEN 1 END),
                              count(CASE WHEN stars=4 THEN 1 END),
                              count(CASE WHEN stars=5 THEN 1 END)
                       FROM movies LEFT JOIN ratings USING(movie_id)
                       GROUP BY movie_id ORDER BY movie_id""")
        require(stats == cur.fetchall(), "评分视图与逐片原始投票不符")
        cur.execute("SELECT review_id, like_count FROM review_like_stats ORDER BY review_id")
        likes = cur.fetchall()
        cur.execute("""SELECT review_id, count(l.user_id)
                       FROM reviews LEFT JOIN review_likes l USING(review_id)
                       GROUP BY review_id ORDER BY review_id""")
        require(likes == cur.fetchall(), "点赞视图与逐条短评的点赞数不符")
        cur.execute((ROOT / "sql/ranking.sql").read_text(encoding="utf8"))
        ranking = cur.fetchall()
        cur.execute("""SELECT movie_id, avg(stars), count(*) FROM ratings
                       GROUP BY movie_id ORDER BY avg(stars) DESC, count(*) DESC, movie_id""")
        require(ranking == cur.fetchall(), "榜单与站内原始投票不符")
    require(len(stats) == counts["movies"] and len(likes) == counts["reviews"], counts)
    require(sum(row[2] for row in stats) == counts["ratings"], "总票数不符")
    require(sum(row[1] for row in likes) == counts["review_likes"], "总点赞数不符")
    return {
        "mode": mode, "read_only": True, "tables": counts,
        "zero_rating": sum(row[2] == 0 for row in stats),
        "null_average": sum(row[1] is None for row in stats),
        "zero_likes": sum(row[1] == 0 for row in likes),
        "ranking_rows": len(ranking), "external_reviews": external,
        "local_reviews": counts["reviews"] - external,
        "views_and_ranking_match_base_tables": True,
    }


def t11(batch, mode="daily"):
    with closing(formal_connect("app")) as conn:
        return check_stats(conn, batch, mode)



def run_command(args, timeout=600):
    environ = os.environ.copy()
    environ["PYTHONIOENCODING"] = "utf-8"
    started = time.perf_counter()
    proc = subprocess.run(
        args, cwd=ROOT, env=environ, capture_output=True, text=True,
        encoding="utf8", errors="replace", timeout=timeout,
    )
    return {
        "command": " ".join(str(x) for x in args),
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "seconds": round(time.perf_counter() - started, 3),
    }


def collection_results(junit, root=ROOT):
    """从 JUnit 逐项核对。只允许缺少未随仓库分发的原件导致的跳过。"""
    batch = root / "data/interim/offline/20261223T064131675797Z/movies.json"
    offline = root / "data/raw/offline"
    has_pages = any(p.is_file() and p.suffix.lower() in {".html", ".htm"}
                    for p in offline.glob("*"))
    snapshot_names = {
        "test_real_title_year_and_source", "test_real_summary_and_encoding",
        "test_real_comment_ids_and_full_text",
    }
    movie_ids = {m["douban_id"] for m in json.loads(
        (root / "data/clean/movies.json").read_text(encoding="utf-8")
    )}
    expected = {f"{name}[{mid}]" for name in snapshot_names for mid in movie_ids}
    base, snapshots, skipped = set(), set(), []
    batch_count = 0
    for case in ET.parse(junit).iter("testcase"):
        module = case.get("classname").split(".")[-1]
        name = case.get("name")
        key = f"{module}::{name}"
        require(case.find("failure") is None and case.find("error") is None, key)
        skip = case.find("skipped")
        reason = skip.get("message", "") if skip is not None else ""
        if key == "test_clean::test_real_relationships_and_text":
            batch_count += 1
            if batch.is_file():
                require(skip is None, key)
            else:
                require(reason == "本机无指定原批次", (key, reason))
        elif module == "test_real_snapshot":
            if has_pages:
                require(skip is None and name not in snapshots, key)
                snapshots.add(name)
            else:
                test = name.split("[")[0]
                require(reason.startswith("got empty parameter set") and
                        test in snapshot_names and test not in snapshots, (key, reason))
                snapshots.add(test)
                reason = "本机无离线详情页及其来源元数据"
        else:
            require(skip is None and key not in base, (key, reason))
            base.add(key)
        if skip is not None:
            skipped.append({"test": key, "reason": reason})
    require(len(base) == 114 and batch_count == 1, (len(base), batch_count))
    wanted = expected if has_pages else snapshot_names
    require(snapshots == wanted, {"missing": sorted(wanted - snapshots),
                                  "extra": sorted(snapshots - wanted)})
    return {"passed": len(base) + batch_count + len(snapshots) - len(skipped),
            "failed": 0, "skipped": len(skipped), "skip_details": skipped}


def t12(pg_bin):
    outcome = {"steps": {}}
    check = run_command([sys.executable, "-B", "-X", "utf8", "scripts/check_design.py"])
    require(check["returncode"] == 0, check)
    outcome["steps"]["check_design"] = {
        "returncode": check["returncode"],
        "output": check["stdout"].strip(), "seconds": check["seconds"],
    }
    db = run_command([
        sys.executable, "-B", "-X", "utf8", "scripts/verify_db.py", "--pg-bin", str(pg_bin)
    ])
    require(db["returncode"] == 0, db)
    match = re.search(r"(\{[^\n]+\}) temporary cluster removed: True", db["stdout"])
    require(match is not None, db["stdout"])
    db_summary = ast.literal_eval(match.group(1))
    require(db_summary["passed"] == 217 and db_summary["failed"] == 0
            and db_summary["skipped"] == 0 and db_summary["unexecuted"] == 0,
            db_summary)
    outcome["steps"]["verify_db_217"] = {
        "returncode": db["returncode"], "summary": db_summary,
        "seconds": db["seconds"], "temporary_cluster_removed": True,
    }
    old_tests = [
        "tests/test_clean.py", "tests/test_collect.py", "tests/test_collection_021.py",
        "tests/test_offline_audit.py", "tests/test_real_snapshot.py",
    ]
    with tempfile.TemporaryDirectory(prefix="douban-t12-") as temp:
        junit = Path(temp) / "collection.xml"
        pytest = run_command([
            sys.executable, "-B", "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider",
            "--tb=short", f"--junitxml={junit}", *old_tests,
        ])
        require(pytest["returncode"] == 0, pytest)
        results = collection_results(junit)
    outcome["steps"]["collection_cleaning"] = {
        "returncode": pytest["returncode"], **results,
        "seconds": pytest["seconds"], "summary": pytest["stdout"].strip().splitlines()[-1],
    }
    return outcome


def add(out, test_id, name, role, input_desc, expected, actual, started):
    out["tests"].append({
        "id": test_id, "name": name, "role": role, "steps": STEPS[test_id],
        "input": input_desc, "expected": expected, "actual": actual,
        "result": "PASS", "seconds": round(time.perf_counter() - started, 3),
    })


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, help="新建 JSON 证据文件，拒绝覆盖")
    parser.add_argument("--regression", action="store_true", help="同时执行 T12 回归")
    parser.add_argument("--mode", choices=("daily", "initial"), default="daily",
                        help="daily 允许站内互动，initial 额外要求正式库为首次导入状态")
    args = parser.parse_args(argv)
    if args.evidence and args.evidence.exists():
        parser.error("evidence file exists")
    bindir = args.pg_bin.resolve()
    started_all = time.perf_counter()
    out = {
        "start": datetime.now().astimezone().isoformat(),
        "mode": args.mode,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "driver": psycopg2.__version__,
        "formal_database": {"name": FORMAL_DB, "host": FORMAL_HOST, "port": FORMAL_PORT,
                            "postgres": "14.24"},
        "databases": [], "tests": [],
        "inputs": {},
    }
    batch = load_source(expected_sha256=FORMAL_MOVIES_SHA256)
    raw = json.loads((ROOT / "data/clean/movies.json").read_text(encoding="utf8"),
                     parse_float=Decimal)
    require(batch.movies_sha256 == FORMAL_MOVIES_SHA256, batch.movies_sha256)
    for relative in ("schema.sql", "sql/roles.sql", "data/clean/movies.json",
                     "data/clean/quality_report.json", "data/clean/rejected_records.json",
                     "scripts/import_data.py", "scripts/verify_import.py",
                     "scripts/dev_db.py", "scripts/db_config.py",
                     "requirements-db.txt", ".env.example", "README.md"):
        out["inputs"][relative] = sha256((ROOT / relative).read_bytes()).hexdigest()
    report = {"started": time.perf_counter()}
    with disposable(bindir, report) as pg:
        out["test_cluster_port"] = pg.port
        started = time.perf_counter()
        actual = t01(pg, batch, TEST_A, out)
        with closing(pg.connect(TEST_A, "lab_app")) as conn:
            actual["initial_stats"] = check_stats(conn, batch, "initial")
        add(out, "T01", "首次完整导入", "lab_import", "正式清洗文件",
            "14 表行数与字段内容符合基线", actual, started)

        before = snapshot_after_t01(pg, TEST_A)
        started = time.perf_counter()
        actual = t02(pg, batch, TEST_A, before)
        add(out, "T02", "重复导入幂等性", "lab_import", "同一正式清洗文件连续两次",
            "写入 0，主键、关联和业务内容不变", actual, started)

        started = time.perf_counter()
        actual = t03(raw, batch)
        add(out, "T03", "非法输入校验", "校验函数", "隔离的正式 JSON 深拷贝与临时文件",
            "缺失、非法评分、错误归属等被拒绝", actual, started)

        started = time.perf_counter()
        actual = t04(raw)
        add(out, "T04", "重复来源 ID", "校验函数", "构造重复电影来源与短评 ID",
            "在写入前被拒绝，库内仍不重复", actual, started)

        started = time.perf_counter()
        actual = t05(pg, batch, TEST_A)
        add(out, "T05", "已有数据冲突", "lab_import", "相同来源 ID 的异文/异常来源哈希",
            "明确报告冲突并回滚，不覆盖", actual, started)

        started = time.perf_counter()
        actual = t06(pg, batch, TEST_B, out)
        add(out, "T06", "事务回滚", "lab_import", "写入电影/来源/导演/类型后触发短评约束错误",
            "全批回滚，14 表仍为 0 行", actual, started)

        started = time.perf_counter()
        actual = t07(pg, batch, TEST_C, out)
        add(out, "T07", "已有业务数据保护", "lab_app + lab_import",
            "先建用户、评分、短评、状态、点赞、片单、关注，再正式导入",
            "原有站内数据全部保持不变", actual, started)

        started = time.perf_counter()
        actual = t08(pg, batch, TEST_A, out)
        actual["formal_target"] = formal_roles(batch)
        add(out, "T08", "数据库角色权限", "lab_app / lab_import / 正式库受限角色",
            "模式与表权限、外评 RLS、来源写保护",
            "导入角色可写；业务角色非法写被拒绝", actual, started)

        started = time.perf_counter()
        actual = t09(batch, args.mode)
        add(out, "T09", "数据持久化", "正式库 new_douban_app", "关闭并重新建立两条独立连接",
            "两次均能读到 10 部电影、30 条外评和原字段", actual, started)

        started = time.perf_counter()
        actual = t10(pg, batch, TEST_D, out)
        add(out, "T10", "并发重复导入", "两个 lab_import 独立连接", "第三连接持事务级导入锁以制造真实竞争",
            "排队后一个写入、一个复用，无重复无残缺", actual, started)

        started = time.perf_counter()
        actual = t11(batch, args.mode)
        add(out, "T11", "业务统计核对", "正式库 new_douban_app", args.mode,
            "评分、点赞与榜单符合原表，initial 另要求零互动", actual, started)

        if args.regression:
            started = time.perf_counter()
            actual = t12(bindir)
            add(out, "T12", "完整回归测试", "子进程",
                "采集清洗、217 项数据库检查、第 06 轮文档核对",
                "三组均执行，仅允许缺少原始批次或网页时跳过相应测试", actual, started)
            print("T12 collection_cleaning:", actual["steps"]["collection_cleaning"]["summary"])
        else:
            out["tests"].append({
                "id": "T12", "name": "完整回归测试", "result": "NOT_EXECUTED",
                "reason": "未传 --regression",
            })
    out["temporary_cluster_removed"] = report.get("temporary_cluster_removed")
    out["summary"] = {
        "passed": sum(t["result"] == "PASS" for t in out["tests"]),
        "failed": sum(t["result"] == "FAIL" for t in out["tests"]),
        "skipped": sum(t["result"] == "SKIPPED" for t in out["tests"]),
        "unexecuted": sum(t["result"] == "NOT_EXECUTED" for t in out["tests"]),
        "seconds": round(time.perf_counter() - started_all, 3),
    }
    if args.evidence:
        with args.evidence.open("x", encoding="utf8") as stream:
            json.dump(out, stream, ensure_ascii=False, indent=2, default=str)
            stream.write("\n")
    print(json.dumps(out["summary"], ensure_ascii=False))
    for item in out["tests"]:
        print(item["id"], item["result"], item.get("seconds", ""))
    print("temporary cluster removed:", out["temporary_cluster_removed"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
