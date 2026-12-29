# 新豆瓣电影系统

[数据采集与处理](#数据采集与处理) · [配置与本地运行](#配置与本地运行) · [双账号演示](#双账号演示) · [采集与清洗复验](#采集与清洗复验) · [开发过程与验收](docs/开发与验收.md) · [PostgreSQL 数据库设计](#postgresql-数据库设计)

本项目用 FastAPI 和 PostgreSQL 实现电影检索、评论、评分和片单。网页由 Jinja2 渲染。**演示时无需访问豆瓣**，完成环境配置后，可直接执行第 6 步，从 10 份 HTML 片段现场解析电影和 30 条短评，清洗、建表、导入并启动网站。

| 内容 | 入口 |
| --- | --- |
| 后端与前端 | [FastAPI](app/main.py) · [路由](app/routes/) · [网页模板](app/templates/) · [样式与海报](app/static/) |
| 爬虫及解析 | [详情页清单](scripts/urls.txt) · [HTTP 获取与缓存](scripts/douban_source.py) · [字段提取](scripts/collect.py) · [离线解析](scripts/offline.py) |
| 清洗与导入 | [清洗](scripts/clean.py) · [事务导入及校验](scripts/import_data.py) · [离线复验](scripts/replay_sample.py) |
| 数据库与样例 | [schema.sql](schema.sql) · [授权](sql/roles.sql) · [清洗后 JSON](data/clean/movies.json) · [质量报告](data/clean/quality_report.json) |
| 项目完成报告对应材料 | [需求对照](docs/需求对照.md) · [分轮任务与代码](docs/开发与验收.md) · [数据库设计](docs/数据库设计.pdf) · [40 个业务场景](docs/测试用例.pdf) · [五组复测结果](docs/复测汇总.json) |

**版本 0.14.0** 提供 37 个业务 API 操作，另有 `GET /health`。报告第五章的 144 项是五组复测结果的合计。采集清洗、数据库检查和设计文档核对已计入 T12，新增的 4 项离线复验测试单独统计。各轮原始验收记录保留当时的测试数量。

## 数据采集与处理

项目提供在线试采和离线快照解析两种入口。在线试采遇到 HTTP 302 安全验证跳转后停止。**本批 10 部电影和 30 条短评全部来自浏览器保存的豆瓣公开详情页**，来源标记为 `offline`，采集时间取自经确认的原件保存时间。

脚本使用 Python 和 BeautifulSoup 批量提取电影信息，每部电影按页面顺序保留前三条有效短评。数据经过去重、格式规范化和完整性校验后导入 PostgreSQL。豆瓣评分取自保存时的页面，站内评分由用户另行投票计算。

## 配置与本地运行

以下命令在 Windows PowerShell 中执行。首次使用按第 1–4 步操作，已有项目数据库时直接看第 5 步。只想临时体验网页，可以在安装依赖后跳到第 6 步。

### 1. 配置环境

安装 **Python 3.12** 和 **PostgreSQL 14**，在包含 `schema.sql` 的仓库根目录打开 PowerShell。将 `$pgBin` 改为本机 PostgreSQL 14 的 `bin` 目录，确认两条版本命令分别显示 Python 3.12 和 PostgreSQL 14。

```powershell
$pgBin = 'D:\PostgreSQL\14\bin'
python --version
& "$pgBin\initdb.exe" --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-db.txt -r requirements-web.txt -r requirements-collect.txt
```

网页和接口由同一进程提供，无需安装 Node.js。仓库已包含[清洗后的电影数据](data/clean/movies.json)和[海报](app/static/posters/)，无需重新采集。

### 2. 首次建库并创建表

确认本机端口 `54320` 空闲，在同一窗口执行以下命令。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts/dev_db.py init --pg-bin $pgBin
.\.venv\Scripts\python.exe -B -X utf8 scripts/dev_db.py status
```

[初始化脚本](scripts/dev_db.py)启动独立 PostgreSQL 实例，创建角色和空库，依次执行 [schema.sql](schema.sql) 建表、[sql/roles.sql](sql/roles.sql) 授权。两份脚本应显示 `exit=0 warnings=0`，实例状态应显示 14 张表。无需另行在 pgAdmin 中执行 SQL。

| 配置项 | 默认值 |
| --- | --- |
| 数据库 | `new_douban_dev`，监听 `127.0.0.1:54320` |
| 数据目录 | `%LOCALAPPDATA%\NewDouban\pg14\data` |
| 导入与应用账号 | `new_douban_import` 负责导入，`new_douban_app` 供网页与接口使用 |
| 数据库密码 | 初始化时自动生成，由 Windows DPAPI 加密保存在项目目录外。后续用同一 Windows 账户启动 |

默认配置无需填写密码。若已设置 `DOUBAN_DB_*` 环境变量，请先确认它们指向预期的数据库。可用变量见 [.env.example](.env.example)，程序不会自动读取 `.env`。

### 3. 导入示例数据并核对

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts/import_data.py
.\.venv\Scripts\python.exe -B -X utf8 scripts/import_data.py --verify-only
```

第一条命令在同一事务中导入数据。第二条以只读方式逐片核对，成功时显示“批次逐字段核验通过”。首次导入应有 **10 部电影、10 位导演、15 种类型、29 条电影与类型关联、30 条豆瓣短评**。站内评分初始为零条。重复执行时，已导入且内容一致的记录会被复用。

### 4. 启动网页和 API

在启动服务的 PowerShell 窗口中设置本地 HTTP 会话参数。随机密钥仅在当前窗口有效，更换密钥后需要重新登录。

```powershell
$env:DOUBAN_ENV = 'development'
$env:DOUBAN_SESSION_SECURE = 'false'
$env:DOUBAN_SESSION_SECRET = .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
.\.venv\Scripts\python.exe -B -X utf8 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

保持窗口运行，打开[电影首页](http://127.0.0.1:8000/)。[健康检查](http://127.0.0.1:8000/health)应返回 `{"status":"ok"}`，[电影列表](http://127.0.0.1:8000/api/movies)的 `total` 应为 10。可在 [Swagger](http://127.0.0.1:8000/docs) 调用接口。

### 5. 停止与再次启动

按 `Ctrl+C` 停止网页服务。若还要停止数据库，执行以下命令，数据会保留。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts/dev_db.py stop
```

再次使用时在仓库根目录运行以下命令，然后执行第 4 步。已有实例无需重复建库或导入。若初始化提示目录已存在，请先查看实例状态，保留原数据目录。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts/dev_db.py start
.\.venv\Scripts\python.exe -B -X utf8 scripts/dev_db.py status
```

### 6. 离线演示全流程

在完成第 1 步的窗口中执行以下命令。无需先建开发库。程序现场解析片段、清洗并比对结果，通过后建立临时 PostgreSQL 14 集群，执行建表和授权脚本，将**本次生成的 JSON** 导入临时库并启动网页。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts/demo_interactions.py --pg-bin $pgBin --replay
```

打开[演示首页](http://127.0.0.1:8010/)，搜索“星际”并选择“科幻”，应只看到《星际穿越》。点进详情可查看 3 条外部短评。[列表接口](http://127.0.0.1:8010/api/movies) 的 `total` 应为 10。按 `Ctrl+C` 正常退出后，临时库及互动记录会清理，复验文件保留在 `data/interim/replay/`。要保留账号和互动，请用第 2–4 步。

去掉 `--replay` 可以跳过解析和清洗，直接从 `data/clean/` 启动临时演示。两种方式都不会读写开发库。

### 双账号演示

要从报告图 6 的状态开始，先停止占用 8010 端口的演示，再运行下面的命令。它会执行第 6 步的离线解析与导入，然后通过业务 API 注册小林和阿青，写入观影记录、短评、片单、点赞和关注关系。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts/demo_interactions.py --pg-bin $pgBin --report-demo
```

打开[登录页](http://127.0.0.1:8010/login)，在普通窗口登录小林（`xiaolin`），在无痕窗口登录阿青（`aqing`）。两个随机密码由终端在启动时显示。按 `Ctrl+C` 正常退出会清理临时库和账号。

| 报告插图与本次实测截图 | 如何核对 |
| --- | --- |
| [图 1　电影首页](docs/screenshots/current/01-home.png) | 用 `--replay` 从初始状态开始，首页显示 10 部电影。 |
| [图 2　游客详情](docs/screenshots/current/02-guest.png) | 搜索“星际”并选择“科幻”，详情显示完整的剧情、冒险、科幻三个类型。豆瓣初始分为 9.4/10，站内 0 人评分。 |
| [图 3　改分后](docs/screenshots/current/03-detail.png) | 用 `--report-demo` 登录小林，打开《星际穿越》。3 星改为 5 星后仍只有一票，均分 5.00，豆瓣初始分不变。 |
| [图 4　我的记录](docs/screenshots/current/05-records.png) | 在小林的[个人记录](http://127.0.0.1:8010/me)中分别查看“看过”、评分、短评和片单。 |
| [图 5　周末重看](docs/screenshots/current/04-list.png) | 打开片单，核对《星际穿越》和《霸王别姬》各自的推荐语。阿青只能浏览这张片单。 |
| [图 6　关注动态](docs/screenshots/current/06-feed.png) | 在阿青的[动态页](http://127.0.0.1:8010/feed)查看小林的短评和五星评分。 |

截图按操作顺序采集，图 3–5 拍摄时阿青尚未点赞。双账号演示已完成点赞和关注，短评会显示 1 个“有用”。如需从注册开始重走全部操作，使用 `--replay`。具体测试命令和其余 4 张截图见[演示复验](docs/开发与验收.md#演示复验)。

## 采集与清洗复验

### 只演示数据处理

这一部分只需 Python 3.12 和 `requirements-collect.txt` 中的依赖，不依赖数据库。在项目根目录执行以下命令。

```powershell
python -m pip install -r requirements-collect.txt
python -B -X utf8 -m scripts.replay_sample
```

已完成第 1 步时，直接用 `.\.venv\Scripts\python.exe` 执行第二条命令即可。

1. [样例目录](data/sample/)只保留提取字段所需的 HTML 结构和文本，去掉了作者主页、头像、脚本及其他页面资源。[清单](data/sample/manifest.json)分别记录浏览器原件和片段的 SHA-256。复验校验片段，原件摘要沿用采集记录，完整网页仅在本机留存。
2. 复验调用爬虫共用的详情页解析函数，提取片名、年份、导演、类型、简介、评分和短评。输出目录由终端打印，每次新建一个批次。批次根目录的 `movies.json` 是清洗前结果。
3. 清洗脚本核对来源、评分和必填字段，按来源 ID 检查重复与冲突，并将年份转为整数。例如，`(1994)` 会转为 `1994`。本批转换 10 个年份，拒绝记录 0 条。
4. 程序核对清洗前的输入摘要，并将批次内 `clean/` 下的电影 JSON、质量报告和[拒绝清单](data/clean/rejected_records.json)与仓库文件逐字节比较。任一不符即停止，不覆盖已有样例。

### 如何复核采集清洗测试

完成第 1 步后，在项目根目录运行下列命令。第一条执行项目完成报告中 T12 的采集清洗部分，第二条单独检查新增的离线复验功能。两条命令均无需启动 PostgreSQL。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m pytest -q -rs tests/test_clean.py tests/test_collect.py tests/test_collection_021.py tests/test_offline_audit.py tests/test_real_snapshot.py
.\.venv\Scripts\python.exe -B -X utf8 -m pytest -q -rs tests/test_replay_sample.py
```

| 测试环境 | 原采集清洗测试 | 新增离线复验测试 |
| --- | --- | --- |
| 从仓库全新下载，仅有随附片段 | 114 项通过，4 项跳过 | 4 项通过 |
| 保有全部 10 份原始页面、来源记录及指定原始批次的开发环境 | 145 项通过 | 4 项通过 |

有完整原件时，3 组网页测试各对 10 部电影执行一次，另有 1 项核对指定原始批次，共计 `114 + 3 × 10 + 1 = 145` 项。全新下载时缺少这些原件，pytest 将每组网页测试各记为 1 项跳过，加上原始批次检查共跳过 4 项。随附片段用于离线复验，不能代替完整原件。新增的 4 项测试单独统计，未计入报告中的历史结果。

### 使用自备页面或试采

有权使用的浏览器保存页可放入 `data/raw/offline/`，按条目 ID 命名为 UTF-8 HTML。已有同名来源 JSON 时直接运行第一条命令。首次处理且确认修改时间就是保存时间时，才加 `--confirm-mtime`。下列命令中将 `<批次目录>` 替换为终端打印的 `report.json` 所在目录，确认无失败且有完整记录后再清洗。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m scripts.offline
.\.venv\Scripts\python.exe -B -X utf8 -m scripts.clean --input "<批次目录>\movies.json" --output-dir "<批次目录>\clean"
```

如需测试在线入口，在允许采集的前提下，可单独运行以下命令。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m scripts.collect --mode online --limit 1 --retries 0
```

在线模式优先读已有缓存。首次请求先检查 robots.txt，遇到验证页、拒绝访问或限流会停止。查看 `data/interim/online/` 对应批次的 `report.json` 和 `failures.json`，仅在产生完整 `movies.json` 后使用上述清洗命令。正式导入入口固定核验随仓库发布的离线批次及其摘要，新批次的试采和清洗不会自动替换或写入开发库。

---

## PostgreSQL 数据库设计

**本地单品类电影社区　｜　PostgreSQL 14.24**

[下载数据库设计 PDF](docs/数据库设计.pdf)

### 任务书第四部分的四个问题

1. **为什么拆表？** 电影资料、外部来源和用户行为各自维护。观看状态、评分、短评可以独立存在，撤分不会删掉短评或观看记录。详见 §1、§4.1。
2. **如何表达表间关系？** 一部电影对应多条短评，短评用外键指向电影。电影和类型通过 `movie_genres` 关联，联合主键防止重复。电影与导演同样用关联表，另存署名顺序。详见 §2–4。
3. **约束与索引解决什么问题？** 主外键保证引用有效，唯一性约束防止重复投票、点赞及关注，检查约束限制整数星级和禁止自关注。按电影、用户和类型的常见查询方向补充索引，详见 §4、§5、§7。
4. **平均分与人数如何更新？** 普通视图 `movie_rating_stats` 仅聚合站内评分，增删改后查询即可得到当前均分、人数及五档分布。无票时均分为 NULL，人数为 0。豆瓣初始分单独展示。详见 §6。

一位用户把同一部电影标为“看过”、打了五星，又在两次观影后分别写下短评。如果他撤回评分，两条短评、收到的赞和观看状态都应保留。因此，系统分别记录状态、评分和短评。电影详情页把它们按各自的粒度读回，始终把豆瓣初始分与本地用户投票分开展示。

本设计以[正式建表脚本](schema.sql)、[角色授权](sql/roles.sql)和 PostgreSQL 系统目录为准。14 张业务表共有 63 列、19 条外键、27 条命名检查约束和 26 个索引，另有 2 个触发器和 2 个实时统计视图。数据库专项检查见 §9，五组复测见[开发与验收](docs/开发与验收.md)。

### 1. 项目范围与需求分析

系统只处理电影。所有持久业务数据使用 PostgreSQL。第 06 轮使用隔离样本核验结构。第 07 轮已将浏览器保存、离线解析和清洗的 10 部电影与 30 条外部短评导入开发库。第 08 轮已实现注册、登录、退出、当前用户和只读个人记录 API。第 09 轮新增电影检索与详情 API。第 10 轮实现观看状态、评分及本地短评写入。第 11 轮实现统一的评分统计与站内高分榜。第 12 轮接入片单、推荐语和所有权校验。第 13 轮接入点赞、关注、粉丝和动态 API。第 14 轮新增服务端网页，复用已有查询、权限与事务。

| 用户需求 | 关系及关键约束 | 数据库验证与应用边界 |
| --- | --- | --- |
| 注册、登录、退出 | users 用唯一用户名、密码哈希和非负会话版本 | D02 检查重名和空值。后端负责哈希验证和版本失效 |
| 个人记录 | 按 user_id 查 movie_statuses、ratings、reviews，按 owner_id 查 movie_lists | D08 验证用户删除边界。后端从登录态取本人编号 |
| 浏览、关键词和分类 | movies 经 movie_genres 连接 genres，片名可重，归类不可重复 | D02、§7 分类查询。第 09 轮以 EXISTS 筛选电影，按主键分页后加载完整关联。已测试访客、登录者、关键词转义与分页 |
| 电影详情 | movie_directors 按署名位次连接 directors，movie_sources 按共享键取初始分，短评作者用左联 | D02、D04 与 §6。外评不能因无作者而在详情中丢失 |
| 标记想看、在看、看过 | movie_statuses 每人每片最多一个当前状态 | 第 10 轮通过联合主键冲突处理切换，撤分和删评均保留状态 |
| 打分、改分、撤分 | ratings 每人每片一票，1–5 整数 | 第 10 轮严格校验 JSON 整数。新增冲突返回 409，改分只更新本人已有行 |
| 多条短评与编辑 | reviews 独立编号，身份固定，local 与 douban 互斥 | 第 10 轮以登录身份、短评编号及 local 来源共同限定改删。RLS 限定来源，作者归属由应用检查 |
| 平均分、人数、五档及榜单 | movie_rating_stats 按电影聚合，无票仍返回 | D06 逐步核对分布、并列及零票 |
| 自定义片单 | movie_lists 与 movie_list_items 分离，同名可共存，同单同片唯一 | D07 验证推荐语和删除。展示本人及他人的单，写操作需核对所有者 |
| 点赞与取消 | review_likes 只接受他人本地评，review_like_stats 逐评计数 | D05、D09 检查自赞、重复、撤销和并发 |
| 关注、粉丝、最近动态 | follows 是有向边，联合主键去重，禁止自环 | D07、§7 验证反向及取关。动态按当前关注关系联接评分与本地评，第 14 轮取关后动态页为空 |

### 2. 完整 ER 图与关系说明

[查看可缩放总图](docs/ER.svg) · [Mermaid 源码](docs/ER.mmd) · [电影与来源](docs/catalog.svg) · [状态、评分和短评](docs/interaction.svg) · [片单和关注](docs/community.svg)

![14 张表的主键、外键和 19 条关系](docs/ER.svg)

<details>
<summary>展开总图的 Mermaid 源码（可单独复制渲染）</summary>

```mermaid
erDiagram
    direction TB
    directors {
        int director_id PK
    }
    genres {
        int genre_id PK
    }
    movies {
        int movie_id PK
    }
    movie_directors {
        int movie_id PK, FK
        int director_id PK, FK
    }
    movie_genres {
        int movie_id PK, FK
        int genre_id PK, FK
    }
    movie_sources {
        int movie_id PK, FK
    }
    movie_statuses {
        int user_id PK, FK
        int movie_id PK, FK
    }
    ratings {
        int user_id PK, FK
        int movie_id PK, FK
    }
    users {
        int user_id PK
    }
    reviews {
        int review_id PK
        int movie_id FK
        int user_id FK
        int source_movie_id FK
    }
    review_likes {
        int review_id PK, FK
        int user_id PK, FK
    }
    movie_lists {
        int list_id PK
        int owner_id FK
    }
    movie_list_items {
        int list_id PK, FK
        int movie_id PK, FK
    }
    follows {
        int follower_id PK, FK
        int followed_id PK, FK
    }
    movies ||--o{ movie_directors : "作品"
    directors ||--o{ movie_directors : "署名"
    movies ||--o{ movie_genres : "归类"
    genres ||--o{ movie_genres : "类型"
    movies ||--o| movie_sources : "采集来源"
    users ||--o{ movie_statuses : "标记者"
    movies ||--o{ movie_statuses : "状态对象"
    users ||--o{ ratings : "投票人"
    movies ||--o{ ratings : "被评电影"
    movies ||..o{ reviews : "评述"
    users |o..o{ reviews : "本地作者"
    movie_sources |o..o{ reviews : "外评依据"
    reviews ||--o{ review_likes : "获赞"
    users ||--o{ review_likes : "点赞者"
    users ||..o{ movie_lists : "创建者"
    movie_lists ||--o{ movie_list_items : "所属片单"
    movies ||--o{ movie_list_items : "收录"
    users ||--o{ follows : "关注者"
    users ||--o{ follows : "被关注者"
```

</details>

只画业务表及其主外键。圆圈表示可为零，竖线表示一，叉脚表示多。实线表示外键属于子表主键，虚线表示不属于。视图按查询计算，单列于 §3.5。局部图只显示所在模块涉及的关系，完整父键见 §4.3。

- 一部电影可有零到一份当前来源，每份来源恰属一部电影。两表共享 movie_id。外部豆瓣号不承担站内互动的连接职责。
- 电影和导演、电影和类型、片单和电影均为多对多，由各自的明细行连接。用户与电影间的状态和评分也各自形成多对多，一对用户和电影可对应多条独立短评。
- 每条 reviews 记录都指向一部 movies。图中用户、来源两条父端各为零或一，**不能同时缺失或同时存在**。本地评恰有一位作者，外评恰有一份同片来源。每条短评可获零到多个赞，外评的赞数由写入规则限定为零。
- 一个用户可拥有多张片单，一张片单可有多条明细。follows 的 follower_id 是发起者，followed_id 是被关注者，都引用 users.user_id。查粉丝时从被关注端反查，互相关注需要两行。

### 3. 逐表字段字典

“可空”按物理列记录。无默认值的可空列省略时为 NULL，必填列需显式给值或由数据库生成。IDENTITY 表示 GENERATED ALWAYS AS IDENTITY。TIMESTAMPTZ 即 timestamp with time zone。两列 numeric 均不指定精度与标度。PK1、PK2 按联合主键顺序编号，单列 PK 自身唯一。U 表示额外单列唯一，U1、U2 共同构成一项唯一约束。K 编号指向 §4.2 的精确检查条件。时间默认 now() 只负责插入时赋值，更新需另行指定。

#### 3.1 用户与登录


##### users

一行记录一个站内账号。昵称可重，账号与作品分离，改昵称无须改动历史内容。

| 字段 | 含义 | PostgreSQL 类型 | 可空 | 默认或生成 | 主键及唯一 | 外键指向 | 检查 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| user_id | 站内用户号 | integer | 否 | IDENTITY | PK | — | — |
| username | 登录用户名，区分大小写 | text | 否 | 无 | U | — | K26 |
| password_hash | 密码哈希，应用负责生成 | text | 否 | 无 | — | — | K24 |
| nickname | 展示昵称 | text | 否 | 无 | — | — | K25 |
| registered_at | 注册时刻 | timestamptz | 否 | now() | — | — | — |
| session_version | 会话版本，退出时递增 | integer | 否 | 0 | — | — | K27 |

#### 3.2 电影目录与来源

![电影、导演、类型与来源](docs/catalog.svg)


##### movies

一行记录一部站内电影。片名和年份都不能可靠辨别身份，用内部编号连接所有业务。

| 字段 | 含义 | PostgreSQL 类型 | 可空 | 默认或生成 | 主键及唯一 | 外键指向 | 检查 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| movie_id | 站内电影号 | integer | 否 | IDENTITY | PK | — | — |
| title | 展示片名，可重名 | text | 否 | 无 | — | — | K18 |
| raw_title | 采集原题，保留证据 | text | 否 | 无 | — | — | K16 |
| original_title | 有独立依据时保存原名 | text | 是 | 无 | — | — | K15 |
| release_year | 上映年 | smallint | 否 | 无 | — | — | K19 |
| summary | 完整简介，可多段 | text | 否 | 无 | — | — | K17 |

##### movie_sources

一行记录一部电影的一份当前外部基准。来源、量表和摘要单独受保护，站内改分不会改写采集证据。

| 字段 | 含义 | PostgreSQL 类型 | 可空 | 默认或生成 | 主键及唯一 | 外键指向 | 检查 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| movie_id | 共享电影号 | integer | 否 | 无 | PK | movies.movie_id | — |
| douban_id | 豆瓣电影号，数字串 | text | 否 | 无 | U | — | K08、K13 |
| source_url | 采集详情页地址 | text | 否 | 无 | — | — | K13 |
| source_mode | 采集方式 | text | 否 | 无 | — | — | K09 |
| captured_at | 真实采集时刻，不默认导入时刻 | timestamptz | 否 | 无 | — | — | — |
| time_basis | 时间依据代码 | text | 否 | 无 | — | — | K12 |
| sha256 | 原页摘要 | text | 否 | 无 | — | — | K07 |
| douban_rating | 豆瓣初始分，十分制 | numeric | 否 | 无 | — | — | K10 |
| rating_scale | 来源评分上限 | smallint | 否 | 无 | — | — | K10、K11 |

##### directors

一行记录一个导演档案。姓名可重，使用稳定编号区分同名人物。

| 字段 | 含义 | PostgreSQL 类型 | 可空 | 默认或生成 | 主键及唯一 | 外键指向 | 检查 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| director_id | 导演号 | integer | 否 | IDENTITY | PK | — | — |
| name | 真实署名，不按同名合并 | text | 否 | 无 | — | — | K01 |

##### movie_directors

一行记录某导演在某片的一次署名。顺序属于这次合作，同一导演在不同影片可有不同位次。

| 字段 | 含义 | PostgreSQL 类型 | 可空 | 默认或生成 | 主键及唯一 | 外键指向 | 检查 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| movie_id | 作品号 | integer | 否 | 无 | PK1、U1 | movies.movie_id | — |
| director_id | 署名导演号 | integer | 否 | 无 | PK2 | directors.director_id | — |
| billing_order | 正整数署名位次 | smallint | 否 | 无 | U2 | — | K04 |

##### genres

一行记录一个可复用的类型。统一名称便于分类检索和维护。

| 字段 | 含义 | PostgreSQL 类型 | 可空 | 默认或生成 | 主键及唯一 | 外键指向 | 检查 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| genre_id | 类型号 | integer | 否 | IDENTITY | PK | — | — |
| name | 规范类型名 | text | 否 | 无 | U | — | K03 |

##### movie_genres

一行记录一部电影与一个类型的关联。按组合去重，不把类型存成分隔字符串。

| 字段 | 含义 | PostgreSQL 类型 | 可空 | 默认或生成 | 主键及唯一 | 外键指向 | 检查 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| movie_id | 电影号 | integer | 否 | 无 | PK1 | movies.movie_id | — |
| genre_id | 类型号 | integer | 否 | 无 | PK2 | genres.genre_id | — |

#### 3.3 状态、评分与社区内容

![本地互动和来源条件](docs/interaction.svg)


##### movie_statuses

一行记录用户对某片的当前标记。未标记时没有行，状态变化不影响投票和短评。

| 字段 | 含义 | PostgreSQL 类型 | 可空 | 默认或生成 | 主键及唯一 | 外键指向 | 检查 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| user_id | 标记者 | integer | 否 | 无 | PK1 | users.user_id | — |
| movie_id | 标记电影号 | integer | 否 | 无 | PK2 | movies.movie_id | — |
| status | 想看、在看或看过 | text | 否 | 无 | — | — | K14 |
| updated_at | 最近标记时刻 | timestamptz | 否 | now() | — | — | — |

##### ratings

一行记录用户给某片的一张当前票。改分更新原行，撤分删除该行。

| 字段 | 含义 | PostgreSQL 类型 | 可空 | 默认或生成 | 主键及唯一 | 外键指向 | 检查 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| user_id | 投票人 | integer | 否 | 无 | PK1 | users.user_id | — |
| movie_id | 被评电影号 | integer | 否 | 无 | PK2 | movies.movie_id | — |
| stars | 站内整数星级 | numeric | 否 | 无 | — | — | K20 |
| created_at | 首次投票时刻 | timestamptz | 否 | now() | — | — | K21 |
| updated_at | 最近改分时刻 | timestamptz | 否 | now() | — | — | K21 |

##### reviews

一行记录一条本地或豆瓣短评。统一目标编号便于详情及点赞，用户和电影组合不唯一。

| 字段 | 含义 | PostgreSQL 类型 | 可空 | 默认或生成 | 主键及唯一 | 外键指向 | 检查 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| review_id | 站内短评号 | integer | 否 | IDENTITY | PK | — | — |
| movie_id | 所属电影号 | integer | 否 | 无 | — | movies.movie_id | — |
| origin | 来源类别 | text | 否 | 无 | — | — | K23 |
| user_id | 本地作者，外评为空 | integer | 是 | 无 | — | users.user_id | K23 |
| source_id | 外评编号，仅外评必填且部分唯一 | text | 是 | 无 | 外评唯一 | — | K23 |
| body | 短评全文 | text | 否 | 无 | — | — | K22 |
| published_at | 本地发表时刻，外评为空 | timestamptz | 是 | 无 | — | — | K23 |
| updated_at | 本地编辑时刻，外评为空 | timestamptz | 是 | 无 | — | — | K23 |
| source_movie_id | 只读来源引用，外评必有 | integer | 是 | STORED，见下 | — | movie_sources.movie_id | — |

source_movie_id 的生成规则为 `GENERATED ALWAYS AS (CASE WHEN origin = 'douban' THEN movie_id ELSE NULL END) STORED`。目录确认依赖 origin 和 movie_id。仅数据库维护，写入时省略此列。外评来源号唯一由 reviews_external_uidx 保证。身份变更限制见 §5。

##### review_likes

一行记录一个用户对一条短评的当前赞。独立关系让撤销和重复请求都能按键处理。

| 字段 | 含义 | PostgreSQL 类型 | 可空 | 默认或生成 | 主键及唯一 | 外键指向 | 检查 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| review_id | 目标短评号 | integer | 否 | 无 | PK1 | reviews.review_id | — |
| user_id | 点赞人，不能是作者 | integer | 否 | 无 | PK2 | users.user_id | — |
| created_at | 点赞时刻 | timestamptz | 否 | now() | — | — | — |

#### 3.4 片单与用户关系

![片单所有权和双向引用](docs/community.svg)


##### movie_lists

一行记录用户创建的一张片单。名称不作为键，同一人可建同名片单，空单也能存在。

第 12 轮 API 从登录会话取得创建者。在同一事务中复核会话版本，修改既有片单时用 FOR UPDATE 锁定该片单并比较 owner_id。外键只保证引用有效，不能替代这一步授权。添加时对 (list_id, movie_id) 冲突返回 409，修改推荐语必须显式指定两列。删除整单仅删除父行，由外键清除所属明细。

| 字段 | 含义 | PostgreSQL 类型 | 可空 | 默认或生成 | 主键及唯一 | 外键指向 | 检查 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| list_id | 片单号 | integer | 否 | IDENTITY | PK | — | — |
| owner_id | 创建者 | integer | 否 | 无 | — | users.user_id | — |
| name | 片单名 | text | 否 | 无 | — | — | K06 |
| description | 片单介绍，允许空串 | text | 否 | `''` | — | — | — |
| created_at | 创建时刻 | timestamptz | 否 | now() | — | — | — |

##### movie_list_items

一行记录某片加入某单的一条明细。推荐理由属于此次收录，与电影简介无关。

| 字段 | 含义 | PostgreSQL 类型 | 可空 | 默认或生成 | 主键及唯一 | 外键指向 | 检查 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| list_id | 所属片单号 | integer | 否 | 无 | PK1 | movie_lists.list_id | — |
| movie_id | 收录电影号 | integer | 否 | 无 | PK2 | movies.movie_id | — |
| recommendation | 可选推荐语 | text | 是 | 无 | — | — | K05 |
| added_at | 加入时刻 | timestamptz | 否 | now() | — | — | — |

##### follows

一行记录一次仍有效的单向关注。关注与粉丝可从同一关系正反向读取。

| 字段 | 含义 | PostgreSQL 类型 | 可空 | 默认或生成 | 主键及唯一 | 外键指向 | 检查 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| follower_id | 关注发起人 | integer | 否 | 无 | PK1 | users.user_id | K02 |
| followed_id | 被关注人 | integer | 否 | 无 | PK2 | users.user_id | K02 |
| created_at | 关注开始时刻 | timestamptz | 否 | now() | — | — | — |

#### 3.5 普通视图返回列

下列为结果语义，不能把视图目录的可空标志直接等同于聚合结果可能为 NULL。两个视图不增加业务表的物理列数。

| 视图 | 列 | 类型 | 结果可空 | 来源与含义 |
| --- | --- | --- | --- | --- |
| movie_rating_stats | movie_id | integer | 否 | movies 主键，每部一行 |
| movie_rating_stats | average_rating | numeric | 是 | AVG(ratings.stars)，无票为空 |
| movie_rating_stats | rating_count | bigint | 否 | COUNT(ratings.user_id)，无票为零 |
| movie_rating_stats | star_1 | bigint | 否 | FILTER 只计 1 星，无匹配为零 |
| movie_rating_stats | star_2 | bigint | 否 | FILTER 只计 2 星，无匹配为零 |
| movie_rating_stats | star_3 | bigint | 否 | FILTER 只计 3 星，无匹配为零 |
| movie_rating_stats | star_4 | bigint | 否 | FILTER 只计 4 星，无匹配为零 |
| movie_rating_stats | star_5 | bigint | 否 | FILTER 只计 5 星，无匹配为零 |
| review_like_stats | review_id | integer | 否 | reviews 主键，每评一行 |
| review_like_stats | like_count | bigint | 否 | COUNT(review_likes.user_id)，无赞为零 |

### 4. 规范化、约束与删除规则

#### 4.1 用业务依赖解释拆表

**第一范式。** 清洗记录《七宗罪 Se7en》（1292223）带有剧情、悬疑、惊悚、犯罪四种类型。一个类型对应 genres 一行，电影通过四条 movie_genres 关系归类。其他影片可以复用这些类型。一个单元格只存一个类型编号，筛选无需拆字符串。导演同样拆为档案与署名。

**第二范式。** (list_id, movie_id) → recommendation, added_at。在“推理入门”中可推荐《七宗罪》的线索，在“摄影赏析”中可推荐它的光影。这是说明关系的例子。只有片号无法确定是哪份推荐语，只有单号也无法确定推荐哪部片。片名只依赖 movie_id，故留在 movies。类似地，(user_id, movie_id) 决定当前 stars，每个用户最多贡献一票，短评则由 review_id 决定，同一对人和片允许多评。

**第三范式。** list_id → owner_id → nickname。如果把昵称复制到每张片单，改名就可能只更新部分片单。movie_lists 只存 owner_id，按 users.user_id 取当前昵称。方向也属于关系本身，(A,B) 与 (B,A) 表示不同关注，(A,A) 既不能提供他人动态，又违反禁止自关注的要求。

**有意保留的证据和派生值。** raw_title 记录采集时的题名，展示片名改变后仍可追溯。rating_scale 是固定为 10 的来源证据，用非空与 CHECK 限制。source_movie_id 是为条件外键付出的受控重复，由数据库随行计算，避免手写两个不同的片号。来源 URL 可从编号构造，但作为证据保留并逐行校验。标题状态则按原名是否为空[读取时计算](sql/title_status.sql)。这几处取舍避免把所有物理列都笼统称为无冗余。没有存储均分、评分人数或赞数。

#### 4.2 非空、唯一与 CHECK

**唯一边界。** 14 组主键的完整列序见 §7.1。7 组联合主键分别防止重复署名、归类、状态、投票、点赞、收录和同向关注。另有 4 项 UNIQUE，分别限制用户名、类型名、豆瓣电影号和同一片的署名位次。reviews_external_uidx 仅对 douban 的 source_id 唯一。电影名、导演名、昵称、同一人的片单名均可重名。

**非空边界。** 63 列中 56 列非空，含主键成员。七个可空列为 movies.original_title、movie_list_items.recommendation 及 reviews 的 user_id、source_id、published_at、updated_at、source_movie_id。CHECK 遇未知值可能放行，必填项用非空约束，分支显式判空。K23 用 IS TRUE 收口。两种评分均使用未限定标度的 numeric，先保住输入的小数再比较。若把 3.5 先转整数，数据库可能只看到 4，故应用也应直接绑定原数值。

**27 个命名检查。** 下表采用建表表达式，省略 CHECK 外层括号和模式前缀。edge_trim 对两端 ASCII 空白、全角空格、常见零宽字符等作剔除检查，不重写正文。命名与 PostgreSQL 实际保存的表达式可在[目录证据](docs/第06轮实测.json)的 catalog.keys 中对读。

| 号 | 表 | 约束名 | 表达式 | 目的 |
| --- | --- | --- | --- | --- |
| K01 | directors | directors_name_present | `edge_trim(name) <> ''` | 防止空署名 |
| K02 | follows | follows_not_self | `follower_id <> followed_id` | 拒绝自关注 |
| K03 | genres | genres_name_clean | `name <> '' AND name = edge_trim(name)` | 防空名及首尾空白变体 |
| K04 | movie_directors | billing_positive | `billing_order >= 1` | 署名位次从 1 起 |
| K05 | movie_list_items | recommendation_valid | `recommendation IS NULL OR edge_trim(recommendation) <> ''` | 可不写，写了不能纯白 |
| K06 | movie_lists | lists_name_present | `edge_trim(name) <> ''` | 拒绝空单名 |
| K07 | movie_sources | source_digest_valid | `sha256 ~ '^[0-9a-fA-F]{64}$'` | 要求 64 位十六进制 |
| K08 | movie_sources | source_id_valid | `douban_id ~ '^[1-9][0-9]*$'` | 排除空号、前导零和非数字 |
| K09 | movie_sources | source_mode_valid | `source_mode IN ('offline','online')` | 限定离线或在线 |
| K10 | movie_sources | source_rating_valid | `douban_rating > 0 AND douban_rating <= rating_scale` | 拦截零分、负分和超量表值 |
| K11 | movie_sources | source_scale_valid | `rating_scale = 10` | 防止误用五星量表 |
| K12 | movie_sources | source_time_valid | `time_basis IN ('confirmed_file_mtime','user_provided','existing_sidecar','request_time','response_time')` | 限定时间证据代码 |
| K13 | movie_sources | source_url_valid | source_url = 'https://movie.douban.com/subject/' &#124;&#124; douban_id &#124;&#124; '/' | 防止链接与来源号错配 |
| K14 | movie_statuses | status_valid | `status IN ('want','watching','watched')` | 拒绝未知状态 |
| K15 | movies | movies_original_valid | `original_title IS NULL OR edge_trim(original_title) <> ''` | 缺失可空，有值须非白 |
| K16 | movies | movies_raw_present | `edge_trim(raw_title) <> ''` | 保留有效原题 |
| K17 | movies | movies_summary_present | `edge_trim(summary) <> ''` | 简介不得纯白 |
| K18 | movies | movies_title_present | `edge_trim(title) <> ''` | 片名不得纯白 |
| K19 | movies | movies_year_valid | `release_year BETWEEN 1888 AND 9999` | 限制可存年份，导入另核当前年 |
| K20 | ratings | ratings_stars_valid | `stars BETWEEN 1 AND 5 AND stars = trunc(stars)` | 拒绝 3.5、越界和特殊数值 |
| K21 | ratings | ratings_time_valid | `updated_at >= created_at` | 改分不能早于首投 |
| K22 | reviews | reviews_body_present | `edge_trim(body) <> ''` | 拒绝空评 |
| K23 | reviews | reviews_origin_valid | `见下方两分支谓词` | 防止作者、来源号或时间错配 |
| K24 | users | users_hash_present | `edge_trim(password_hash) <> ''` | 拒绝空哈希，不保证算法有效 |
| K25 | users | users_nickname_present | `edge_trim(nickname) <> ''` | 拒绝空昵称 |
| K26 | users | users_username_clean | `username <> '' AND username = edge_trim(username)` | 拒绝空串或两端多余空白 |
| K27 | users | users_version_valid | `session_version >= 0` | 禁止负版本 |

**K23 · reviews_origin_valid**

```text
(
        (origin = 'local' AND user_id IS NOT NULL AND source_id IS NULL
         AND published_at IS NOT NULL AND updated_at IS NOT NULL AND updated_at >= published_at)
        OR
        (origin = 'douban' AND user_id IS NULL AND source_id IS NOT NULL
         AND source_id ~ '^[1-9][0-9]*$' AND published_at IS NULL AND updated_at IS NULL)
    ) IS TRUE
```

本地评需显式给出两个时刻，首次可相同。外评当前没有可靠发表时间，故两个时刻均留空。若将来取得可靠时间，需要先评审规则。K12 只检查依据代码，不验证它和采集方式是否匹配。

#### 4.3 全部外键和删除边界

每项子列引用同类型父主键。NO ACTION 不自动改写子键。CASCADE 从父行向引用行生效，RESTRICT 阻止仍被引用的父行删除。

| 子表.列 | 父表.列 | 更新 | 删除 | 理由 |
| --- | --- | --- | --- | --- |
| follows.followed_id | users.user_id | NO ACTION | CASCADE | 删号清除指向本人的边 |
| follows.follower_id | users.user_id | NO ACTION | CASCADE | 删号清除本人发出的边 |
| movie_directors.director_id | directors.director_id | NO ACTION | RESTRICT | 保护仍有作品的导演 |
| movie_directors.movie_id | movies.movie_id | NO ACTION | CASCADE | 随电影移除署名 |
| movie_genres.genre_id | genres.genre_id | NO ACTION | RESTRICT | 保护仍在使用的类型 |
| movie_genres.movie_id | movies.movie_id | NO ACTION | CASCADE | 随电影移除归类 |
| movie_list_items.list_id | movie_lists.list_id | NO ACTION | CASCADE | 删单只清该单明细 |
| movie_list_items.movie_id | movies.movie_id | NO ACTION | RESTRICT | 不擅改他人片单 |
| movie_lists.owner_id | users.user_id | NO ACTION | CASCADE | 删除本人的片单 |
| movie_sources.movie_id | movies.movie_id | NO ACTION | CASCADE | 移除已允许删除影片的来源 |
| movie_statuses.movie_id | movies.movie_id | NO ACTION | RESTRICT | 保护被标记的电影 |
| movie_statuses.user_id | users.user_id | NO ACTION | CASCADE | 移除本人标记 |
| ratings.movie_id | movies.movie_id | NO ACTION | RESTRICT | 保护有投票的电影 |
| ratings.user_id | users.user_id | NO ACTION | CASCADE | 移除本人票并重算 |
| review_likes.review_id | reviews.review_id | NO ACTION | CASCADE | 删评清除收到的赞 |
| review_likes.user_id | users.user_id | NO ACTION | CASCADE | 删号清除发出的赞 |
| reviews.movie_id | movies.movie_id | NO ACTION | RESTRICT | 保留评述目标 |
| reviews.source_movie_id | movie_sources.movie_id | NO ACTION | RESTRICT | 保留外评所依赖的同片来源 |
| reviews.user_id | users.user_id | NO ACTION | CASCADE | 删号只命中有作者的本地评 |

12 条级联、7 条限制删除。删短评只带走其赞，删片单只带走明细，都保留电影。撤分只动一张票。删用户会清除本人标记、投票、本地评及其收到的赞、发出的赞、片单及明细、双向关注，其他用户的独立内容和无本地作者的外评仍在。有状态、投票、短评或片单引用时删片会整体失败，先前关联不会部分丢失。没有这些引用时才随片清理署名、归类和来源，保留导演与类型档案。即使不删片，也不能删除仍有外评引用的来源。

### 5. 触发器、权限及责任范围

#### 5.1 从一条点赞看三个层次

在 D05 中，短评 6 的作者是用户 101。用户 102 给它点赞成功，再次点赞触发联合主键 review_likes_pkey 的 23505。若换成 101 自赞，即使组合从未出现，也会触发 P5104。前者解决重复，后者检查目标资格。触发器都在行写入前执行，未拦截取消或级联删除。

| 非系统触发器 | 表与时点 | 实际函数和行为 |
| --- | --- | --- |
| reviews_identity_guard | reviews，BEFORE UPDATE，逐行 | guard_review_identity() 以调用者身份对 review_id、user_id、movie_id、origin、source_id、published_at 使用 IS DISTINCT FROM，包括 NULL 切换。改动报 P5101。未读取尚未计算的新生成列 |
| review_likes_guard | review_likes，BEFORE INSERT OR UPDATE，逐行 | guard_like() 禁止换键 P5102。对同一目标 FOR SHARE 读作者与来源。非本地或无作者报 P5103，自赞报 P5104，目标不存在交给外键报 23503 |

guard_like 使用 SECURITY DEFINER，以非超级所有者身份锁目标行。函数限定 search_path 为 pg_catalog、pg_temp，并限定 public.reviews，避免依赖调用者的对象搜索路径。两个触发器函数均收回 PUBLIC 的执行权。业务角色无需获得短评整表更新权。

第 13 轮在同一写事务内复核会话版本，用 FOR UPDATE 锁定目标本地评并检查作者。PUT 写入用 ON CONFLICT (review_id,user_id) DO NOTHING，DELETE 同时限制短评和当前用户。两种操作均从 review_like_stats 读回总数，并独立判断当前用户是否已点赞。数据库触发器仍负责直接写表时的资格约束。

#### 5.2 角色与行级安全

下列为[授权脚本](sql/roles.sql)在隔离库中的实测角色名。部署时可换名。三者都没有超级用户或 BYPASSRLS 属性。表权限和列级更新权分别查询，目录见 privileges。

| 身份 | 可用范围 | 限制 |
| --- | --- | --- |
| lab_owner 对象所有者 | 管理 public 对象、读写业务表、查看视图 | reviews 未强制所有者服从策略，所有者通常绕过行安全，仍受约束和触发器限制。不用于普通请求 |
| lab_import 导入 | 电影、来源、导演、类型、两张目录关联表及 reviews 可查可追加 | reviews 仅能追加外评。没有来源修改删除权，也不管理用户与站内互动 |
| lab_app 业务 | 读电影目录、来源、两视图。users 可读和新增，退出仅授权更新 `session_version`；movie_statuses、ratings、movie_lists、movie_list_items 可增删改查。follows、review_likes 可查、增、删 | 不写来源和目录。不能 UPDATE/DELETE users 的其他字段。短评可读两类，增删仅本地，更新仅本地的 body 和 updated_at。不能改赞键 |

**模式权限按部署环境区分。** 第 06 轮隔离库的 lab_owner 无权转授 public 模式的 USAGE，两个角色通过 PUBLIC 获得 USAGE，授权时曾出现警告。第 07 轮正式开发库已收回 PUBLIC 的 USAGE 和 CREATE，由初始化管理员直接授权。两个受限角色均可使用该模式，均不可在其中建表。第 08.1 轮从目录只读核对正式权限，实际越权写入测试限定在一次性库。

reviews 已启用 RLS。read_reviews 对两个受限角色开放读取。publish_local 仅准业务新增本地评，edit_local 的 USING 与 WITH CHECK 都限本地，remove_local 只选本地行，import_external 只准导入角色写外评。D09 实测业务新增外评报 42501，改删外评各影响 0 行，所有者复查正文未变。导入角色不能改旧来源。

**第 08 轮经本人批准的权限调整。** 为遵循最小权限，业务角色对 `users` 的整表 UPDATE 与 DELETE 已撤销，仅保留注册所需 SELECT、INSERT 和退出所需的 `UPDATE (session_version)`；不新增会话表、触发器或数据库函数，不修改导入角色和 reviews 的行级安全策略。新库由更新后的 `sql/roles.sql` 直接建立该基线；第 08 轮之前创建的旧库由 `sql/round08_users_permissions.sql` 执行一次。变更前后实际 ACL 和回归结果见 [第 08 轮实测记录](docs/第08轮验收.json)；第 05、06 轮原件保留为变更前的历史证据。

**责任边界。** 同一业务连接代表多个用户。数据库知道一行的作者是谁，却无法凭应用传来的编号判定当前浏览者。后端必须从可信登录态取 user_id，编辑、删除、撤赞、取关和改片单均要核对归属并检查行数。退出需递增 session_version，并在后续请求比较凭证版本，按已确认方案使同一账号所有设备的旧登录态一起失效。密码哈希不应由查询接口返回。

#### 当前关注关系与动态查询

第 13 轮的[查询实现](app/services/social.py)沿用候选 Q5 的方向。甲关注乙写入 (follower_id=甲, followed_id=乙)，甲的关注按第一列查，乙的粉丝按第二列查。用户编号由会话确定，目标编号取路径参数，列表不返回登录账号。关注关系的唯一性及不能关注自己的规则由联合主键和 K02 保证。

动态只取当前用户仍关注的作者。用 UNION ALL 合并评分和本地短评，短评的星级占位使用 NULL::numeric。按 ratings.created_at 或 reviews.published_at 倒序，再按动作类型、作者、电影和短评编号升序。评分由作者与电影唯一确定，同人同片多条短评用独立编号区分。分页总数和数据使用同一只读快照。编辑只改变当前内容，取关后刷新即不再返回该作者，重新关注可见其尚未删除的内容。没有另存动态副本。

### 6. 评分视图、点赞视图和高分榜

#### 6.1 各按自己的对象聚合

[建表文件](schema.sql)中的 movie_rating_stats 从 movies 左联 ratings，按 m.movie_id 分组。AVG(r.stars) 忽略空值，无票时为 NULL。COUNT(r.user_id) 只计有投票人的行，不能把无匹配时留下的那一行也用 COUNT(*) 算成一票。五项 COUNT(*) FILTER (WHERE r.stars = n) 分别数 1–5 星。联合主键保证一人一票。来源表不参与，故测试片 101 的豆瓣 9.7 分不会变成一张本地票。

review_like_stats 从 reviews 左联 review_likes，按 r.review_id 分组并 COUNT(l.user_id)。撤销最后一个赞后短评还在，返回 0。删评时外键清赞，统计中也不再有该评。两张普通视图使用查询时可见的数据库快照，无需另写同步计数或刷新任务。代价是读取时需做聚合，数据增长后可据执行计划重新评估。

以下为本轮 lab_app 实际执行的只读查询。101、103 都是测试片号。第一条返回电影 101、均分 NULL、人数及五档全 0。第二条返回本地评 7 有 1 赞，外评 9 有 0 赞。第三条为[高分榜](sql/ranking.sql)。

```sql
SELECT movie_id, average_rating, rating_count,
       star_1, star_2, star_3, star_4, star_5
FROM movie_rating_stats WHERE movie_id = 101;

SELECT r.review_id, r.origin, s.like_count
FROM reviews r JOIN review_like_stats s USING (review_id)
WHERE r.movie_id = 103 ORDER BY r.review_id;

SELECT movie_id, average_rating, rating_count
FROM public.movie_rating_stats
WHERE rating_count > 0
ORDER BY average_rating DESC, rating_count DESC, movie_id ASC;
```

#### 6.2 同片六步对账

下表取自[第 05 轮记录](docs/第05轮验收.json)的 cases，已与[本次复跑](docs/第06轮实测.json)核对。A 为 101，B 为 102。各行前一个编号检查原始票，后一个查视图。

| 操作 | 原表 / 视图编号 | 人数 | 均分 | 1、2、3、4、5 星人数 | 档数之和 |
| --- | --- | ---: | --- | --- | ---: |
| 初始 | D06-04 / D06-05 | 0 | NULL | 0、0、0、0、0 | 0 |
| A 打 5 星 | D06-07 / D06-08 | 1 | 5 | 0、0、0、0、1 | 1 |
| B 打 3 星 | D06-10 / D06-11 | 2 | 4 | 0、0、1、0、1 | 2 |
| A 改 3 星 | D06-13 / D06-14 | 2 | 3 | 0、0、2、0、0 | 2 |
| B 撤分 | D06-17 / D06-18 | 1 | 3 | 0、0、1、0、0 | 1 |
| A 撤分 | D06-20 / D06-21 | 0 | NULL | 0、0、0、0、0 | 0 |

改分只移动票的星档。两人同打 3 星仍有两票。D06-15 的 2 票 × 3 个类型 × 4 条短评产生 24 个组合。对联表结果数行会多算，对星值去重又只剩 1 种分数。详情页应先取每片评分汇总、每评赞数，再独立加载或聚合类型和短评，不把汇总人数再次求和。

#### 6.3 榜单次序为什么会变化

先排除零票，按未提前舍入的均分降序、人数降序、电影 ID 升序。D06-26 的 104 号片有 13 票，均分 46/13，显示一位小数与 105 的 3.5 相同，却在有 16 票的 105 之前。106、107 同为 3.5 且各两人，按编号打破并列。

D08-16 随后删除用户 103，级联撤掉他在 104 的 4 星和在 105 的 4 星。本轮在 D09 后重新运行同一榜单，104 为 42/12，105 为 52/15，106、107 不变。此时次序为 104、106、107、105。两次结果反映不同的票集。

#### 6.4 第 11 轮统计与榜单接口的最终 SQL

以下为现有 schema.sql 的视图原文。业务代码只读取视图。部署过的库无需重新建视图。

```sql
CREATE VIEW movie_rating_stats AS
SELECT m.movie_id, avg(r.stars) AS average_rating, count(r.user_id) AS rating_count,
       count(*) FILTER (WHERE r.stars = 1) AS star_1,
       count(*) FILTER (WHERE r.stars = 2) AS star_2,
       count(*) FILTER (WHERE r.stars = 3) AS star_3,
       count(*) FILTER (WHERE r.stars = 4) AS star_4,
       count(*) FILTER (WHERE r.stars = 5) AS star_5
FROM movies m LEFT JOIN ratings r ON r.movie_id = m.movie_id
GROUP BY m.movie_id;
```

[电影服务](app/services/movies.py)读取[榜单 SQL](sql/ranking.sql)，移除末尾分号后附加绑定的页大小和偏移量。GET /api/movies/top-rated 在同一只读快照内先计数，再取有序编号，然后批量回填电影信息。实际计数及排序语句如下。

```sql
SELECT count(*) FROM public.movie_rating_stats WHERE rating_count > 0;

SELECT movie_id, average_rating, rating_count
FROM public.movie_rating_stats
WHERE rating_count > 0
ORDER BY average_rating DESC, rating_count DESC, movie_id ASC LIMIT %s OFFSET %s;
```

rank 是本页偏移量加页内序号，从 1 起。先按 PostgreSQL numeric 均分排序，再转换为 JSON 数值。无票电影不参与排名，仍出现在普通列表及详情中。个人记录通过以下一次批量查询补充去重后的全部电影统计。用户自己的 stars 与全站 average_rating 分开，douban_rating 和 rating_scale 只作来源展示。

```sql
SELECT v.movie_id, v.average_rating, v.rating_count,
       v.star_1, v.star_2, v.star_3, v.star_4, v.star_5,
       s.douban_rating, s.rating_scale
FROM movie_rating_stats v LEFT JOIN movie_sources s USING (movie_id)
WHERE v.movie_id=ANY(%s);
```

列表和详情使用同一视图与单片最多一行的来源记录。标签、导演使用有序数组子查询，短评总数单独计数，赞按短评汇总。评分不与这些明细交叉聚合。每个请求在一个只读可重复读快照中读取，提交后的新请求会看到最新票数。分页之间若有新投票，榜单可正常变动。

### 7. 索引与查询计划

#### 7.1 逐项索引清单

全部为 B-tree。未标顺序的列为 ASC NULLS LAST，DESC 默认 NULLS FIRST，显式 NULLS LAST 优先。下表按实际索引名记录，列序同时给出联合键顺序。14 个主键与 4 个额外唯一约束已自动建索引，另建 1 个部分唯一和 7 个查询索引。

| 索引名 | 表 | 类别 | 键列及条件 | 解决的问题 |
| --- | --- | --- | --- | --- |
| billing_position_unique | movie_directors | 自动 UNIQUE | `(movie_id, billing_order)` | 同片位次唯一，按顺序读署名 |
| directors_pkey | directors | 自动 PK | `(director_id)` | 按导演号取档案 |
| followers_idx | follows | 手工查询 | `(followed_id, follower_id)` | 按被关注者找粉丝 |
| follows_pkey | follows | 自动 PK | `(follower_id, followed_id)` | 按发起者列关注，拒绝重复边 |
| genres_movies_idx | movie_genres | 手工查询 | `(genre_id, movie_id)` | 按类型反查电影 |
| genres_name_key | genres | 自动 UNIQUE | `(name)` | 按规范名称复用 |
| genres_pkey | genres | 自动 PK | `(genre_id)` | 按类型号定位 |
| lists_owner_idx | movie_lists | 手工查询 | `(owner_id, created_at DESC, list_id DESC)` | 个人片单按新到旧，编号破同刻并列 |
| movie_directors_pkey | movie_directors | 自动 PK | `(movie_id, director_id)` | 同片同导演一次 |
| movie_genres_pkey | movie_genres | 自动 PK | `(movie_id, genre_id)` | 逐片读类型，拒绝重复 |
| movie_list_items_pkey | movie_list_items | 自动 PK | `(list_id, movie_id)` | 按单列成员，同片限一次 |
| movie_lists_pkey | movie_lists | 自动 PK | `(list_id)` | 定位单张片单 |
| movie_sources_douban_id_key | movie_sources | 自动 UNIQUE | `(douban_id)` | 按外部编号定位，防重复来源 |
| movie_sources_pkey | movie_sources | 自动 PK | `(movie_id)` | 每片最多一份来源 |
| movie_statuses_pkey | movie_statuses | 自动 PK | `(user_id, movie_id)` | 按用户查标记，同片限一条 |
| movies_pkey | movies | 自动 PK | `(movie_id)` | 定位电影 |
| movies_title_idx | movies | 手工查询 | `(title)` | 片名等值和有序读取 |
| ratings_movie_idx | ratings | 手工查询 | `(movie_id, stars)` | 按片取票及分档 |
| ratings_pkey | ratings | 自动 PK | `(user_id, movie_id)` | 用户查票，每片一票 |
| review_likes_pkey | review_likes | 自动 PK | `(review_id, user_id)` | 按评计赞，同人不重复 |
| reviews_author_idx | reviews | 手工查询 | `(user_id, published_at DESC, review_id DESC) WHERE (origin = 'local')` | 本人本地评与动态，不扫描外评子集 |
| reviews_external_uidx | reviews | 手工部分唯一 | `(source_id) WHERE (origin = 'douban')` | 仅外评防重复，允许多条本地评 |
| reviews_movie_idx | reviews | 手工查询 | `(movie_id, published_at DESC NULLS LAST, review_id DESC)` | 按片分页，未知发表时间排末尾 |
| reviews_pkey | reviews | 自动 PK | `(review_id)` | 定位单评及点赞目标 |
| users_pkey | users | 自动 PK | `(user_id)` | 按用户号联接 |
| users_username_key | users | 自动 UNIQUE | `(username)` | 用户名登录检索及拒绝重名 |

主键前缀不能同时覆盖相反的查找方向，例如 follows 的首列是 follower_id，粉丝查询已知的却是 followed_id。部分索引只覆盖满足谓词的行，读取本地动态应明确限制 origin。片名等值、排序与任意位置匹配要求不同，普通 B-tree 不保证加速 ILIKE '%关键词%'。未启用 pg_trgm。没有为所有低频外键反查额外建索引。

#### 7.2 实测计划

本轮在隔离库 A 完成 D09 后，由所有者对 14 表执行 ANALYZE，再由 lab_app 在只读事务中运行以下查询。enable_seqscan 保持 on。完整计划、SQL 和返回行见[本轮实测](docs/第06轮实测.json)的 queries。

```sql
EXPLAIN (ANALYZE, BUFFERS)
SELECT m.movie_id, m.title
FROM movie_genres g JOIN movies m USING (movie_id)
WHERE g.genre_id = 101 ORDER BY m.movie_id;

EXPLAIN (ANALYZE, BUFFERS)
SELECT review_id, published_at
FROM reviews WHERE movie_id = 101
ORDER BY published_at DESC NULLS LAST, review_id DESC;

EXPLAIN (ANALYZE, BUFFERS)
SELECT follower_id FROM follows
WHERE followed_id = 101 ORDER BY follower_id;
```

| 查询 | 输入规模 | 实际节点和返回行 | 共享缓冲命中 / 执行时间 |
| --- | --- | --- | --- |
| by_genre | movies 11 行，movie_genres 3 行 | 两表 Seq Scan，关联筛至 1 条，Hash Join 后 Sort，返回 1 行 | 2 / 0.041 ms |
| by_movie | reviews 7 行 | Seq Scan 后按时间、编号 Sort，返回 4 行 | 1 / 0.018 ms |
| fans | follows 1 行 | Seq Scan 后 Sort，返回粉丝 102 共 1 行 | 1 / 0.010 ms |

三次都没有走预期方向的索引。表只占很少的页，顺序扫描加小排序可省去额外的索引访问。单次耗时包含测量开销，不能外推生产性能或加速倍数。扩大数据量及改变选择率后应重新分析。

### 8. 清洗数据映射与实际导入

在线采集收到指向安全验证的 HTTP 302 后停止，实际数据来自浏览器保存的公开电影详情页，经程序离线解析并清洗。时间依据为已确认的原文件修改时刻。此过程没有在线自动抓取成功的记录。采集与清洗过程可对照[离线解析脚本](scripts/offline.py)、[清洗脚本](scripts/clean.py)和[质量报告](data/clean/quality_report.json)。

[正式清洗文件](data/clean/movies.json)为唯一电影输入，逐片核查 17 个顶层字段和每条评论的 2 个子字段。质量报告和拒绝清单只用于校验。下表对应[导入脚本](scripts/import_data.py)及[第 07 轮验收](docs/第07轮验收.json)。

| 输入字段 | 目标 | 转换及复核 |
| --- | --- | --- |
| douban_id | movie_sources.douban_id | 正数字符串，不转为本地主键。先按此唯一键定位 movie_id |
| title | movies.title | 完整展示片名。允许同名，用编号判重 |
| raw_title | movies.raw_title | 保留原值供核查 |
| original_title | movies.original_title | 明确识别才填，不按首空格拆分 |
| title_status | 查询派生，无实体列 | 原名为空对应 unsplit，否则 explicit。先与输入比对，本批均为 unsplit |
| release_year | movies.release_year | 整数，导入再核不晚于当年 |
| directors | directors.name、movie_directors.movie_id / director_id / billing_order | 按数组从 1 编位次，先核同片署名，不能跨片按同名自动合并 |
| genres | genres.name、movie_genres.movie_id / genre_id | 按规范名复用类型，按联合键去重，逐片比较完整集合 |
| summary | movies.summary | 保留全文与现有段落，逐片对读 |
| douban_rating | movie_sources.douban_rating | 精确十进制，不生成站内票 |
| rating_scale | movie_sources.rating_scale | 输入须为整数 10，写入前核验原值，避免窄化转换掩盖小数 |
| comments | reviews.movie_id / origin / user_id / published_at / updated_at | 展开数组，按所属电影写 douban，作者、发表与编辑时刻均为空，省略生成列 |
| source_url | movie_sources.source_url | 与豆瓣号对应的详情 URL |
| source_mode | movie_sources.source_mode | 本批均为 offline |
| time_basis | movie_sources.time_basis | 本批为 confirmed_file_mtime，需与方式匹配 |
| sha256 | movie_sources.sha256 | 原始页面的 64 位摘要，不是整份清洗 JSON 的摘要 |
| captured_at | movie_sources.captured_at | 保留带时区的原始时刻，不替代发表时间 |
| comments[].source_id | reviews.source_id | 仅外评按编号去重。同号还要同片同文 |
| comments[].text | reviews.body | 保留全文，不按正文去重。抽核 1292001 下的 565268377 仍为 348 字符 |

**第 07 轮首次空库导入实测行数**

| 电影 | 来源 | 导演档案 | 导演署名 | 类型 | 电影类型关联 | 豆瓣外评 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | 10 | 10 | 10 | 15 | 29 | 30 |

1. 导入前冻结本批豆瓣号、页面摘要、署名顺序、类型集合和短评编号到全文的对应关系。先检查片号及全部外评号唯一，再在单一事务中处理。先建电影和同片来源，再写外评。
2. 重跑复用已有来源的 movie_id，逐字段核对旧证据。已有片按 movie_id 与 billing_order 找署名，再核姓名和已关联的 director_id。若无可靠跨片身份依据，不按同名合并。遇到身份疑点、署名冲突、同号异片或正文不同，记录冲突并回滚，不能覆盖或静默跳过。
3. 以本批对应的内部片号为范围，逐片比对导演顺序、类型、外评号与全文。由电影向来源作反关联，要求缺来源为 0，不能只统计已能连接的行。共享主键只保证至多一份。重跑后要求编号稳定、行数不增，保留本地用户的状态、评分、短评和其他互动。

### 9. 验证证据与局限

#### 9.1 证据分层

[第 05 轮原始 JSON](docs/第05轮验收.json)为历史基线。第 06 轮复用一次性集群流程，再从两个空库执行正式 SQL 和授权。原库、开发数据、旧证据均不参与写入。见[第 06 轮实测 JSON](docs/第06轮实测.json)。

| 组别 | D01 建表 | D02 关联 | D03 评分 | D04 来源 | D05 赞 | D06 统计 | D07 单与关注 | D08 删除 | D09 权限并发 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 第 05 轮 | 2 | 38 | 39 | 22 | 23 | 27 | 17 | 29 | 20 |
| 第 06 轮重跑 | 2 | 38 | 39 | 22 | 23 | 27 | 17 | 29 | 20 |

数据库每次为 217 项有编号的断言步骤，含 98 次预期拒绝及回滚复查，均通过。D01 每库计一项。第 05 轮还独立执行 145 项采集清洗测试，两种口径算术合计 362 项，不能视为 362 个独立业务场景，98 次不重复相加。本轮数据库复跑也不累加到历史数中。

#### 9.2 可定位的代表性输入

以下编号均可在两份 JSON 的 cases 数组按 id 查找，顺序执行前置样本与本组操作。具体 SQL 在 input，预期和实际分别在 expected、actual。数据库拒绝写入且拒绝原因符合预期才算负例通过。

| 编号 | 输入 | 预期 | 实际 | 结论 |
| --- | --- | --- | --- | --- |
| D03-17 | 用户 101 给片 101 打 3.5 | 违反整数星级检查 | 23514，ratings_stars_valid，14 表行不变 | 通过 |
| D04-03、05 | 片 103 未建来源时写外评 8001，再补来源重试 | 先拒绝后成功 | 23503 命中 reviews_source_movie_id_fkey，补齐后生成 103 | 通过 |
| D05-20–23 | 恢复评 6 的赞后删除评 6 | 不影响评 7 的赞 | 剩 (7,102)，评 9 仍无赞 | 通过 |
| D06-13–14 | A 与 B 都给 3 星 | 两人、均分 3 | 两张原票，3 星档与人数同为 2 | 通过 |
| D06-20–21 | 撤最后一票 | 保留影片、均分为空 | 票集为空，视图 1 行，人数及五档为 0 | 通过 |
| D09-18–20 | 两业务连接竞争用户 101 对片 108 同一评的赞 | 一个提交，另一方唯一冲突 | 观察到真实阻塞，后者 23505 命中 review_likes_pkey 并回滚，表和视图均为 1 | 通过 |

#### 9.3 与任务书的对应及限制

任务书第 2 页第四部分的拆表依据见 §1、§3、§4.1，关系和基数见 §2、§4.3，约束与索引用途见 §4–5、§7，平均分和人数更新见 §6。第 4 页独立文档要求的需求分析、ER 图、逐字段结构分别在 §1、§2、§3。第 5–7 页业务在 §1 按功能对应。数据库设计及文档合计 55 分，未自行分配细项分值。

上述第 05、06 轮结论限于 PostgreSQL 14.24、隔离样本及已核验的 SQL。正式导入与幂等重跑见[第 07 轮](docs/第07轮验收.json)，认证与个人记录接口及用户权限收紧见[第 08 轮](docs/第08轮验收.json)。[第 08.1 轮](docs/第08.1轮验收.json)的日常核验允许已有用户及互动，按原表独立复核两个视图和榜单。首次导入零互动检查始终在临时库执行。

第 09–14 轮覆盖检索、互动、统计、片单、关注和双账号网页流程。详见[分轮实现和复测记录](docs/开发与验收.md)。在线试采因安全验证停止，课程样例来自离线解析的 10 部电影，测试结果不代表大规模数据或高并发下的性能。
