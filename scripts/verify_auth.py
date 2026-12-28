"""第 08 轮验收：运行认证/记录测试和第 07 轮回归，输出机器可读证据。

所有写入仅在一次性 PostgreSQL 集群。正式库 T08/T09/T11 与行数核对均只读。
"""
import argparse
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


def run(command, env, timeout=600):
    started = time.perf_counter()
    proc = subprocess.run(
        command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, capture_output=True,
        text=True, encoding="utf8", errors="replace", timeout=timeout,
    )
    return {
        "command": " ".join(str(item) for item in command),
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "seconds": round(time.perf_counter() - started, 3),
    }


def parse_junit(path):
    root = ET.parse(path).getroot()
    cases = []
    counts = {"PASS": 0, "FAIL": 0, "SKIPPED": 0}
    for case in root.iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            result = "FAIL"
        elif case.find("skipped") is not None:
            result = "SKIPPED"
        else:
            result = "PASS"
        counts[result] += 1
        cases.append({
            "node": f"{case.attrib.get('classname', '')}::{case.attrib.get('name', '')}",
            "result": result,
            "seconds": float(case.attrib.get("time", 0)),
        })
    return cases, counts


def formal_counts():
    sys.path.insert(0, str(ROOT / "scripts"))
    from db_config import connect, read_snapshot
    with closing(connect("app")) as conn:
        with read_snapshot(conn) as cur:
            cur.execute(
                """SELECT current_database(), current_user,
                          current_setting('server_version')"""
            )
            database, user, version = cur.fetchone()
            cur.execute(
                """SELECT (SELECT count(*) FROM users),
                          (SELECT count(*) FROM movies),
                          (SELECT count(*) FROM movie_sources),
                          (SELECT count(*) FROM reviews WHERE origin='douban'),
                          (SELECT count(*) FROM reviews WHERE origin='local'),
                          (SELECT count(*) FROM ratings),
                          (SELECT count(*) FROM movie_statuses),
                          (SELECT count(*) FROM review_likes),
                          (SELECT count(*) FROM movie_lists),
                          (SELECT count(*) FROM movie_list_items),
                          (SELECT count(*) FROM follows)"""
            )
            values = cur.fetchone()
    labels = ("users", "movies", "movie_sources", "douban_reviews", "local_reviews",
              "ratings", "movie_statuses", "review_likes", "movie_lists",
              "movie_list_items", "follows")
    return {
        "database": database, "role": user, "server_version": version,
        "counts": dict(zip(labels, values)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--mode", choices=("daily", "initial"), default="daily")
    parser.add_argument("--output", type=Path, required=True,
                        help="新建 JSON 证据文件，拒绝覆盖")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("evidence file exists")
    args.output.parent.mkdir(parents=True, exist_ok=True)

    bindir = args.pg_bin.resolve()
    env = os.environ.copy()
    env["DOUBAN_TEST_PG_BIN"] = str(bindir)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("DOUBAN_SESSION_SECRET", None)
    started_at = datetime.now().astimezone().isoformat()
    start = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="db08-auth-") as temporary:
        temp = Path(temporary)
        junit = temp / "auth.xml"
        auth = run([
            sys.executable, "-B", "-X", "utf8", "-m", "pytest", "-q", "-rs",
            "-p", "no:cacheprovider", "--tb=short", "--junitxml", str(junit),
            "tests/auth",
        ], env)
        cases, counts = parse_junit(junit) if junit.is_file() else ([], {})
        regression_evidence = temp / "round07.json"
        regression = run([
            sys.executable, "-B", "-X", "utf8", "scripts/verify_import.py",
            "--pg-bin", str(bindir), "--mode", args.mode, "--regression", "--evidence",
            str(regression_evidence),
        ], env)
        regression_json = (
            json.loads(regression_evidence.read_text(encoding="utf8"))
            if regression_evidence.is_file() else None
        )

    before = ROOT / "data/interim/db08/privileges_before.json"
    after = ROOT / "data/interim/db08/privileges_after.json"
    auth_ok = auth["returncode"] == 0 and bool(cases) and counts == {
        "PASS": len(cases), "FAIL": 0, "SKIPPED": 0
    }
    reg_ok = (
        regression["returncode"] == 0 and regression_json is not None
        and regression_json["summary"]["failed"] == 0
        and regression_json["summary"]["skipped"] == 0
        and regression_json["summary"]["unexecuted"] == 0
        and regression_json["summary"]["passed"] == 12
    )
    result = {
        "round": "08.1",
        "mode": args.mode,
        "start": started_at,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "tests": {
            "auth_and_records": {
                "command": auth["command"],
                "returncode": auth["returncode"],
                "summary": counts,
                "test_cases": cases,
                "stdout_summary": auth["stdout"].strip().splitlines()[-1] if auth["stdout"].strip() else "",
                "seconds": auth["seconds"],
            },
            "round07_regression": {
                "command": regression["command"],
                "returncode": regression["returncode"],
                "summary": regression_json["summary"] if regression_json else None,
                "checks": {
                    item["id"]: (item["actual"]["formal_target"] if item["id"] == "T08"
                                 else item["actual"]["initial_stats"] if item["id"] == "T01"
                                 else item["actual"])
                    for item in regression_json["tests"]
                    if item["id"] in ("T01", "T08", "T09", "T11")
                } if regression_json else {},
                "tests": [
                    {"id": item["id"], "name": item["name"],
                     "result": item["result"], "seconds": item.get("seconds")}
                    for item in regression_json["tests"]
                ] if regression_json else [],
                "t12": next(
                    (item["actual"] for item in regression_json["tests"]
                     if item["id"] == "T12"), None
                ) if regression_json else None,
                "temporary_cluster_removed": regression_json.get("temporary_cluster_removed")
                if regression_json else None,
                "seconds": regression["seconds"],
            },
        },
        "historical_round08_role_permission_change": {
            "approved_by_user": "第 08 轮实施方案正式批准，方案 B",
            "migration_file": "sql/round08_users_permissions.sql",
            "before": json.loads(before.read_text(encoding="utf8")) if before.is_file() else None,
            "after": json.loads(after.read_text(encoding="utf8")) if after.is_file() else None,
        },
        "formal_database": formal_counts(),
        "source_inputs": {
            str(path.relative_to(ROOT).as_posix()):
            __import__("hashlib").sha256(path.read_bytes()).hexdigest()
            for path in [
                *sorted((ROOT / "app").rglob("*.py")),
                *sorted((ROOT / "tests/auth").glob("*.py")),
                ROOT / "sql/roles.sql",
                ROOT / "sql/round08_users_permissions.sql",
                ROOT / "scripts/db_cases.py",
                ROOT / "scripts/check_design.py",
                ROOT / "scripts/db_config.py",
                ROOT / "scripts/dev_db.py",
                ROOT / "scripts/import_data.py",
                ROOT / "docs/数据库设计.pdf",
                ROOT / "scripts/verify_import.py",
                ROOT / "scripts/verify_auth.py",
                ROOT / "requirements-web.txt",
                ROOT / ".env.example",
                ROOT / "README.md",
            ]
        },
        "seconds": round(time.perf_counter() - start, 3),
    }
    result["summary"] = {
        "auth_passed": counts.get("PASS", 0),
        "auth_failed": counts.get("FAIL", 0),
        "auth_skipped": counts.get("SKIPPED", 0),
        "round07_passed": regression_json["summary"]["passed"] if regression_json else 0,
        "round07_failed": regression_json["summary"]["failed"] if regression_json else 1,
        "round07_skipped": regression_json["summary"]["skipped"] if regression_json else 0,
        "round07_unexecuted": regression_json["summary"]["unexecuted"] if regression_json else 0,
        "all_passed": bool(auth_ok and reg_ok),
    }
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, default=str)
        stream.write("\n")
    print(json.dumps(result["summary"], ensure_ascii=False))
    if auth["returncode"] != 0:
        print(auth["stdout"][-2000:], file=sys.stderr)
        print(auth["stderr"][-2000:], file=sys.stderr)
    if regression["returncode"] != 0:
        print(regression["stdout"][-2000:], file=sys.stderr)
        print(regression["stderr"][-2000:], file=sys.stderr)
    return 0 if auth_ok and reg_ok else 1


if __name__ == "__main__":
    sys.exit(main())
