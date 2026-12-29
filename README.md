# 新豆瓣电影系统

基于 PostgreSQL 14 和 FastAPI 的电影评分与兴趣社区。网页支持电影检索、分类筛选、评分、短评、观看状态、高分榜、片单、点赞、关注和动态。随仓库提供 10 部电影和 30 条外部短评。

## 课程验收入口

| 材料 | 文件 |
| --- | --- |
| 数据库设计 | [数据库设计.pdf](docs/数据库设计.pdf)，含完整 ER 图、字段字典、约束与索引说明 |
| 测试用例 | [测试用例.pdf](docs/测试用例.pdf)，含 40 个场景和蓝色主题实测截图 |
| 开发记录 | [数据库实测数据](docs/第06轮实测.json) · [报告复测结果](#报告复测结果) |
| 代码与数据 | [建表脚本](schema.sql) · [授权脚本](sql/roles.sql) · [清洗数据](data/clean/movies.json) · [导入程序](scripts/import_data.py) · [采集脚本](scripts/collect.py) · [清洗脚本](scripts/clean.py) |

项目完成报告及 AI 使用日志单独提交至水杉。学生提出 14 张候选表，比较方案并确认互动拆表、评分统计、外评权限等业务规则。AI 协助核对需求、评审方案，按确认的设计编写 SQL、采集与导入脚本、后端和网页，并执行测试和修复。具体分工见项目完成报告第四部分。

### 快速演示（Windows PowerShell）

安装 Python 3.12 和 PostgreSQL 14，进入仓库根目录，将最后一行的路径替换为本机 PostgreSQL 14 的 `bin` 目录。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-db.txt -r requirements-web.txt -r requirements-collect.txt
.\.venv\Scripts\python.exe -B -X utf8 scripts/demo_interactions.py --pg-bin 'D:\PostgreSQL\14\bin'
```

打开[演示首页](http://127.0.0.1:8010/)。程序在独立的临时 PostgreSQL 实例中建表、授权和导入数据，按 Ctrl+C 退出时清理。仓库附带 10 张示例电影海报，无需另存豆瓣网页。需要保留用户数据时，请按 §3–5 和 §6.4 初始化持久库并启动服务。若 Windows 保留了端口 54320，可先用上述临时实例演示。

**从[本机首页](http://127.0.0.1:8000/)开始操作。** 首次建库、导入见下文，常规服务启动见 §6.4。双账号演示用 §13 的临时数据库，不需要打开接口文档。

### 报告复测结果

《项目完成报告》第五部分与[测试用例第 1 页](docs/测试用例.pdf)采用 2026 年 12 月 29 日的同一次复测。开发库只读，写入测试使用一次性 PostgreSQL 14.24 集群。下表按导入验收记录和四组 JUnit 结果统计。

| 检查范围 | 通过 | 失败 | 跳过 | 用时（秒） |
| --- | ---: | ---: | ---: | ---: |
| 导入与回归 T01–T12 | 12 | 0 | 0 | 86.077 |
| 认证与维护 | 38 | 0 | 0 | 43.605 |
| 电影查询与详情 | 32 | 0 | 0 | 33.472 |
| 评分、片单与社区互动 | 58 | 0 | 0 | 141.955 |
| 浏览器、表单与海报 | 4 | 0 | 0 | 47.793 |
| 合计 | 144 | 0 | 0 | — |

T12 在上表只计一次。复测机保留原始网页和采集批次，T12 内的 145 项采集清洗测试、217 项数据库检查和 1 项设计文档核对均通过。直接下载仓库时，采集清洗部分应为 114 项通过、4 项跳过，原因见 §6.2。测试用例 PDF 中的 40 个业务场景与上表共用测试证据，不另行累加。

### 分轮验收记录

下列记录保留各轮当时的结果和截图。第 08 轮认证测试有 31 项，第 08.1 轮新增 7 项维护检查。第 14 轮共通过 143 项，包含 3 项网页测试。12 月 29 日复测增加了[本地海报检查](tests/interactions/test_web.py)，网页组增至 4 项，10 张海报均正常加载。当前蓝色界面见[测试用例第 12–13 页](docs/测试用例.pdf)。

- 老师任务书最高依据：《大作业二：豆瓣系统开发.pdf》7 页，原件不在仓库中。
- [数据库设计](docs/数据库设计.pdf) · [测试用例](docs/测试用例.pdf)
- [第 14 轮网页实测](docs/第14轮验收.json) · [当轮截图](docs/screenshots/round14/)
- [第 13 轮社区互动](docs/第13轮验收.json) · [第 12 轮片单](docs/第12轮验收.json) · [第 11 轮统计与榜单](docs/第11轮验收.json)
- [第 10 轮互动](docs/第10轮验收.json) · [第 09 轮电影检索](docs/第09轮验收.json)
- [第 08.1 轮维护回归](docs/第08.1轮验收.json) · [第 08 轮认证](docs/第08轮验收.json)
- [第 07 轮导入与回归实测记录](docs/第07轮验收.json)

## 1. 当前唯一正式数据源

示例电影与短评只从 `movies.json` 读取。另两个文件用于核验，不产生业务行。程序不合并历史批次，不重新采集，也不修改原始 HTML。

| 文件 | 用途 |
| --- | --- |
| [data/clean/movies.json](data/clean/movies.json) | 10 部电影、10 位导演、15 种类型、29 条类型关联、30 条外部短评 |
| [data/clean/quality_report.json](data/clean/quality_report.json) | 清洗质量统计，其中的 `movies_sha256` 为正式文件摘要 |
| [data/clean/rejected_records.json](data/clean/rejected_records.json) | 拒绝清单，当前为 `[]` |

`movies.json` 的冻结摘要为：

```text
5c3f312b55500f6c6d798e681687f1523e84d3b03d101e692867d9b99af1b373
```

在线脚本遇到指向安全验证的 HTTP 302 后停止。首部电影验证后，经学生授权，AI 在 Chrome 中逐一保存其余 9 部电影的公开详情页。程序对 10 份网页离线解析并清洗。学生确认原文件修改时间即浏览器保存时间，故本批记录为 `offline` 和 `confirmed_file_mtime`。原始网页不随仓库分发。

## 2. 环境要求与依赖

- Windows 11，PowerShell 5.1 或更高。本机第 08 轮命令执行器实测为 Windows PowerShell 5.1.26100；旧文档中的 PowerShell 7.7.0 不代表本次执行器。
- Python 3.12（本项目实测 3.12.7）。
- PostgreSQL 14 服务端和客户端工具，本项目实测 **14.24**；客户端工具包括 `initdb`、`pg_ctl`、`postgres`、`psql`。
- Python 驱动：`psycopg2-binary>=2.9.9,<3`，实测 2.9.11。数据库层不需要 psycopg 3。
- 第 08 轮 Web/认证依赖见 `requirements-web.txt`，实际版本：FastAPI 0.104.1、Starlette 0.27.0、Uvicorn 0.24.0、Pydantic 2.5.0、argon2-cffi 25.1.0、itsdangerous 2.2.0、httpx 0.25.2。
- 采集清洗测试另需要 `requirements-collect.txt` 中的依赖。

```powershell
Set-Location -LiteralPath '<项目根目录>'
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-db.txt -r requirements-web.txt -r requirements-collect.txt
python --version
python -c "import psycopg2, pytest, fastapi, argon2; print(psycopg2.__version__, pytest.__version__)"
```

若不使用虚拟环境，直接使用已有的 Python 3.12 环境也可以；本机已验证 `python` 指向 3.12.7。

## 3. 本项目 PostgreSQL 拓扑

本机同时安装了 14 和 18 的服务：14 服务在运行，18 服务停止。项目**不接管、不修改**系统已有的 PostgreSQL 服务和数据库，也不使用其他数据库替代。

项目采用**独立的持久 PostgreSQL 14 实例**：

| 项目 | 值 |
| --- | --- |
| 数据库名 | `new_douban_dev` |
| 主机 | `127.0.0.1` |
| 项目实例端口 | `54320` |
| 服务端版本 | PostgreSQL 14.24 |
| 数据目录 | `%LOCALAPPDATA%\NewDouban\pg14\data` |
| 项目专用角色 | `new_douban_bootstrap`（初始化超级用户）、`new_douban_owner`（对象所有者）、`new_douban_app`（业务）、`new_douban_import`（导入） |
| 密码保存 | 仅由当前 Windows 账户可通过 DPAPI 解密，位于项目外的 `%LOCALAPPDATA%\NewDouban\pg14\*.dpapi` |
| 测试实例 | 各验收脚本每次在系统临时目录新建一次性集群并清理，端口随机；不复用 `new_douban_dev` |

`54320` 是项目专用端口。首次准备时尝试过原定的 `55432`，Windows 将其置于 TCP 排除区间，绑定返回 `WinError 10013`，因此改用未被保留的 `54320`。这个选择只涉及本项目的本地实例，没有改变系统现有服务的端口或配置。

该实例不是 Windows 服务，机器重启或某些会话结束后进程可能停止，但**数据目录不会删除**。下次使用前运行 `start`，数据会保留。`start` 会先用 `pg_ctl status` 判断真实运行状态，只有确认无服务时才清除可能残留的过期 PID 文件。

### 3.1 首次初始化

以下命令只应在尚不存在项目实例目录时执行；`init` 会拒绝覆盖已有目录。

```powershell
$bin = 'D:\PostgreSQL\14\bin'
python -B -X utf8 scripts/dev_db.py init --pg-bin $bin
```

初始化程序执行：`initdb` 新建持久集群 → 创建配置中的角色 → 从 `template0` 建空库 → 收回 `public` 模式的 PUBLIC 权限 → 以模式所有者身份执行 [schema.sql](schema.sql) → 以初始化超级用户身份执行 [sql/roles.sql](sql/roles.sql)。实测两次 psql 均退出码 0、无 WARNING，数据库初始为空。

### 3.2 启动、状态与停止

```powershell
python -B -X utf8 scripts/dev_db.py start
python -B -X utf8 scripts/dev_db.py status
python -B -X utf8 scripts/dev_db.py stop
```

`status` 只读查询版本、库名、端口、表数和受限角色的模式 USAGE/CREATE。`init` 若因故失败并留下不完整目录，不要直接删除；先保留日志和目录，查明原因，避免误操作已有数据库。

### 3.3 模式权限与授权警告

第 07 轮初始化时收回 PUBLIC 的 `USAGE, CREATE` 后，以初始化超级用户执行授权脚本。两个受限角色均具有模式 `USAGE`、不具有 `CREATE`，PUBLIC 不再有该模式权限。第 08 轮更新了 [sql/roles.sql](sql/roles.sql) 的用户表权限，[schema.sql](schema.sql) 保持不变。

第 08.1 轮起，凭据子进程单独使用系统 Windows PowerShell 5.1 的模块目录。PowerShell 7 下无需修改全局 `PSModulePath` 或重设密码。`dev_db.py start` 仅在 `pg_ctl status` 返回 3 时调用启动，返回 0 表示运行中，其他退出码中止。锁文件由 PostgreSQL 管理，不要手动删除。

角色职责（详见 [数据库设计](docs/数据库设计.pdf)第 13 页）：

- `new_douban_import`：可查询并追加电影、来源、导演、类型、两张目录关联表和 `reviews`；不能修改或删除来源，不能改变外评身份，不能管理用户和站内互动。
- `new_douban_app`：第 08 轮起，`users` 只能 SELECT/INSERT，更新只限 `session_version`，不能 UPDATE 其他字段或 DELETE 用户；`movie_statuses`、`ratings`、`movie_lists`、`movie_list_items` 按其业务权限读写。可读取两类短评，但只能新增/改删本地短评，不能修改电影来源，也不能写入或改动豆瓣外部短评。RLS 策略 `import_external` 只允许导入角色追加外评。
- 上述 users 权限由本人批准的最小权限调整实施。新库直接使用更新后的 `sql/roles.sql`；旧库用 `sql/round08_users_permissions.sql` 执行一次。变更前后的实际 ACL 及回归结果见第 08 轮验收文件和 JSON。
- `new_douban_owner`：业务对象所有者，可维护结构；应用运行不使用它。

## 4. 初始化正式结构

正式开发库已在本轮按以下已验收基线部署（下表是结构基线，**不是当前行数**）：

| 项目 | 数量 |
| --- | ---: |
| 业务表 | 14 |
| 物理字段 | 63 |
| 可空列 | 7 |
| 主键 | 14 |
| 外键 | 19（12 CASCADE、7 RESTRICT） |
| CHECK 约束 | 27 |
| 索引 | 26 |
| 普通视图 | 2（`movie_rating_stats`、`review_like_stats`） |
| 业务触发器 | 2 |
| 行级安全策略 | 5 |

[第 05 轮数据库检查](docs/第05轮验收.json)和[第 06 轮实库核对](docs/第06轮实测.json)保留原始结果。AI 在修复[特殊数值测试](scripts/db_cases.py)时改用文本传参并在 PostgreSQL 中显式转换，分别验证 `NaN`、`Infinity` 和 `-Infinity`。第 07 轮通过重复导入验证幂等性，未清空数据。

## 5. 正式导入程序

入口：[scripts/import_data.py](scripts/import_data.py)。

```powershell
python -B -X utf8 scripts/import_data.py
python -B -X utf8 scripts/import_data.py --json
```

程序只读取 `data/clean/`，固定核对 `movies.json` 的 SHA-256 和质量报告的 `after` 统计。它使用 psycopg2 参数化 SQL，不拼接不可信数据；按 `movies` → `movie_sources` → `directors` → `movie_directors` → `genres` → `movie_genres` → `reviews` 的依赖顺序写入。共用一个事务和事务级 PostgreSQL advisory lock，任何一条失败则全批回滚。

幂等和冲突策略：

- `movie_sources.douban_id` 是来源唯一键；已有来源时复用其 `movie_id`，逐字段核对片名、原始标题、年份、简介、来源 URL、来源方式、采集时间、时间依据、原始 HTML SHA-256、豆瓣十分制评分及评分量表。
- 导演按已有电影的 `(movie_id, billing_order)` 核对完整署名顺序；新电影出现导演时建立独立导演行，**不按姓名跨片合并**。同名导演可以在不同电影中对应不同的 `directors` 行。
- 类型按唯一规范名称复用，按电影比较完整集合；不会用字符串拼接代替多对多关联。
- 外部短评先按 `origin='douban'` 的 `source_id` 查重，必须同片同正文；同号异片或异文报告冲突并回滚。已有站内本地短评、用户、评分、状态、点赞、片单、关注均不读取为可覆盖来源，也不删除或修改。
- 不向存储生成列 `reviews.source_movie_id` 手工写值；豆瓣十分制评分与站内五星评分、票数、平均分、星级分布、高分榜彻底分离；外部短评不虚构作者、发表时间或编辑时间。
- `title_status` 没有实体列，导入前按 `CASE WHEN original_title IS NULL THEN 'unsplit' ELSE 'explicit' END` 与输入核对。原简介、标题与短评正文原样保存，不截断。

首次空库导入的实际结果：

| 表 | 插入 | 预期/实际行数 |
| --- | ---: | ---: |
| movies | 10 | 10 |
| movie_sources | 10 | 10 |
| directors | 10 | 10 |
| movie_directors | 10 | 10 |
| genres | 15 | 15 |
| movie_genres | 29 | 29 |
| reviews | 30 | 30 |
| users | 0 | 0 |
| movie_statuses | 0 | 0 |
| ratings | 0 | 0 |
| review_likes | 0 | 0 |
| movie_lists | 0 | 0 |
| movie_list_items | 0 | 0 |
| follows | 0 | 0 |

> 豆瓣 30 条短评全部在 `reviews`，不是站内评分；`ratings` 不建立任何行。首次导入实际插入数分别为 movies 10、movie_sources 10、directors 10、movie_directors 10、genres 15、movie_genres 29、reviews 30。

### 5.1 重复导入

再次运行同一条导入命令即可，不需要清库、删除或预生成 SQL：

```powershell
python -B -X utf8 scripts/import_data.py
```

第二次及以后预期：七张导入表的 `inserted` 全部为 0，`reused` 为 10、10、10、10、15、29、30，行数不变，已存在主键、关联和业务内容不变。正式库首次导入后已经实际重复执行并验证。

### 5.2 只读核对

```powershell
python -B -X utf8 scripts/import_data.py --verify-only
python -B -X utf8 scripts/import_data.py --verify-only --json
```

`--verify-only` 使用业务角色只读连接，逐片核对影片、来源、导演顺序、类型集合和 30 条外评，并返回全部 14 张表的实际行数；不写入、不获取写权限。

退出码约定：

| 退出码 | 含义 |
| ---: | --- |
| 0 | 成功 |
| 2 | 清洗文件、质量报告或 SHA-256 不符合导入契约 |
| 3 | 已有来源/短评与输入冲突，事务已回滚 |
| 4 | 连接、权限、数据库约束或核验失败，事务已回滚 |

## 6. 数据验证与自动化测试

### 6.1 数据库连接配置（供后续后端使用）

统一配置入口是 [scripts/db_config.py](scripts/db_config.py)，第 08 轮 FastAPI 应用通过它调用 `connect("app")`。在项目根目录下可使用：

```python
from scripts.db_config import connect

with connect("app") as conn:
    with conn.cursor() as cur:
        cur.execute("SELECT current_database(), current_user")
        print(cur.fetchone())
```

- `connect("app")` 使用业务角色，供第 08 轮及后续登录用户交互使用；`connect("import")` 只供正式导入脚本使用。
- 在当前 Windows 账户、默认项目实例和默认端口/库名下，凭据从 DPAPI 解密，项目文件和命令行中不保存真实密码。
- 若改用自定义主机、端口、数据库或账号，必须同时设置对应环境变量，不能用默认实例的密码去连别处。
- 变量名见 [.env.example](.env.example)：数据库项为 `DOUBAN_DB_HOST`、`DOUBAN_DB_PORT`、`DOUBAN_DB_NAME`、`DOUBAN_DB_USER`/`DOUBAN_DB_PASSWORD`、`DOUBAN_DB_IMPORT_USER`/`DOUBAN_DB_IMPORT_PASSWORD`；第 08 轮会话项为 `DOUBAN_SESSION_SECRET`、`DOUBAN_SESSION_SECURE`、`DOUBAN_ENV`。
- `.env.example` 只是模板，当前程序**不会自动读取 `.env` 文件**；请由进程环境或 Windows 凭据方式提供。`.env` 已在 `.gitignore` 中忽略，不得提交真实密码或签名密钥。
- 更换 Windows 账户或迁移机器后，DPAPI 文件不能跨账户解密；需要由新的账户重新初始化/配置实例凭据。
- 第 08 轮后端启动前必须设置 `DOUBAN_SESSION_SECRET`（至少 32 字符）；缺失时应用拒绝启动。生产/HTTPS 环境必须设置 `DOUBAN_ENV=production` 和 `DOUBAN_SESSION_SECURE=true`。

不要在网页、日志、README、验收报告或 Git 中写入真实密码。

### 6.2 本轮自动化验收（T01–T12）

```powershell
$bin = 'D:\PostgreSQL\14\bin'
python -B -X utf8 scripts/verify_import.py --pg-bin $bin --regression
```

若正式实例未启动，先运行 `python -B -X utf8 scripts/dev_db.py start`。T08 仅在临时集群进行越权写入，正式库只读核对权限与 RLS 策略。T09 重连两次，T11 用同一只读快照独立复算评分、点赞和榜单。

`--regression` 执行 T12。两种环境都必须通过 217 项 PostgreSQL 检查和数据库设计文档核对。采集清洗测试的数量取决于本地是否有原件。

| 复验环境 | 采集清洗预期结果 | 统计依据 |
| --- | --- | --- |
| 直接下载仓库 | 114 通过，4 跳过 | 仓库提供清洗后的示例数据，未附原始批次和网页。1 项批次比对和 3 组实页检查缺少输入。 |
| 具备原始批次及全部 10 份网页与来源记录 | 145 通过，0 跳过 | 114 项通用测试、1 项批次比对、每部电影 3 项实页检查。 |

T12 在顶层只计一项。子测试的跳过不计入通过，详情见验收 JSON 中 T12 的 `actual.steps.collection_cleaning.skip_details`。非预期跳过、测试失败或放入网页后缺少对应电影的实页检查，都会导致验收失败。无需下载原始网页即可复验仓库版本。

`verify_import.py` 与 `verify_auth.py` 默认使用 `--mode daily`。当前仍严格核对固定电影目录、来源和 30 条外评，允许用户及站内互动增加。若要额外检查正式库首次导入时的零用户、零互动状态，传 `--mode initial`。已有用户时该模式会报错，不要为通过检查而清库。两种模式都会在一次性库检验首次导入的零票、空均分、零赞和空榜。

导入场景见[测试用例第 2 页](docs/测试用例.pdf)。T01–T12 的步骤、输入、预期及实际结果见[第 07 轮验收 JSON](docs/第07轮验收.json)。T09 的两次连接均读到 7 张有示例数据的表和 7 张空表。

### 6.3 旧功能回归

```powershell
python -B -X utf8 -m pytest -q -rs -p no:cacheprovider --tb=short tests/test_clean.py tests/test_collect.py tests/test_collection_021.py tests/test_offline_audit.py tests/test_real_snapshot.py
python -B -X utf8 scripts/verify_db.py --pg-bin $bin
python -B -X utf8 scripts/check_design.py
```

这三组分别对应原有采集清洗测试、第 05/06 轮 PostgreSQL 数据库检查和设计文档检查。仓库版校验已核对的 PDF、ER 源码和实测记录的 SHA-256，并检查建表脚本、权限、样例数据和图表。若本机另有设计 Markdown 原稿，还会逐项核对字段字典、约束与查询。第 07、08 轮结果分别见各自历史验收文件。

### 6.4 第 08 轮后端服务、API 与认证

**启动（本地 HTTP 开发）：**

```powershell
$env:DOUBAN_ENV = 'development'
$env:DOUBAN_SESSION_SECURE = 'false'
$env:DOUBAN_SESSION_SECRET = python -B -X utf8 -c "import secrets; print(secrets.token_urlsafe(48))"
python -B -X utf8 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

没有 `DOUBAN_SESSION_SECRET` 时应用拒绝启动，不存在内置默认密钥。HTTPS/生产环境设置 `DOUBAN_ENV=production` 和 `DOUBAN_SESSION_SECURE=true`。`.env.example` 只是变量名模板，不会自动加载。

**实际路由：**

| 方法 | 路由 | 认证 | 功能 |
| --- | --- | --- | --- |
| GET | `/health` | 公开 | 只读数据库健康检查 |
| POST | `/api/auth/register` | 公开 | 创建用户，返回 201，不自动登录 |
| POST | `/api/auth/login` | 公开 | 验证密码，设置签名 Session Cookie；返回公共用户信息与 CSRF Token |
| POST | `/api/auth/logout` | Cookie + CSRF | `session_version+1`，清 Cookie，使同一用户全部旧会话失效 |
| GET | `/api/auth/csrf` | Cookie | 获取与当前会话绑定的 CSRF Token |
| GET | `/api/me` | Cookie | 返回当前用户公共字段 |
| GET | `/api/me/records` | Cookie | 四组数组：`statuses`、`ratings`、`reviews`、`lists`；无数据返回空数组 |

- 密码使用 Argon2id（现有 `argon2-cffi`）哈希后才写库；密码明文、密码哈希和 `session_version` 不出现在响应中。
- 认证使用 Starlette `SessionMiddleware` 签名 Cookie，身份字段为 `user_id` 和 `session_version`。网页重定向时临时携带一次提示，读取后清除。默认 `HttpOnly`、`SameSite=Lax`、`Max-Age=28800`（8 小时）。本地 HTTP 不启用 Secure，HTTPS 环境必须启用。
- 每个受保护请求都从签名 Cookie 取身份，再查数据库并比较 `session_version`；客户端传入 `user_id` 不会成为身份来源。
- 退出及所有 Cookie 认证写操作都必须校验 CSRF。JSON API 使用 `X-CSRF-Token`，网页通过隐藏表单字段传递同一令牌。服务端用会话签名密钥、`user_id`、`session_version` 推导令牌，不写入 Cookie。
- 个人记录只读，短评查询显式包含 `origin='local'` 和当前用户条件；豆瓣外部短评不会进入个人记录。
- 本轮没有 HTML 页面、注册页面、个人页或电影/评分/片单写入 API。服务层已放在 `app/services/`，供后续页面复用。
- `users` 最小权限已收紧：业务角色可 SELECT/INSERT、仅可 UPDATE `session_version`，不能整表 UPDATE、不能 DELETE；导入角色和 reviews 的 RLS 未改变。已有库的迁移脚本是 `sql/round08_users_permissions.sql`，新库直接由 `sql/roles.sql` 建立新基线。

**测试命令：**

```powershell
$bin = 'D:\PostgreSQL\14\bin'
$env:DOUBAN_TEST_PG_BIN = $bin
python -B -X utf8 -m pytest -q -rs -p no:cacheprovider --tb=short tests/auth

# 汇总真实执行结果；输出路径必须是不存在的新文件
python -B -X utf8 scripts/verify_auth.py --pg-bin $bin --output data\interim\db08\auth-new.json
```

`tests/auth` 每次新建一次性 PostgreSQL 集群，不使用 `new_douban_dev` 写入测试用户；`scripts/verify_auth.py` 运行认证套件并重新运行第 07 轮 T01–T12 回归。第 08 轮最终实际结果见 [第 08 轮验收 JSON](docs/第08轮验收.json)。

## 7. 目录与职责

| 路径 | 用途 |
| --- | --- |
| [schema.sql](schema.sql) | 已验收的 14 表、视图、索引、触发器、RLS 和约束 |
| [sql/roles.sql](sql/roles.sql) | 业务/导入角色的权限与 RLS 策略 |
| [sql/ranking.sql](sql/ranking.sql) | 站内高分榜查询，仅使用站内评分视图 |
| [scripts/dev_db.py](scripts/dev_db.py) | 本机项目专用持久 PostgreSQL 实例的初始化、启动、状态和停止 |
| [scripts/db_config.py](scripts/db_config.py) | 数据库统一连接配置，支持环境变量和当前用户 DPAPI |
| [scripts/import_data.py](scripts/import_data.py) | 正式导入、幂等、冲突处理、逐字段核验入口 |
| [scripts/verify_import.py](scripts/verify_import.py) | T01–T12 真实 PostgreSQL 验收 |
| [scripts/verify_db.py](scripts/verify_db.py) | 第 05/06 轮 217 项数据库基线回归 |
| [scripts/check_design.py](scripts/check_design.py) | 设计 PDF、ER 图与验收记录核对（本地有原稿时另核对字段字典） |
| [scripts/verify_auth.py](scripts/verify_auth.py) | 第 08 轮验收：认证套件 + 第 07 轮回归，输出 JSON |
| [sql/round08_users_permissions.sql](sql/round08_users_permissions.sql) | 对第 08 轮之前已建库执行一次的用户权限收紧 |
| [app/](app/) | 第 08 轮 FastAPI 后端：认证、个人记录、服务层 |
| [tests/auth/](tests/auth/) | 第 08 轮真实 PostgreSQL 认证、CSRF、记录和权限测试 |
| [tests/](tests/) | 原有采集、清洗测试与数据库 smoke/catalog 夹具 |
| [docs/第07轮验收.json](docs/第07轮验收.json) | 第 07 轮机器可读测试证据 |
| [docs/第08轮验收.json](docs/第08轮验收.json) | 第 08 轮机器可读测试证据 |

## 8. 第 09 轮电影浏览与检索

按 §6.4 启动后访问 [Swagger](http://127.0.0.1:8000/docs)，展开“电影浏览与检索”，点击接口、Try it out，填写参数后点击 Execute。五个 GET 接口都允许游客与登录用户访问。按列表的本地 movie_id 查询，示例 10 对应本次开发库的《星际穿越》。在其他库先查列表确认编号。

| 接口 | 参数及示例 |
| --- | --- |
| GET /api/movies | q 为中文或英文片段，genre 精确匹配一个类型。可组合或省略，[星际和科幻](http://127.0.0.1:8000/api/movies?q=星际&genre=科幻) |
| GET /api/genres | [全部类型与数量](http://127.0.0.1:8000/api/genres) |
| GET /api/movies/{movie_id} | [详情](http://127.0.0.1:8000/api/movies/10)，reviews_url 指向全部短评 |
| GET /api/movies/{movie_id}/reviews | [短评第二页](http://127.0.0.1:8000/api/movies/10/reviews?page=2&page_size=2)，无发表时间的外评按编号倒序排在后面 |
| GET /api/movies/{movie_id}/rating-stats | [站内评分统计](http://127.0.0.1:8000/api/movies/10/rating-stats)，均分 null 表示暂无评分 |

两个分页接口均接受 page（默认 1）和 page_size（默认 10，范围 1–100），返回 items、total、page、page_size、total_pages。无匹配或翻过末页返回空列表，保留真实总数。空白筛选视作省略。q 最多 200 字符，genre 最多 100 字符。非法参数返回 422，合法但不存在的编号返回 404。

电影接口见 [routes](app/routes/movies.py) 和 [services](app/services/movies.py)。以下复核命令在另一个 PowerShell 窗口的项目根目录执行，测试写入限临时库。HTTP 核对使用正在运行的本地服务和正式库只读事务。证据文件拒绝覆盖。

```powershell
$env:DOUBAN_TEST_PG_BIN = 'D:\PostgreSQL\14\bin'
$run = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
New-Item -ItemType Directory -Force -Path data/interim/db09 | Out-Null
python -B -X utf8 -m pytest -q -rs -p no:cacheprovider --tb=short --junitxml "data/interim/db09/movies-$run.xml" tests/movies
python -B -X utf8 scripts/verify_movies.py --output "data/interim/db09/http-$run.json"
python -B -X utf8 scripts/verify_auth.py --pg-bin $env:DOUBAN_TEST_PG_BIN --mode daily --output "data/interim/db09/regression-$run.json"
```

## 9. 第 10 轮观看状态、评分与短评

**做写入练习时使用临时演示库。** 在项目目录打开独立 PowerShell，运行以下命令。它创建一次性 PostgreSQL 14 集群，导入同一批 10 部电影与 30 条外评。浏览器访问 [临时 Swagger](http://127.0.0.1:8010/docs)，确认标题含“临时演示库”。使用独立 Cookie 名，不会覆盖同一主机上 8000 端口的开发会话。练习结束按 Ctrl+C 正常退出，临时数据随集群清理。

```powershell
Set-Location -LiteralPath 'D:\豆瓣'
python -B -X utf8 scripts/demo_interactions.py --pg-bin 'D:\PostgreSQL\14\bin'
```

1. 在临时 Swagger 中通过 POST /api/auth/register 注册临时用户，再用 POST /api/auth/login 登录。使用一次性密码。浏览器保留登录 Cookie，复制登录响应的 csrf_token 值。也可以从 GET /api/auth/csrf 重新取得。
2. 在 GET /api/movies 中搜索电影，使用本地 movie_id。展开“我的观看状态、评分与短评”，点击 Try it out。每个写请求都在 X-CSRF-Token 框填写当前会话的值，不带引号。不要把令牌或 Cookie 保存到项目中。
3. 按下表操作，依次查看 GET /api/me/records、GET /api/me/movies/{movie_id} 和 GET /api/movies/{movie_id}。最后一个公开接口保留统一输出，个人状态、个人星数和自己发表的短评编号由第二个接口返回。

| 请求 | JSON 或操作 | 成功 |
| --- | --- | --- |
| PUT /api/movies/{movie_id}/status | `{"status":"want"}`，可换成 watching、watched | 200 |
| DELETE /api/movies/{movie_id}/status | 清除自己的状态 | 204 |
| POST /api/movies/{movie_id}/rating | `{"stars":3}`，只新增，已存在返回 409 | 201 |
| PATCH /api/movies/{movie_id}/rating | `{"stars":5}`，仅修改已有评分 | 200 |
| DELETE /api/movies/{movie_id}/rating | 仅撤回自己的投票 | 204 |
| POST /api/movies/{movie_id}/reviews | `{"body":"这里填写自己的短评"}`，可多次发表 | 201 |
| PATCH /api/reviews/{review_id} | `{"body":"修改后的正文"}`，使用本地短评编号 | 200 |
| DELETE /api/reviews/{review_id} | 只删除本人指定的本地短评 | 204 |

三类资源分别提交，不提供同时打分和发评的组合写入。评分只允许 1–5 的 JSON 整数，字符串、布尔值、浮点数及越界输入均返回 422。未登录或会话失效返回 401，CSRF 校验失败、操作他人或外部短评返回 403。作品或自己的目标记录不存在返回 404。详情从原有普通视图实时读取评分，用户只能操作会话本人名下记录。

自动化测试会自行启动独立服务和一次性集群，无需先运行演示命令。测试结束校验临时集群清理结果。详见 [HTTP 测试](tests/interactions/test_interactions.py)、[路由](app/routes/interactions.py)和[参数化 SQL](app/services/interactions.py)。

```powershell
$env:DOUBAN_TEST_PG_BIN = 'D:\PostgreSQL\14\bin'
$run = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
New-Item -ItemType Directory -Force -Path data/interim/db10 | Out-Null
python -B -X utf8 -m pytest -q -rs -p no:cacheprovider --tb=short --junitxml "data/interim/db10/cases-$run.xml" --interaction-report "data/interim/db10/flow-$run.json" tests/interactions
```

## 10. 第 11 轮统计与高分榜

- [站内高分榜](http://127.0.0.1:8000/api/movies/top-rated?page=1&page_size=10) 使用 GET /api/movies/top-rated。游客和登录用户都可查看，分页沿用电影列表参数。rank 从 1 开始，按未舍入站内均分降序、人数降序、电影 ID 升序排列。零票电影不参榜，所有电影都没有投票时返回空列表。
- [电影列表](http://127.0.0.1:8000/api/movies)、[详情](http://127.0.0.1:8000/api/movies/10)、[评分统计](http://127.0.0.1:8000/api/movies/10/rating-stats)、榜单和 GET /api/me/records 的相关电影条目都读取 movie_rating_stats。average_rating 为 null 表示暂无评分，rating_count 和 star_1 至 star_5 为整数人数。个人记录中 stars 仍是自己的投票。电影的 douban_rating 和 rating_scale 独立显示，不进入全站均分。
- 查看有票榜单请按 §9 启动临时演示库，在普通、隐私窗口分别注册并登录 A、B。两人给同一影片打 5 星和 3 星，检查 [临时榜单](http://127.0.0.1:8010/api/movies/top-rated)。A 改为 3 星后，三星人数应为 2。先后撤回两票，该片应从榜单消失。开发库不需要创建测试账号。

用以下命令自动执行五步评分、类型与短评干扰、同分与分页测试。测试会自己启动并清理临时集群和 HTTP 服务。

```powershell
$env:DOUBAN_TEST_PG_BIN = 'D:\PostgreSQL\14\bin'
$run = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
New-Item -ItemType Directory -Force -Path data/interim/db11 | Out-Null
python -B -X utf8 -m pytest -q -rs -s -p no:cacheprovider --tb=short --junitxml "data/interim/db11/stats-$run.xml" --interaction-report "data/interim/db11/stats-$run.json" tests/interactions/test_ranking.py
```

## 11. 第 12 轮片单、推荐语与所有权

游客可查看[公开片单](http://127.0.0.1:8000/api/lists)。按创建者筛选使用 GET /api/lists?owner_id=1。登录后 GET /api/me/lists 分页列出自己的片单，GET /api/me/records 中 lists 每项的 detail_url 可直接进入详情。开发库不会预置演示片单。

用 PowerShell 在项目根目录运行以下命令，另开普通和隐私窗口访问[临时 Swagger](http://127.0.0.1:8010/docs)。按 §9 注册并登录两个不同账号。每次写入都在 X-CSRF-Token 填入当前窗口登录返回的 csrf_token。退出演示请按 Ctrl+C。

```powershell
python -B -X utf8 scripts/demo_interactions.py --pg-bin 'D:\PostgreSQL\14\bin'
```

1. POST /api/lists 提交 `{"name":"太空与希望","description":"周末重看"}`。记下返回的 list_id，下文用 L 代表。每人都能创建同名片单。
2. 从 GET /api/movies 获取本地电影编号 M。POST /api/lists/L/items 提交 `{"movie_id":10,"recommendation":"留意父女间的时间差。"}`，将 10 换成 M。换另一部电影再调用一次。同单同片再次加入返回 409，保留第一次的推荐语。
3. GET /api/lists/L 查看详情。PATCH /api/lists/L/items/M 提交 `{"recommendation":"推荐重看"}` 或 `{"recommendation":null}`。DELETE /api/lists/L/items/M 移除该片，DELETE /api/lists/L 删除整单。对方登录后可读取，不能代为增删改。

自动核验使用 `$env:DOUBAN_TEST_PG_BIN = 'D:\PostgreSQL\14\bin'` 后运行 `python -B -X utf8 -m pytest -q -rs -p no:cacheprovider tests/interactions/test_lists.py`。

## 12. 第 13 轮短评有用、关注、粉丝与动态

按 §11 启动临时演示库，用三个独立浏览器会话登录 A、B、C。只在 [8010 临时 Swagger](http://127.0.0.1:8010/docs) 演示写入，每个写请求填各自的 X-CSRF-Token。下面的 B 和 R 分别替换为目标用户编号与本地短评编号。

1. 在 B 的 GET /api/me 查看 user_id。也可从电影短评列表的 author_id 获取本地作者编号。A 用 POST /api/me/following/B 关注 B。A 查 GET /api/me/following，B 查 GET /api/me/followers，方向应相反。重复关注 409，自关注 422。
2. B 和 C 按 §9 发表评分及短评。A 查 GET /api/me/feed，只应出现 B 的两类动态。三个列表均可传 page 和 page_size，默认每页 20 条。
3. 从 B 发表短评的响应取 review_id。A 先 GET /api/me/likes/R，再两次 PUT 同路径，最后 DELETE。检查 like_count 为 0、1、1、0。外部示例短评和自己的短评不能点赞。
4. A 用 DELETE /api/me/following/B 取关。刷新动态，两类内容均退出。重新关注后可看到对方仍保留的内容。

复跑专项测试使用以下 PowerShell 命令。测试自动启动并清理独立的 PostgreSQL 和 HTTP 服务。

```powershell
$env:DOUBAN_TEST_PG_BIN = 'D:\PostgreSQL\14\bin'
python -B -X utf8 -m pytest -q -rs -p no:cacheprovider tests/interactions/test_social.py
```

## 13. 第 14 轮中文网页

安装 requirements-web.txt 中的 Jinja2 等依赖后，按 §6.4 启动已有开发库对应的服务。普通注册和操作会持久保存到该实例。课程演示建议在 PowerShell 项目目录单独运行以下命令。

```powershell
python -B -X utf8 scripts/demo_interactions.py --pg-bin 'D:\PostgreSQL\14\bin'
```

1. 普通窗口、隐私窗口分别打开[临时首页](http://127.0.0.1:8010/)，确认顶部有“临时演示”。临时实例退出时会清理，按 Ctrl+C 正常关闭。
2. 游客从“电影”搜索片名并点击类型筛选，点海报看完整详情、短评、两套分数和五档分布。注册后用同一账号登录。
3. 乙在电影详情标记、打分、改分和发评。点“片单”创建片单，用下拉框添加电影，展开“管理条目”维护推荐语。点“我的记录”回看四类数据。
4. 甲在乙的短评下点“有用”，点昵称进入公开主页，查看片单并关注。也可用“影友”发现其他用户。在“动态”查评分与短评，在“我的关注”和“我的粉丝”核对双方。取关后刷新查看变化。

模板和样式位于 app/templates、app/static。浏览器只用普通 HTML/CSS 和表单，不依赖 Node、外部脚本或本地存储。业务记录由 PostgreSQL 提供。[海报目录](app/static/posters/)按豆瓣电影 ID 保存对应详情页的 WebP 主图，例如 `1292052.webp`。首页、榜单与详情页直接读取本地静态文件，缺图时显示片名。原始 HTML 和浏览器附属资源目录不随仓库发布。

[浏览器与表单测试](tests/interactions/test_web.py)使用一次性 PostgreSQL 集群。浏览器用例需要本机 Chrome 和 Playwright，缺少 Playwright 时单独跳过。普通网页服务无需此依赖。在已安装项目依赖的虚拟环境中运行以下命令，按实际安装位置调整 PostgreSQL 路径。

```powershell
python -m pip install "playwright==1.55.0"
$env:DOUBAN_TEST_PG_BIN = 'D:\PostgreSQL\14\bin'
python -B -X utf8 -m pytest -q -rs -p no:cacheprovider tests/interactions/test_web.py
```

## 14. 当前边界与已知限制

- **已完成（第 07 轮）**：正式开发库及持久实例、真实 10 部电影/30 条短评入库、全量字段一致性、幂等重导、事务回滚、角色权限、并发重导、已有站内数据保护、初始统计零票/零赞、持久化重连、145+217+文档回归。
- **认证与个人记录**　FastAPI 提供注册、登录、退出、当前用户和个人记录接口。密码采用 Argon2id 哈希，签名会话默认 8 小时有效，退出后旧凭证失效。业务角色只能更新 users 表的 session_version 列。互动写入接口及网页见 §9–13。
- 第 14 轮已提供网页和双账号操作流程。汇总测试结果见本页顶部的测试用例。
- 豆瓣短评全部为外部只读内容，不虚构站内作者；豆瓣 9.x/10 分不能替代站内五星平均分。当前站内没有用户评分时，平均分为 NULL、评分人数和五档星数均为 0，高分榜为空。
- 本机 PostgreSQL 14 的 bin 路径未加入 PATH 时，命令必须使用完整路径；项目实例端口固定为 54320，且不是 Windows 服务，需要时用 `scripts/dev_db.py start` 启动。
- 现有系统 PostgreSQL 服务未被修改；本轮没有登录其未知账号，也没有列举其业务数据。项目使用独立的持久实例避免破坏既有库。
- 离线采集方式是否符合教师对“爬取”的要求，仍需本人在提交前如实说明并确认；本项目不隐瞒在线请求被 302 中断的事实。
- T2、T3、T4、T6、T7 已覆盖相关 API 及网页主流程，T5 的数据库断言已实测。
