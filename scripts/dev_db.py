"""Windows 项目专用持久实例。只初始化新目录，不注册服务，不接管现有 PostgreSQL。"""
import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import psycopg2
from psycopg2 import sql
from psycopg2.extensions import encrypt_password

from db_config import ADMIN, APP, DB, HOME, HOST, IMPORT, OWNER, PORT, ROOT, local_secret, protect

DATA = HOME / "data"
MARK = HOME / "instance.json"


def tool(bindir, program, *args, role=None):
    env = {k:v for k,v in os.environ.items()
           if not k.upper().startswith(("PG","DOUBAN_DB_"))}
    env.update(PGCLIENTENCODING="UTF8", LC_MESSAGES="C")
    if role:
        env["PGPASSWORD"] = local_secret(role)
    # pg_ctl 的后台进程可继承输出句柄，避免在 Windows 等待管道 EOF。
    with (HOME / (program+".out")).open("wb") as log:
        proc = subprocess.run([bindir/(program+".exe"), *args], env=env, cwd=HOME,
                              stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                              timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
    output = (HOME/(program+".out")).read_bytes().decode("utf8","replace")
    if proc.returncode or "WARNING:" in output:
        raise RuntimeError(f"{program} 未正常完成，退出码 {proc.returncode}，检查本机 {program}.out")
    return output


def server_running(bindir):
    """用 pg_ctl 的官方状态码判断，避免把合法运行中的实例误判为停止。"""
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("PG", "DOUBAN_DB_"))}
    proc = subprocess.run(
        [bindir / ("pg_ctl.exe" if os.name == "nt" else "pg_ctl"),
         "-D", DATA, "status"],
        cwd=HOME, env=env, stdin=subprocess.DEVNULL, capture_output=True,
        timeout=20, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if proc.returncode not in (0, 3):
        raise RuntimeError(f"pg_ctl status 退出码 {proc.returncode}，无法确认实例状态，已停止操作")
    return proc.returncode == 0


def deployed(bindir, role, file):
    tool(bindir, "psql", "-X", "-w", "-v", "ON_ERROR_STOP=1",
         "-v", "app_role="+APP, "-v", "import_role="+IMPORT,
         "-h", HOST, "-p", str(PORT), "-d", DB, "-U", role,
         "-f", ROOT/file, role=role)
    print(file, role, "exit=0 warnings=0")


def admin(db):
    conn = psycopg2.connect(host=HOST, port=PORT, dbname=db, user=ADMIN,
                            password=local_secret(ADMIN), connect_timeout=6)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW data_directory")
            if not Path(cur.fetchone()[0]).samefile(DATA):
                raise RuntimeError("目录不符")
        return conn
    except Exception:
        conn.close()
        raise


def start(bindir):
    with socket.socket() as sock:
        sock.bind((HOST,PORT))
    opts = f"-h {HOST} -p {PORT} -c timezone=UTC -c log_min_error_statement=panic"
    tool(bindir,"pg_ctl","-D",DATA,"-l",HOME/"server.log","-o",opts,"-w","start")


def initialize(bindir):
    if HOME.exists():
        raise RuntimeError("该用户的项目实例目录已有内容。请使用 status，拒绝再次初始化")
    if not all((bindir/(p+".exe")).is_file() for p in ("initdb","pg_ctl","postgres","psql")):
        raise RuntimeError("请指定 PostgreSQL 14 bin 目录")
    with socket.socket() as sock:
        sock.bind((HOST,PORT))
    HOME.mkdir(parents=True,exist_ok=False)
    if " 14." not in tool(bindir,"initdb","--version"):
        raise RuntimeError("需要 PostgreSQL 14")
    for role in (ADMIN,OWNER,APP,IMPORT):
        with (HOME/(role+".dpapi")).open("x",encoding="ascii") as f:
            f.write(protect(secrets.token_urlsafe(36)))
    pw = HOME / "first.pw"
    try:
        with pw.open("x",encoding="ascii") as f:
            f.write(local_secret(ADMIN)+"\n")
        tool(bindir,"initdb","-D",DATA,"-U",ADMIN,"-A","scram-sha-256",
             "--encoding=UTF8","--locale=C","--pwfile",pw)
    finally:
        pw.unlink(missing_ok=True)
    MARK.write_text(json.dumps({"bin":str(bindir),"db":DB,"port":PORT}),encoding="utf8")
    start(bindir)
    with closing(admin("postgres")) as conn, conn.cursor() as cur:
        cur.execute("SELECT datname FROM pg_database WHERE datname=%s",(DB,))
        if cur.fetchone():
            raise RuntimeError("目标库已存在")
        cur.execute("SELECT rolname FROM pg_roles WHERE rolname=ANY(%s)",([OWNER,APP,IMPORT],))
        if cur.fetchall():
            raise RuntimeError("已有同名角色")
        for role in (OWNER,APP,IMPORT):
            verifier = encrypt_password(local_secret(role),role,conn,algorithm="scram-sha-256")
            cur.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS NOINHERIT "
                                "NOCREATEDB NOCREATEROLE PASSWORD %s").format(sql.Identifier(role)),
                        (verifier,))
        cur.execute(sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0")
                    .format(sql.Identifier(DB),sql.Identifier(OWNER)))
    with closing(admin(DB)) as conn, conn.cursor() as cur:
        cur.execute("""SELECT current_database(),version(),current_schema(),
                       (SELECT count(*) FROM pg_tables WHERE schemaname='public')""")
        info = cur.fetchone()
        print("before",info)
        if info[0]!=DB or info[2:]!=("public",0):
            raise RuntimeError("拒绝在非空库上部署")
        cur.execute("REVOKE CREATE, USAGE ON SCHEMA public FROM PUBLIC")
        cur.execute(sql.SQL("GRANT USAGE, CREATE ON SCHEMA public TO {}").format(sql.Identifier(OWNER)))
    deployed(bindir,OWNER,"schema.sql")
    # 由模式所有者部署原权限脚本，避免 lab_owner 无权转授权的问题。
    deployed(bindir,ADMIN,"sql/roles.sql")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["init","start","status","stop"])
    parser.add_argument("--pg-bin",type=Path)
    args=parser.parse_args()
    if args.action=="init":
        if not args.pg_bin:
            parser.error("init 需要 --pg-bin")
        initialize(args.pg_bin.resolve())
    if not MARK.is_file() or not (DATA/"PG_VERSION").is_file():
        raise RuntimeError("未找到本项目实例")
    meta=json.loads(MARK.read_text(encoding="utf8"))
    if meta["db"]!=DB or meta["port"]!=PORT or (DATA/"PG_VERSION").read_text().strip()!="14":
        raise RuntimeError("本机项目标识不符")
    bindir=Path(meta["bin"])
    if args.action=="start" and not server_running(bindir):
        # 锁文件的判断和处理交给 PostgreSQL，避免状态查询与启动之间误删有效锁。
        start(bindir)
    if not server_running(bindir):
        print(DB, "stopped")
        return 0 if args.action=="stop" else 1
    with closing(admin(DB)) as conn, conn.cursor() as cur:
        cur.execute("""SELECT current_database(),current_setting('server_version'),inet_server_addr(),
                       inet_server_port(),count(*) FROM pg_tables WHERE schemaname='public'""")
        print("instance",cur.fetchone())
        cur.execute("""SELECT rolname, has_schema_privilege(rolname,'public','USAGE'),
                       has_schema_privilege(rolname,'public','CREATE')
                       FROM pg_roles WHERE rolname=ANY(%s) ORDER BY 1""",([OWNER,APP,IMPORT],))
        print("USAGE CREATE",cur.fetchall())
    if args.action=="stop":
        tool(bindir,"pg_ctl","-D",DATA,"-m","smart","-w","stop")
        print(DB,"stopped")
    return 0


if __name__=="__main__":
    try:
        sys.exit(main())
    except psycopg2.Error as exc:
        sys.exit("初始化或连接失败："+str(exc.pgcode)+" "+(exc.diag.message_primary or "请检查项目实例日志"))
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
