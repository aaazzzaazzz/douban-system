"""第 08 轮 users 最小权限收紧后的实际数据库权限测试。"""
from contextlib import closing

import psycopg2
import pytest


def _owner(auth_database):
    return closing(auth_database.connect("lab_owner"))


def test_app_role_has_only_required_users_privileges(auth_database):
    with _owner(auth_database) as conn:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO users(username,password_hash,nickname) "
                    "VALUES (%s,%s,%s) RETURNING user_id",
                    ("role_probe", "not-a-real-hash", "权限探针"),
                )
                user_id = cur.fetchone()[0]

    with closing(auth_database.connect("lab_app")) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT has_table_privilege('users','SELECT'),
                          has_table_privilege('users','INSERT'),
                          has_table_privilege('users','UPDATE'),
                          has_table_privilege('users','DELETE'),
                          has_column_privilege('users','session_version','UPDATE'),
                          has_column_privilege('users','password_hash','UPDATE'),
                          has_column_privilege('users','nickname','UPDATE')"""
            )
            assert cur.fetchone() == (True, True, False, False, True, False, False)
        conn.rollback()
        for statement in (
            "UPDATE users SET nickname='不应成功' WHERE user_id=%s",
            "UPDATE users SET password_hash='不应成功' WHERE user_id=%s",
            "DELETE FROM users WHERE user_id=%s",
        ):
            try:
                conn.rollback()
                with conn.cursor() as cur:
                    cur.execute(statement, (user_id,))
            except psycopg2.Error as exc:
                assert exc.pgcode == "42501", (statement, exc.pgcode)
                conn.rollback()
            else:
                raise AssertionError(f"业务角色不应被允许: {statement}")

        with conn.cursor() as cur:
            cur.execute(
                "UPDATE users SET session_version=session_version+1 "
                "WHERE user_id=%s RETURNING session_version",
                (user_id,),
            )
            assert cur.fetchone() == (1,)
        conn.rollback()

    with closing(auth_database.connect("lab_owner")) as conn:
        with conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE user_id=%s", (user_id,))


def test_import_role_still_has_no_users_access(auth_database):
    with closing(auth_database.connect("lab_import")) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT has_table_privilege('users','SELECT'),
                          has_table_privilege('users','INSERT'),
                          has_table_privilege('users','UPDATE'),
                          has_table_privilege('users','DELETE')"""
            )
            assert cur.fetchone() == (False, False, False, False)
        conn.rollback()
    with closing(auth_database.connect("lab_owner")) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT count(*) FROM pg_policies
                   WHERE schemaname='public' AND tablename='reviews'
                   AND policyname IN ('read_reviews','publish_local','edit_local',
                                      'remove_local','import_external')"""
            )
            assert cur.fetchone() == (5,)
