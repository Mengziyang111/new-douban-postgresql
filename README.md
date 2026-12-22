# 新豆瓣 · 电影评分与兴趣社区

[数据库设计与 ER 图](docs/数据库设计.md) · [数据库实测核验](docs/数据库核验.md) · [数据来源及重放](data/来源说明.md) · [测试记录](docs/测试记录.md) · [项目报告及 AI 日志](docs/项目完成报告.md)

[查看当前报告 PDF](docs/项目完成报告.pdf) · **81 项集成检查通过**。仓库中标题带有“复核修正版”“评分优化版”的 PDF 为历史版本。

本地课程项目，采用 Python、Flask、Jinja 和 PostgreSQL。浏览、检索、榜单、社区片单及用户主页公开可见。登录后可管理观影状态、星级和短评，给其他人的短评点赞，创建片单，关注用户并查看动态。个人主页的标记和评价也是公开的，请使用演示资料。

## 快速演示

安装 Python 3.11+ 和 PostgreSQL 16（含 pg_trgm）后，解压并进入含 app.py 的目录。在 PowerShell 中运行下面三行。已在当前 Python 环境安装依赖时，可以直接用该环境的解释器执行 demo.py。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe demo.py --pg-bin "C:\Program Files\PostgreSQL\16\bin"
```

将最后的路径换成实际的 PostgreSQL bin 目录。若 initdb 已加入 PATH，可直接运行 `python demo.py`。临时模式使用本机回环地址、随机口令和空闲端口，自动建库并导入 12 部影片。打开终端打印的地址体验。按回车或 Ctrl+C 正常退出后会清理本次临时库，包括演示期间新增的账号和评价。要保留数据或重建测试报告，请使用下一节的常规方式。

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
- 升级旧版时先停止服务，运行 `python db.py`，再重新启动 `python app.py`。初始化会先执行 [评价首发时间迁移](migrations/001_review_created_at.sql)，[数据库完整性迁移](migrations/002_integrity_rules.sql)和[文本约束迁移](migrations/003_text_integrity.sql)，再导入样例。迁移可以重复执行，缺失的首发时间由原更新时间回填，无法恢复旧评价真正的首次发表时间。迁移保留已有合法记录。如果旧库存在非法点赞、全空白必填字段、普通用户占用 seed_ 前缀或来源链接不匹配，则回滚并提示核对，避免静默丢弃旧数据。
- 手动建表可先执行 `psql -v ON_ERROR_STOP=1 -1 -f schema.sql`，再运行 `python db.py` 导入。已有 members 表时跳过完整建表，但仍执行已提交的迁移。重复导入随附数据按电影 ID 和样本序号更新，重建相应标签关联，保留用户记录。脚本不负责删除已从源文件移除的样本或修复任意缺失表。
- 正常演示无需联网采集。12 部影片的片名、年份、标签、豆瓣参考分等取自[直接采集的豆瓣公开榜单快照](data/top250.json)，导演署名、简介与短评由固定版豆瓣 HTML 详情存档补全。两类输入与输出的对应关系见[采集审计](data/crawl_audit.json)。爬虫、访问失败说明、存档来源、清洗和文本转述方法见 [来源说明](data/来源说明.md)。数据库只记录源站十分制快照，本站均分按已导入的逐票星级与本站用户打分实时计算。样本用户不可登录。
- 遇到缺少 pg_trgm.control 时安装与服务器主版本匹配的 PostgreSQL contrib 组件。若提示找不到 members，检查是否在同一终端、相同连接设置下成功运行 db.py。

## 五分钟演示

1. 访客搜索“肖申克”，点“犯罪”，打开详情。展开“均分怎么算？”，对照 5 星和 4 星各一票、本站均分 4.50 与豆瓣十分制参考分。
2. 注册用户 A，用户名使用 3–32 位英文、数字或下划线，密码至少 8 位。登录后标记“看过”，发表 3 星评价并填写短评“雨夜重逢”。随后改为 1 星，保留短评正文，供第 4 步点赞。详情页均分由 4.50 变为 4.00，再变为 3.33。
3. 在社区创建片单，选择两部电影并分别填写推荐语。再次选择已有电影可更新推荐语。
4. 在隐私窗口注册并登录 B。从社区进入 A 主页，查看片单、关注 A、查看关注动态并点赞。切回 A，查看粉丝列表与赞数。
5. B 取消赞后再次点赞。A 清空正文并保留 1 星，核对点赞按钮消失。重新填写正文，确认赞数归零。B 取关，A 移出电影、删除片单和评价。个人主页仍能看到观影标记。

## 自动验证

在项目目录、已配置数据库连接的终端执行 `python test_app.py`，虚拟环境下请使用对应解释器。加 `--report` 可重新生成测试记录。测试会在随机命名的独立 schema 内从头建表、导入两次并验证 HTTP、直接 SQL、事务回滚、只读快照及两会话阻塞与放锁后的实际结果，最后仅移除该 schema。用例针对提交的固定样本。详见 [测试源码](test_app.py)。

在同一连接环境执行 `python verify_design.py --report`，可重建实际约束、索引以及有无索引的执行计划记录。该脚本只在一个隔离事务中添加合成电影进行计划对照，返回时统一回滚。

中文检索索引与数据库 locale 有关，例如隔离 PostgreSQL 16 的 C locale 对“肖申克”未提取三元组，Windows 中文 locale Chinese (Simplified)_China.936 提取了四个。可以执行 `SELECT show_trgm('肖申克');` 和 `EXPLAIN (ANALYZE, BUFFERS)` 核验。查询结果不依赖是否选择索引。

## 文件导航

| 路径 | 用途 |
| --- | --- |
| demo.py | 仅使用本机回环地址的一次性 PostgreSQL 演示 |
| app.py、templates/、static/ | 服务端路由、HTML 表单及样式 |
| schema.sql、db.py | 表、约束、索引、视图及事务导入 |
| data/ | 采集代码、清洗数据和来源说明 |
| docs/ | 设计、测试与报告 |
| verify_design.py | 系统目录与两个索引查询的实际执行计划核验 |
