# 新豆瓣 · 电影评分与兴趣社区

[数据库设计与 ER 图](docs/数据库设计.md) · [数据库实测核验](docs/数据库核验.md) · [数据来源及重放](data/来源说明.md) · [测试记录](docs/测试记录.md) · [项目报告及 AI 日志](docs/项目完成报告.md)

[查看当前报告 PDF](docs/项目完成报告.pdf) · [设计思路与取舍](docs/设计思路与取舍.md) · [答辩复习卡](docs/答辩复习卡.md) · **125 项检查通过**。仓库中标题带有“复核修正版”“评分优化版”的 PDF 为历史版本。

本地课程项目，采用 Python、Flask、Jinja 和 PostgreSQL。浏览、检索、榜单、社区片单及用户主页公开可见。登录后可管理观影状态、星级和短评，给其他人的短评点赞，创建片单，关注用户并查看动态。个人主页的标记和评价也是公开的，请使用演示资料。

## 快速演示

安装 Python 3.11+ 和 PostgreSQL 16（含 pg_trgm）后，解压并进入含 app.py 的目录。在 PowerShell 中运行下面三行。已在当前 Python 环境安装依赖时，可以直接用该环境的解释器执行 demo.py。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe demo.py --pg-bin "C:\Program Files\PostgreSQL\16\bin"
```

将最后的路径换成实际的 PostgreSQL bin 目录。若 initdb 已加入 PATH，可直接运行 `python demo.py`。临时模式使用本机回环地址、随机口令和空闲端口，自动建库并导入 12 部影片。打开终端打印的地址体验。按回车或 Ctrl+C 正常退出后会清理本次临时库，包括演示期间新增的账号和评价。要保留账号和评价，请使用下方的持久数据库方式。

### 一条命令验证提交包

安装上面的依赖后，在项目根目录执行以下命令，替换实际安装路径。

```powershell
.\.venv\Scripts\python.exe demo.py --check --pg-bin "C:\Program Files\PostgreSQL\16\bin"
```

脚本自动创建一个临时 PostgreSQL 实例，运行 125 项检查、数据字典与 ER 关系核对、索引计划对照，结束后清理。本命令无需预建数据库或另开浏览器，不连接已有业务库，默认不修改仓库文件。看到 `125 PASS` 和“全部检查通过”即为成功。若工具目录在 PATH 中，可省略 `--pg-bin`。

附加 `--write-reports` 可重建 [测试记录](docs/测试记录.md) 和 [数据库核验](docs/数据库核验.md)。默认临时库使用 C locale。提交的计划记录在 Windows 上附加 `--locale "Chinese (Simplified)_China.936"` 实测，其他系统可使用本机已安装的中文 locale。不同环境的计划和耗时可能变化。

## 使用持久数据库

需要 Python 3.11 或更高版本、运行中的 PostgreSQL 16 和随 PostgreSQL 提供的 pg_trgm 扩展文件。创建库的角色需要 CREATEDB 权限，在库中需要建表和创建 pg_trgm 的权限。测试还需 CREATE SCHEMA 权限。以下命令在 Windows PowerShell 执行。

```powershell
git clone https://github.com/Mengziyang111/new-douban-postgresql.git
Set-Location new-douban-postgresql
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PGHOST = '127.0.0.1'
$env:PGPORT = '5432'
$env:PGUSER = 'postgres'
$env:PGDATABASE = 'newdouban'
# 如果本机尚未通过 pgpass 等配置认证，可在当前终端输入口令
$env:PGPASSWORD = (Get-Credential -UserName $env:PGUSER -Message '本机 PostgreSQL').GetNetworkCredential().Password
.\.venv\Scripts\python.exe db.py --create
.\.venv\Scripts\python.exe app.py
```

已有源码可跳过 clone 并直接进入包含 app.py 的目录。已配置认证可跳过设置 PGPASSWORD。macOS 或 Linux 用 `.venv/bin/python`，变量用 `export` 设置。浏览器访问 [127.0.0.1:5050](http://127.0.0.1:5050/)，按 Ctrl+C 停止。端口冲突时设置 PORT。默认密钥在启动时随机生成，重启后需重新登录，也可自行设置 SECRET_KEY。仅供本机演示。

### 初始化与重复执行

- `python db.py --create` 先连接同一实例的 postgres 维护库，在目标库不存在时建库。再自动执行 [schema.sql](schema.sql) 并导入 [清洗数据](data/movies.json)。首次初始化必须使用专用空库。看到导入成功再启动 Web 服务。
- 已由管理员建好空库时，使用 `python db.py`。也可以设置 DATABASE_URL 指向该库，它优先于 PG 系列参数，此时不要传 --create。请勿提交本机凭据。
- 升级旧版时先停止服务，运行 `python db.py`，再重新启动 `python app.py`。初始化会先执行 [评价首发时间迁移](migrations/001_review_created_at.sql)、[数据库完整性迁移](migrations/002_integrity_rules.sql)、[文本约束迁移](migrations/003_text_integrity.sql)和[评价版本迁移](migrations/004_review_revision.sql)，再导入样例。迁移可以重复执行，缺失的首发时间由原更新时间回填，无法恢复旧评价真正的首次发表时间。旧评价从第 1 版开始，重跑保留现有版本。升级后请刷新之前打开的页面，新表单会携带评价编号与版本。迁移保留已有合法记录。如果旧库存在非法点赞、全空白必填字段、普通用户占用 seed_ 前缀或来源链接不匹配，则回滚并提示核对，避免静默丢弃旧数据。
- 手动建表可先执行 `psql -v ON_ERROR_STOP=1 -1 -f schema.sql`，再运行 `python db.py` 导入。已有 members 表时跳过完整建表，但仍执行已提交的迁移。重复导入随附数据按电影 ID 和样本序号更新，重建相应标签关联，保留用户记录。脚本不负责删除已从源文件移除的样本或修复任意缺失表。
- 正常演示无需联网采集。12 部影片的片名、年份、标签、豆瓣参考分等取自[直接采集的豆瓣公开榜单快照](data/top250.json)，导演署名、简介与短评由固定版豆瓣 HTML 详情存档补全。两类输入与输出的对应关系见[采集审计](data/crawl_audit.json)。爬虫、访问失败说明、存档来源、清洗和文本转述方法见 [来源说明](data/来源说明.md)。数据库只记录源站十分制快照，本站均分按已导入的逐票星级与本站用户打分实时计算。样本用户不可登录。
- 遇到缺少 pg_trgm.control 时安装与服务器主版本匹配的 PostgreSQL contrib 组件。若提示找不到 members，检查是否在同一终端、相同连接设置下成功运行 db.py。

## 五分钟演示

1. 访客搜索“肖申克”，点“犯罪”，打开详情。展开“均分怎么算？”，对照 5 星和 4 星各一票、本站均分 4.50 与豆瓣十分制参考分。
2. 注册用户 A，用户名使用 3–32 位英文、数字或下划线，密码至少 8 位。登录后标记“看过”，发表 3 星评价并填写短评“雨夜重逢”。随后改为 1 星，保留短评正文，供第 4 步点赞。详情页均分由 4.50 变为 4.00，再变为 3.33。
3. 在社区创建片单，选择两部电影并分别填写推荐语。再次选择已有电影可更新推荐语。
4. 在隐私窗口注册并登录 B。从社区进入 A 主页，查看片单、关注 A、查看关注动态并点赞。切回 A，查看粉丝列表与赞数。
5. B 取消赞后再次点赞。A 清空正文并保留 1 星，核对点赞按钮消失。重新填写正文，确认赞数归零。B 取关，A 移出电影、删除片单和评价。个人主页仍能看到观影标记。

### 复现两个页面同时编辑

从新建的演示库开始。登录一个新账号，对《肖申克的救赎》发表 3 星和短评“雨夜”。在同一浏览器中再打开一次这部电影，两页都显示 3 星。

1. 甲页改为 5 星并保存，显示 3 人、4.67。
2. 乙页保留旧的 3 星，改写短评为“图书馆的光”，按“保存修改”。应出现“评价已变化，本次未保存”，可同时看到已保存的 5 星与可编辑的 3 星草稿。
3. 把草稿星级改为 5 星，按“确认按草稿保存”。两页刷新后都是新正文和 5 星，仍为 3 人、4.67。也可以放弃草稿，直接保留原评价。

草稿仅存在于当前核对页，离开页面前请先确认或另行复制。再次有人修改时，系统会再次要求核对。详见 [多页面测试](check_edits.py)。

## 自动验证

在项目目录、已配置数据库连接的终端执行 `python test_app.py`，虚拟环境下请使用对应解释器。加 `--report` 可重新生成测试记录。测试会在随机命名的独立 schema 内从头建表、导入两次并验证 HTTP、直接 SQL、事务回滚、只读快照及两会话阻塞与放锁后的实际结果，最后仅移除该 schema。用例针对提交的固定样本。详见 [测试源码](test_app.py)。

在同一连接环境执行 `python verify_design.py --report`，可重建实际约束、索引以及有无索引的执行计划记录。该脚本只在一个隔离事务中添加合成电影进行计划对照，返回时统一回滚。

使用已导入数据的持久库时，还可以在查询工具中直接执行 [audit_stats.sql](audit_stats.sql)。这条只读 SQL 将每部电影的实际评分按星级分组，独立核对视图中的均分、票数及五档人数。正常返回 0 行，每个异常结果同时列出预期值和实际值。

中文检索索引与数据库 locale 有关，例如隔离 PostgreSQL 16 的 C locale 对“肖申克”未提取三元组，Windows 中文 locale Chinese (Simplified)_China.936 提取了四个。可以执行 `SELECT show_trgm('肖申克');` 和 `EXPLAIN (ANALYZE, BUFFERS)` 核验。查询结果不依赖是否选择索引。

## 文件导航

| 路径 | 用途 |
| --- | --- |
| demo.py | 仅使用本机回环地址的一次性 PostgreSQL 演示与自检 |
| app.py、templates/、static/ | 服务端路由、HTML 表单及样式 |
| schema.sql、db.py | 表、约束、索引、视图及事务导入 |
| audit_stats.sql | 在任意已导入的项目库中只读核对逐票统计 |
| data/ | 采集代码、清洗数据和来源说明 |
| docs/ | 设计、测试与报告 |
| test_app.py、check_edits.py、check_sources.py | HTTP、SQL、并发、离线数据解析及来源校验 |
| verify_design.py、check_dictionary.py | 系统目录、字段与关系图、两组索引执行计划核验 |
