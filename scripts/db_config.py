"""用户级开发配置。显式环境优先，项目实例的口令仅在当前 Windows 账户下解密。"""
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local")) / "NewDouban" / "pg14"
DB = "new_douban_dev"
HOST, PORT = "127.0.0.1", 54320
APP, IMPORT = "new_douban_app", "new_douban_import"
OWNER, ADMIN = "new_douban_owner", "new_douban_bootstrap"


def protect(value, decrypt=False):
    """PowerShell 的用户级 DPAPI。仅通过匿名管道传值，不出现在命令行。"""
    operation = ("$s=ConvertTo-SecureString -String $v; "
                 "[System.Net.NetworkCredential]::new('', $s).Password" if decrypt else
                 "ConvertFrom-SecureString -SecureString "
                 "(ConvertTo-SecureString -AsPlainText -Force -String $v)")
    # PowerShell 7 的模块目录可能让 Windows PowerShell 5.1 加载不兼容的安全模块。
    native = Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0"
    env = {key: val for key, val in os.environ.items()
           if not key.upper().startswith(("DOUBAN_", "PGPASSWORD", "PSMODULEPATH"))}
    env["PSModulePath"] = str(native / "Modules")
    proc = subprocess.run([native / "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                           "$ErrorActionPreference='Stop'; $v=[Console]::ReadLine(); "+operation],
                          input=(value+"\n").encode("ascii"), env=env, capture_output=True, timeout=25,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode or not proc.stdout.strip():
        raise RuntimeError("Windows 用户凭据保护失败，请用初始化实例的 Windows 账户运行")
    return proc.stdout.decode("ascii").strip()


def local_secret(role):
    path = HOME / (role + ".dpapi")
    if not path.is_file():
        raise RuntimeError("未找到本地实例凭据，请先初始化或设置专用连接环境变量")
    return protect(path.read_text("ascii"), decrypt=True)


@contextmanager
def read_snapshot(conn):
    """对空闲连接只约束本次事务，退出后不改变调用方的会话默认值。"""
    if conn.autocommit or conn.get_transaction_status() != psycopg2.extensions.TRANSACTION_STATUS_IDLE:
        raise RuntimeError("只读核对需要空闲的非自动提交连接")
    with conn, conn.cursor() as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        cur.execute("SHOW transaction_read_only")
        if cur.fetchone()[0] != "on":
            raise RuntimeError("未能启用只读核对事务")
        yield cur


def connect(role="app"):
    """默认只连接业务角色。显式改目标时不可携带默认实例的凭据。"""
    if role not in ("app","import"):
        raise ValueError("不支持的角色")
    prefix = "DOUBAN_DB_" + ("IMPORT_" if role=="import" else "")
    expected = APP if role=="app" else IMPORT
    user = os.getenv(prefix+"USER", expected)
    host = os.getenv("DOUBAN_DB_HOST", HOST)
    port = int(os.getenv("DOUBAN_DB_PORT", PORT))
    db = os.getenv("DOUBAN_DB_NAME", DB)
    password = os.getenv(prefix+"PASSWORD")
    if not password:
        if (host,port,db,user) != (HOST,PORT,DB,expected):
            raise RuntimeError("自定义连接必须明确设置对应角色密码")
        password = local_secret(expected)
    if not db.replace("_","").isalnum():
        raise ValueError("数据库名仅允许字母、数字和下划线")
    conn = psycopg2.connect(user=user, password=password, host=host, port=port, dbname=db,
                            connect_timeout=6, options="-c search_path=public -c timezone=UTC "
                            "-c statement_timeout=30000 -c lock_timeout=15000")
    try:
        with read_snapshot(conn) as cur:
            cur.execute("""SELECT current_database(),current_user,current_schema(),rolsuper,
                         rolbypassrls,has_schema_privilege('public','CREATE'),
                         has_schema_privilege('public','USAGE'),row_security_active('reviews'),
                         has_table_privilege('movie_sources','INSERT')
                         FROM pg_roles WHERE rolname=current_user""")
            if cur.fetchone() != (db,user,"public",False,False,False,True,True,role=="import"):
                raise RuntimeError("连接身份、模式或权限不符，已停止")
        return conn
    except Exception:
        conn.close()
        raise
