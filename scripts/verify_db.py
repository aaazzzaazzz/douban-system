"""第 05 轮专用。只启动临时 PostgreSQL，不接受现有数据库连接串。"""
import argparse
import json
import os
import platform
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import closing, contextmanager
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import psycopg2
from psycopg2 import sql

from db_cases import check_catalog, require

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("lab_owner", "lab_app", "lab_import")
ADMIN = "lab_bootstrap"


class Cluster:
    def __init__(self, base, bindir):
        self.base = base
        self.data = base / "pgdata"
        self.bindir = bindir
        self.secrets = {r: secrets.token_urlsafe(32) for r in (*ROLES, ADMIN)}
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PG")}
        self.env.update(PGCLIENTENCODING="UTF8", LC_MESSAGES="C")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]

    def command(self, name, *args, user=None):
        env = self.env.copy()
        if user:
            env["PGPASSWORD"] = self.secrets[user]
        exe = self.bindir / (name + (".exe" if os.name == "nt" else ""))
        # Windows 的服务子进程可能继承管道写端。文件句柄无需等待 EOF。
        with (self.base / (name + ".out")).open("w+b") as log:
            p = subprocess.run([exe, *args], cwd=self.base, env=env, stdin=subprocess.DEVNULL,
                               stdout=log, stderr=subprocess.STDOUT,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=100)
            log.seek(0)
            output = log.read().decode("utf-8", "replace")
        for secret in self.secrets.values():
            output = output.replace(secret, "[redacted]")
        if p.returncode:
            raise RuntimeError(f"{name} exit={p.returncode}\n{output[-1800:]}")
        return output.strip()

    def start(self):
        pw = self.base / "initial"
        try:
            pw.write_text(self.secrets[ADMIN] + "\n", encoding="ascii")
            self.command("initdb", "-D", self.data, "-U", ADMIN, "-A", "scram-sha-256",
                         "--encoding=UTF8", "--locale=C", "--pwfile", pw)
        finally:
            pw.unlink(missing_ok=True)
        opts = f"-h 127.0.0.1 -p {self.port} -c timezone=UTC -c log_min_error_statement=panic"
        if os.name != "nt":
            opts += " -c unix_socket_directories=''"
        self.command("pg_ctl", "-D", self.data, "-l", self.base/"pg.log",
                     "-o", opts, "-w", "start")
        with closing(self.connect("postgres", ADMIN)) as conn, conn.cursor() as cur:
            conn.autocommit = True
            cur.execute("SHOW data_directory")
            require(Path(cur.fetchone()[0]).samefile(self.data), "wrong cluster")
            for role in ROLES:
                cur.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS "
                                    "NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD %s")
                            .format(sql.Identifier(role)), (self.secrets[role],))

    def connect(self, db, role):
        return psycopg2.connect(host="127.0.0.1", port=self.port, dbname=db, user=role,
                                password=self.secrets[role], connect_timeout=6,
                                options="-c statement_timeout=15000 -c search_path=public")

    def prepare(self, db):
        with closing(self.connect("postgres", ADMIN)) as conn, conn.cursor() as cur:
            conn.autocommit = True
            cur.execute(sql.SQL("CREATE DATABASE {} OWNER lab_owner TEMPLATE template0")
                        .format(sql.Identifier(db)))
        with closing(self.connect(db, ADMIN)) as conn, conn.cursor() as cur:
            cur.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
            cur.execute("GRANT USAGE, CREATE ON SCHEMA public TO lab_owner")
            conn.commit()
        with closing(self.connect(db, ROLES[0])) as conn, conn.cursor() as cur:
            cur.execute("""SELECT current_database(),current_user,current_schema(),version(),
                           current_setting('server_version_num')::int,
                           (SELECT count(*) FROM pg_tables WHERE schemaname NOT IN
                            ('pg_catalog','information_schema') AND schemaname NOT LIKE 'pg_toast%')""")
            row = cur.fetchone()
            require(row[:3] == (db, ROLES[0], "public") and row[5] == 0, str(row))
            require(140000 <= row[4] < 150000, "please use PostgreSQL 14")
            return dict(zip(("database","user","schema","version","version_num","initial_tables"), row))

    def psql(self, db, path):
        return self.command("psql", "-X", "-w", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1",
                            "-p", str(self.port), "-U", ROLES[0], "-d", db, "-v", "app_role=lab_app",
                            "-v", "import_role=lab_import", "-f", ROOT/path, user=ROLES[0])


@contextmanager
def disposable(bindir, report):
    parent = Path(tempfile.gettempdir()).resolve()
    base = Path(tempfile.mkdtemp(prefix="xdb05-", dir=parent)).resolve()
    require(base.parent == parent and base.name.startswith("xdb05-"), "unexpected workspace")
    pg = Cluster(base, bindir)
    report["port"] = pg.port
    try:
        pg.start()
        yield pg
    finally:
        if (pg.data/"postmaster.pid").exists():
            pg.command("pg_ctl", "-D", pg.data, "-m", "fast", "-w", "stop")
        require(not (pg.data/"postmaster.pid").exists() and base.resolve() == base,
                "refusing cleanup of an active or changed path")
        shutil.rmtree(base)
        report["temporary_cluster_removed"] = not base.exists()


def execute(pg, out, build_only):
    for db in ("xdb_check_a", "xdb_check_b"):
        info = pg.prepare(db)
        out["builds"].append(info)
        info["psql"] = {}
        for file in ("schema.sql", "sql/roles.sql", "tests/db/smoke.sql"):
            log = pg.psql(db, file)
            info["psql"][file] = {"exit": 0, "output": log}
        with closing(pg.connect(db, ROLES[0])) as conn, conn.cursor() as cur:
            cur.execute((ROOT/"tests/db/catalog.sql").read_text(encoding="utf8"))
            catalog = cur.fetchone()[0]
            info["counts"] = check_catalog(catalog)
            if "catalog" in out:
                require(catalog == out["catalog"], "catalog mismatch on independent rebuild")
            else:
                out["catalog"] = catalog
            cur.execute("SELECT " + "+".join("(SELECT count(*) FROM " + t + ")"
                                              for t in catalog["tables"]))
            require(cur.fetchone() == (0,), "smoke rollback")
        out["cases"].append(dict(id="D01-" + db[-1], role=ROLES[0], pre=db+" empty",
                                 input=list(info["psql"]), expected="exit 0, expected catalog, 0 rows",
                                 actual=info["counts"], result="PASS", evidence="builds/"+db+" + catalog"))
    if not build_only:
        from db_cases import run_cases
        run_cases(pg, "xdb_check_a", out, ROOT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path)
    parser.add_argument("--build-only", action="store_true", help="只运行 D01")
    parser.add_argument("--show", choices=["D0"+str(n) for n in range(1,10)])
    parser.add_argument("--evidence", type=Path, help="新建 JSON 证据文件，拒绝覆盖")
    args = parser.parse_args()
    if args.evidence and args.evidence.exists():
        parser.error("evidence file exists")
    if not args.pg_bin and not shutil.which("initdb"):
        parser.error("provide --pg-bin")
    bindir = args.pg_bin.resolve() if args.pg_bin else Path(shutil.which("initdb")).parent
    started = time.perf_counter()
    files = [ROOT/"schema.sql", *sorted((ROOT/"sql").glob("*.sql")),
             *sorted((ROOT/"tests/db").glob("*.sql")), Path(__file__).resolve(), ROOT/"scripts/db_cases.py"]
    out = dict(start=datetime.now().astimezone().isoformat(), platform=platform.platform(),
               python=platform.python_version(), driver=psycopg2.__version__, builds=[], cases=[],
               inputs={str(p.relative_to(ROOT).as_posix()): sha256(p.read_bytes()).hexdigest() for p in files})
    with disposable(bindir, out) as pg:
        print(pg.command("psql", "--version"), flush=True)
        execute(pg, out, args.build_only)
    groups = {f"D0{i}":sum(c["id"].startswith(f"D0{i}") for c in out["cases"]) for i in range(1,10)}
    require(args.build_only or all(groups.values()), "incomplete suite")
    out["summary"] = dict(groups=groups, passed=len(out["cases"]), failed=0, skipped=0,
                          unexecuted="D02-D09" if args.build_only else 0,
                          seconds=round(time.perf_counter()-started, 3))
    if args.evidence:
        with args.evidence.open("x", encoding="utf8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2, default=str)
            f.write("\n")
    if args.show == "D01":
        print(json.dumps(out["catalog"], ensure_ascii=False, indent=2))
    if args.show:
        for c in out["cases"]:
            if c["id"].startswith(args.show):
                print(c["id"], c["input"], c["actual"], c["result"])
    print(out["builds"][0]["version"], out["builds"][0]["counts"])
    print(out["summary"], "temporary cluster removed:", out["temporary_cluster_removed"])


if __name__ == "__main__":
    main()
