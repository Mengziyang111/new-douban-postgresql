"""Integration tests against real PostgreSQL. No mocks of SQL or HTTP handlers."""

import hashlib
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal
from unittest.mock import patch

from bs4 import BeautifulSoup
from psycopg import IntegrityError, errors, sql

import db
from app import app
from check_edits import check_edits, review_form
from check_sources import check_pipeline

checks = []
MID = 1292052
movie = f"/movie/{MID}"
stats_url = f"/api/movies/{MID}/stats"


def check(step, actual, expected):
    if actual != expected:
        raise AssertionError(f"{step}: {actual!r} != {expected!r}")
    checks.append((step, expected, actual))
    print("PASS", step, actual)


def check_sources(movies):
    def digest(name):
        raw = (db.ROOT / "data" / name).read_bytes().replace(b"\r\n", b"\n")
        return hashlib.sha256(raw).hexdigest()

    top = json.loads((db.ROOT / "data/top250.json").read_bytes())
    audit = json.loads((db.ROOT / "data/crawl_audit.json").read_bytes())
    fields = ("id", "url", "title", "year", "tags", "score")
    actual = [{k: m[k] for k in fields} for m in movies]
    check(
        "榜单快照 12 个 ID 的地址、片名、年份、类型、评分逐字段核对",
        sorted(actual, key=lambda m: m["id"])
        == sorted(top["movies"], key=lambda m: m["id"]),
        True,
    )
    check(
        "按 LF 字节重算榜单快照与清洗结果的 SHA-256，逐一比对审计清单",
        [
            digest("top250.json") == audit["listing_sha256"],
            digest("movies.json") == audit["output"]["sha256"],
        ],
        [True, True],
    )


def check_failed_upgrade(conn):
    # 在旧库模拟原本能写入的全空白短评。内层保存点覆盖整次升级。
    with conn.transaction(force_rollback=True):
        conn.execute(
            "UPDATE reviews SET body=E'\\t' WHERE id=(SELECT min(id) FROM reviews)"
        )
        try:
            with conn.transaction():
                db.migrate(conn)
        except errors.CheckViolation as exc:
            state = conn.execute("""SELECT
                EXISTS (SELECT FROM reviews WHERE body=E'\\t') AS kept,
                EXISTS (SELECT FROM pg_constraint WHERE conrelid='movies'::regclass
                        AND conname='movies_source_id_match') AS upgraded""").fetchone()
            check(
                "旧库含纯制表符正文，003 失败后保留旧数据、回滚 002",
                [exc.diag.constraint_name, state["kept"], state["upgraded"]],
                ["reviews_body_text", True, False],
            )
        else:
            raise AssertionError("旧库空白正文未被检测")


def check_concurrent_likes(connect, rid, uid):
    """确认原语句被第一会话阻塞，随后放锁让它继续执行。"""
    clear = ("UPDATE reviews SET body=NULL WHERE id=%s", (rid,))
    like = ("INSERT INTO likes VALUES (%s,%s)", (uid, rid))

    def finish(conn, statement):
        try:
            conn.execute(*statement)
            conn.commit()
            return "提交"
        except errors.CheckViolation as exc:
            conn.rollback()
            return exc.sqlstate

    def race(first, second):
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            connect() as owner,
            connect() as waiter,
        ):
            for conn in (owner, waiter):
                conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                conn.execute("SET LOCAL statement_timeout='10s'")
            owner.execute(*first)
            pid = waiter.info.backend_pid
            pending = pool.submit(finish, waiter, second)
            deadline = time.monotonic() + 5
            while not owner.execute(
                "SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s)) AS blocked", (pid,)
            ).fetchone()["blocked"]:
                if pending.done() or time.monotonic() > deadline:
                    owner.rollback()
                    raise AssertionError("未观察到第二会话被第一会话阻塞")
                time.sleep(0.02)
            owner.commit()
            outcome = pending.result(timeout=10)
            row = owner.execute(
                """SELECT body, rating,
                (SELECT count(*) FROM likes WHERE review_id=r.id) AS total
                FROM reviews r WHERE id=%s""",
                (rid,),
            ).fetchone()
            return [outcome, row["body"], row["rating"], row["total"]]

    with connect() as c:
        c.execute("UPDATE reviews SET body='并发验证' WHERE id=%s", (rid,))
    check(
        "先清空，原点赞语句等到放锁后拒绝，保留一星且零赞",
        race(clear, like),
        ["23514", None, 1, 0],
    )
    with connect() as c:
        c.execute("UPDATE reviews SET body='复原正文' WHERE id=%s", (rid,))
    check(
        "先点赞，原清空语句等到放锁后提交，保留一星且零赞",
        race(like, clear),
        ["提交", None, 1, 0],
    )


def check_snapshot_likes(connect, rid, voter):
    """Outside callers may keep an older snapshot longer than one HTTP request."""
    snapshot = """SELECT user_id, rating, body, revision, created_at, updated_at,
                  (SELECT count(*) FROM likes l WHERE l.review_id=r.id) AS n
                  FROM reviews r WHERE r.id=%s"""
    clear = ("UPDATE reviews SET body=NULL WHERE id=%s", (rid,))
    like = ("INSERT INTO likes VALUES (%s,%s)", (voter, rid))
    change_author = ("UPDATE reviews SET user_id=%s WHERE id=%s", (voter, rid))

    def read(conn):
        return conn.execute(snapshot, (rid,)).fetchone()

    def attempt(conn, stmt):
        try:
            conn.execute(*stmt)
            conn.commit()
            return "提交"
        except (errors.SerializationFailure, errors.CheckViolation) as exc:
            conn.rollback()
            return exc.sqlstate

    # Unlike a lock timeout, the original reader already has an older snapshot
    # when the other transaction finishes. Each test uses two real connections.
    for operation, stmt in (("清空正文", clear), ("把作者改成点赞者", change_author)):
        with connect() as setup:
            setup.execute("UPDATE reviews SET body='快照测试' WHERE id=%s", (rid,))
        with connect() as old, connect() as fresh:
            old.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            initial = read(old)
            fresh.execute(*like)
            fresh.commit()
            outcome = attempt(old, stmt)
            after = read(fresh)
            check(
                "旧快照先读，新事务点赞，再用旧快照"
                + operation
                + "；正文、作者、版本和时间不变",
                [initial["n"], outcome, after == {**initial, "n": 1}],
                [0, "40001", True],
            )
            fresh.execute(*stmt)
            actual = read(fresh)
            check(
                "用新事务" + operation + "，移除无效赞，内容版本只增加一次",
                [
                    actual["n"],
                    actual["revision"] - initial["revision"],
                    actual["body"] is None
                    if stmt == clear
                    else actual["user_id"] == voter,
                ],
                [0, 1, True],
            )
            if stmt == change_author:
                fresh.execute(
                    "UPDATE reviews SET user_id=%s WHERE id=%s",
                    (initial["user_id"], rid),
                )
    with connect() as old, connect() as fresh:
        old.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        before = read(old)
        fresh.execute(*clear)
        fresh.commit()
        check(
            "旧快照见到正文，清空已提交。旧事务点赞冲突，重新开始后只打星的评价不能获赞",
            [
                bool(before["body"]),
                attempt(old, like),
                attempt(fresh, like),
                read(fresh)["n"],
            ],
            [True, "40001", "23514", 0],
        )


def suite(connect):
    def read(stmt, *params):
        with connect() as c:
            return c.execute(stmt, params).fetchone()

    def scalar(stmt, *params):
        return next(iter(read(stmt, *params).values()))

    def rejected(statement, expected):
        try:
            with connect() as c:
                c.execute(statement)
        except IntegrityError as exc:
            check("直接执行 " + statement, exc.sqlstate, expected)
        else:
            raise AssertionError(statement)

    def lock_blocked(statement, *params):
        try:
            with connect() as c:
                c.execute("SET LOCAL lock_timeout='300ms'")
                c.execute(statement, params)
        except errors.LockNotAvailable as exc:
            return exc.sqlstate
        raise AssertionError("expected concurrent row lock")

    def post(client, path, **values):
        if path.endswith("/review") and "expected" not in values:
            form = review_form(client.get(path.removesuffix("/review")))
            values["expected"] = form["expected"]
        with client.session_transaction() as state:
            token = state["csrf"]
        return client.post(path, data=dict(csrf=token, **values)).status_code

    def html(client, path):
        response = client.get(path)
        if response.status_code != 200:
            raise AssertionError((path, response.status_code))
        return response.get_data(as_text=True)

    def stats(label, mean, votes, counts):
        response = a.get(stats_url)
        assert response.status_code == 200
        d = response.get_json()
        check(
            label,
            [
                round(d["mean"], 4) if d["mean"] is not None else None,
                d["votes"],
                [d[f"s{i}"] for i in range(1, 6)],
            ],
            [mean, votes, counts],
        )

    source = json.loads((db.ROOT / "data/movies.json").read_text(encoding="utf-8-sig"))
    check_sources(source)
    check_pipeline(source, check)
    with connect() as c:
        c.execute((db.ROOT / "schema.sql").read_text(encoding="utf-8-sig"))
        db.seed(c)
        # 模拟已有评价的旧库，验证回填及重复迁移不会重置首发时间。
        c.execute("DROP TRIGGER reviews_version ON reviews")
        c.execute("ALTER TABLE reviews DROP COLUMN revision")
        c.execute("ALTER TABLE reviews DROP COLUMN created_at")
        c.execute("DROP TRIGGER likes_validate ON likes")
        c.execute("DROP TRIGGER reviews_prune_likes ON reviews")
        c.execute("ALTER TABLE movies DROP CONSTRAINT movies_source_id_match")
        c.execute(
            "ALTER TABLE reviews DROP CONSTRAINT reviews_body_text, ADD CONSTRAINT reviews_body_check CHECK (btrim(body)<>'')"
        )
        c.execute("ALTER TABLE members DROP CONSTRAINT members_seed_prefix")
        c.execute(
            "CREATE INDEX reviews_user_recent ON reviews(user_id,updated_at DESC)"
        )
        check_failed_upgrade(c)
        db.migrate(c)
        check(
            "旧库补版本，24 条历史评价从第 1 版起计且安装版本触发器",
            c.execute("""SELECT count(*) FILTER (WHERE revision=1) AS v1,
                       EXISTS(SELECT FROM pg_trigger WHERE tgrelid='reviews'::regclass
                              AND tgname='reviews_version' AND tgenabled='O') AS enabled
                       FROM reviews""").fetchone(),
            {"v1": 24, "enabled": True},
        )
        check(
            "旧库升级补齐两个触发器与来源 URL 约束",
            c.execute("""SELECT
                  (SELECT count(*) FROM pg_trigger WHERE tgrelid IN ('likes'::regclass,'reviews'::regclass)
                   AND NOT tgisinternal AND tgname IN ('likes_validate','reviews_prune_likes')) AS triggers,
                  EXISTS(SELECT FROM pg_constraint WHERE conrelid='movies'::regclass AND
                         conname='movies_source_id_match') AS url_constraint""").fetchone(),
            {"triggers": 2, "url_constraint": True},
        )
        old_times = c.execute(
            "SELECT id,created_at,updated_at FROM reviews ORDER BY id"
        ).fetchall()
        c.execute(
            "UPDATE reviews SET updated_at=updated_at+interval '1 day' WHERE id=%s",
            (old_times[0]["id"],),
        )
        edited_times = c.execute(
            "SELECT id,created_at,updated_at FROM reviews ORDER BY id"
        ).fetchall()
        # 确认迁移只删除当前 schema 的旧索引，不沿 search_path 影响其他 schema。
        current_schema = c.execute("SELECT current_schema() AS name").fetchone()["name"]
        guard_schema = "guard_" + uuid.uuid4().hex
        c.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(guard_schema)))
        c.execute(
            sql.SQL("CREATE TABLE {}.sample (id integer)").format(
                sql.Identifier(guard_schema)
            )
        )
        c.execute(
            sql.SQL("CREATE INDEX reviews_user_recent ON {}.sample(id)").format(
                sql.Identifier(guard_schema)
            )
        )
        c.execute(
            sql.SQL("SET search_path TO {}, {}, public").format(
                sql.Identifier(current_schema), sql.Identifier(guard_schema)
            )
        )
        db.migrate(c)
        migrated_times = c.execute(
            "SELECT id,created_at,updated_at FROM reviews ORDER BY id"
        ).fetchall()
        check(
            "旧库回填、重复迁移保留首发时间，迁移不影响其他 schema 的同名索引",
            [
                all(r["created_at"] == r["updated_at"] for r in old_times),
                migrated_times == edited_times,
                c.execute(
                    "SELECT to_regclass(%s) AS t",
                    (guard_schema + ".reviews_user_recent",),
                ).fetchone()["t"]
                is not None,
            ],
            [True, True, True],
        )
        c.execute(
            sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(guard_schema))
        )
        c.execute(
            sql.SQL("SET search_path TO {}, public").format(
                sql.Identifier(current_schema)
            )
        )
        db.init(c)
    check(
        "连续导入两次，查询电影、短评和标签关联数",
        [
            scalar(f"SELECT count(*) FROM {table}")
            for table in ("movies", "reviews", "movie_tags")
        ],
        [
            len(source),
            sum(len(m["comments"]) for m in source),
            sum(len(m["tags"]) for m in source),
        ],
    )
    check(
        "按 1292052 查询片名",
        scalar("SELECT title FROM movies WHERE id=1292052"),
        "肖申克的救赎",
    )
    with connect() as c:
        for m in source:
            actual = c.execute(
                """SELECT title,year,director,summary,source_score,source_url
                FROM movies WHERE id=%s""",
                (m["id"],),
            ).fetchone()
            assert list(actual.values()) == [
                m["title"],
                m["year"],
                m["director"],
                m["summary"],
                Decimal(str(m["score"])),
                m["url"],
            ]
            tags = c.execute(
                """SELECT t.name FROM tags t JOIN movie_tags mt ON mt.tag_id=t.id
                WHERE mt.movie_id=%s ORDER BY t.name""",
                (m["id"],),
            ).fetchall()
            assert {row["name"] for row in tags} == set(m["tags"])
            for number, comment in enumerate(m["comments"], 1):
                row = c.execute(
                    """SELECT rating,body FROM reviews r JOIN members u ON u.id=r.user_id
                   WHERE r.movie_id=%s AND u.username=%s AND u.is_seed""",
                    (m["id"], f"seed_{m['id']}_{number}"),
                ).fetchone()
                assert row == {
                    "rating": comment["stars"],
                    "body": comment["text"].strip(),
                }
        check("12 部影片全部字段、标签和 24 条匿名样本逐条与 JSON 一致", True, True)
    saved_titles = {m["id"]: m["title"] for m in source}
    bad = deepcopy(source)
    bad[0]["title"] = "不得写入"
    bad[-1]["url"] = "https://movie.douban.com/subject/1/"
    with connect() as c:
        try:
            db.seed(c, bad)
        except ValueError:
            unchanged = {
                r["id"]: r["title"]
                for r in c.execute("SELECT id,title FROM movies").fetchall()
            }
            check(
                "导入前校验 ID 与 URL，整批数据不写入", unchanged == saved_titles, True
            )
        else:
            raise AssertionError("invalid import accepted")
    rejected(
        "UPDATE movies SET source_url='https://movie.douban.com/subject/1/' WHERE id=1292052",
        "23514",
    )
    bad = deepcopy(source)
    bad[0]["title"] = "事务内暂存的首片"
    bad[-1]["title"] = "导入故障"
    with connect() as c:
        c.execute("ALTER TABLE movies ADD CHECK (title <> '导入故障')")
    try:
        with connect() as c:
            db.seed(c, bad)
    except IntegrityError as exc:
        check(
            "最后一部电影触发约束，先前已执行的记录整体回滚",
            [
                exc.sqlstate,
                scalar("SELECT title FROM movies WHERE id=%s", bad[0]["id"]),
            ],
            ["23514", saved_titles[bad[0]["id"]]],
        )
    else:
        raise AssertionError("expected a failed import")
    doc = (db.ROOT / "docs/数据库设计.md").read_text(encoding="utf-8-sig")
    with connect() as c:
        statements = doc.split("```sql")[-1].split("```")[0].split(";")
        check(
            "顺序执行设计文档三条核验 SQL，记录行数",
            [len(c.execute(s).fetchall()) for s in statements if s.strip()],
            [len(source), 0, 0],
        )

    a, b = app.test_client(), app.test_client()

    def titles(url):
        return [
            e.get_text()
            for e in BeautifulSoup(html(a, url), "html.parser").select(".tile h2")
        ]

    check("访客检索 肖申克 + 犯罪", titles("/?q=肖申克&tag=犯罪"), ["肖申克的救赎"])
    check(
        "检索 肖申克 + 动画 及字面量 %",
        titles("/?q=肖申克&tag=动画") + titles("/?q=%25"),
        [],
    )
    check(
        "拒绝含 NUL 的检索参数",
        [a.get("/?q=%00").status_code, a.get("/?tag=%00").status_code],
        [400, 400],
    )
    check(
        "按剧情筛选，与 JSON 标签对照",
        sorted(titles("/?tag=剧情")),
        sorted(m["title"] for m in source if "剧情" in m["tags"]),
    )
    check("访客访问详情并统计样本评价", html(a, movie).count("样本短评"), 2)
    with app.test_request_context(movie):
        app.preprocess_request()
        with connect() as c:
            c.execute(
                "UPDATE reviews SET rating=1 WHERE movie_id=%s AND rating=5", (MID,)
            )
        original = app.dispatch_request()
    fresh = html(a, movie)
    check(
        "详情请求已开始，另一事务把五星改为一星，本次仍显示旧分与五星，刷新后同时更新",
        [
            "★ 4.50" in original,
            "★★★★★" in original,
            "★ 2.50" in fresh,
            "★★★★★" in fresh,
        ],
        [True, True, True, False],
    )
    with connect() as c:
        c.execute("UPDATE reviews SET rating=5 WHERE movie_id=%s AND rating=1", (MID,))
    check(
        "无令牌及未登录提交",
        [a.post(movie + "/mark").status_code, post(a, movie + "/mark", status="想看")],
        [400, 401],
    )
    account = {"username": "alice", "password": "test-only-2026", "nickname": "小雨"}
    check(
        "HEAD /register 与 /login 按读取处理，只返回响应头",
        [
            (res.status_code, len(res.data))
            for res in (a.head("/register"), a.head("/login"))
        ],
        [(200, 0), (200, 0)],
    )
    html(b, "/register")
    check(
        "注册 alice、重复注册、注册 bob",
        [
            post(a, "/register", **account),
            post(b, "/register", **account),
            post(
                b,
                "/register",
                username="bob",
                nickname="小满",
                password=account["password"],
            ),
        ],
        [303, 409, 303],
    )
    check(
        "核对密码哈希与输入不同",
        scalar("SELECT password_hash FROM members WHERE username='alice'")
        != account["password"],
        True,
    )
    check(
        "错误密码、正确登录 alice 和 bob",
        [
            post(a, "/login", username="alice", password="wrongpass"),
            post(a, "/login", **account),
            post(b, "/login", username="bob", password=account["password"]),
        ],
        [401, 303, 303],
    )
    aid, bid = [
        scalar("SELECT id FROM members WHERE username=%s", name)
        for name in ("alice", "bob")
    ]
    ua, ub = f"/user/{aid}", f"/user/{bid}"
    check(
        "alice 顺序标记想看、在看、看过",
        [post(a, movie + "/mark", status=s) for s in ("想看", "在看", "看过")],
        [303] * 3,
    )
    stats("初始均分、人数、1 至 5 星人数", 4.5, 2, [0, 0, 0, 1, 1])
    review = movie + "/review"
    check(
        "拒绝 6 星、小数和空评价",
        [post(a, review, rating=x) for x in ("6", "1.5", "")],
        [400] * 3,
    )
    check("alice 发表 3 星及短评", post(a, review, rating="3", body="隧道尽头"), 303)
    stats("新增 3 星后", 4.0, 3, [0, 0, 1, 1, 1])
    rid = scalar("SELECT id FROM reviews WHERE user_id=%s", aid)
    like = f"/review/{rid}/like"
    delete = f"/review/{rid}/delete"
    check(
        "bob 关注 alice，重复关注，关注自己",
        [post(b, path + "/follow", action="add") for path in [ua, ua, ub]],
        [303, 409, 400],
    )
    check(
        "查询关注、粉丝、动态",
        ["小雨" in html(b, ub), "小满" in html(a, ua), "隧道尽头" in html(b, "/feed")],
        [True] * 3,
    )
    check(
        "本人点赞、他人点赞、重复赞",
        [post(c, like, action="add") for c in (a, b, b)],
        [400, 303, 409],
    )
    rejected(f"INSERT INTO likes VALUES ({aid},{rid})", "23514")
    rejected(f"INSERT INTO likes VALUES ({bid},-1)", "23503")
    check(
        "未知点赞和关注指令不改变关系",
        [
            post(b, like, action="unknown"),
            post(b, ua + "/follow", action="other"),
            scalar("SELECT count(*) FROM likes"),
            scalar("SELECT count(*) FROM follows"),
        ],
        [400, 400, 1, 1],
    )
    check("刷新查看赞数", "取消有用 · 1" in html(b, movie), True)
    before_seed = read("SELECT * FROM reviews WHERE id=%s", rid)
    with connect() as c:
        db.init(c)
    check(
        "重复导入保留普通用户评价、点赞及观看状态",
        [
            read("SELECT * FROM reviews WHERE id=%s", rid) == before_seed,
            scalar(
                "SELECT count(*) FROM likes WHERE user_id=%s AND review_id=%s", bid, rid
            ),
            scalar(
                "SELECT status FROM marks WHERE user_id=%s AND movie_id=%s", aid, MID
            ),
        ],
        [True, 1, "看过"],
    )
    check(
        "取消赞、重新点赞",
        [post(b, like, action=x) for x in ("remove", "add")],
        [303] * 2,
    )
    owner_token = review_form(a.get(movie), delete=True)["expected"]
    check("知道当前版本也不能删除他人评价", post(b, delete, expected=owner_token), 404)
    rejected(
        f"INSERT INTO reviews(user_id,movie_id,rating) VALUES ({aid},{MID},4)", "23505"
    )
    rejected(f"UPDATE reviews SET rating=0 WHERE id={rid}", "23514")
    rejected(f"UPDATE reviews SET body=E'\\t\\n　' WHERE id={rid}", "23514")
    rejected(
        "INSERT INTO members(username,nickname,password_hash) VALUES ('seed_new','样本冒名','x')",
        "23514",
    )
    rejected("UPDATE movies SET title='　' WHERE id=1292052", "23514")
    rejected("INSERT INTO tags(name) VALUES (E'\\r\\n')", "23514")
    rejected(f"INSERT INTO likes VALUES ({bid},{rid})", "23505")
    rejected(f"INSERT INTO follows VALUES ({bid},{aid})", "23505")
    rejected(f"INSERT INTO follows VALUES ({bid},{bid})", "23514")
    rejected(f"INSERT INTO marks VALUES ({aid},-1,'想看')", "23503")
    check("alice 改为 1 星并修改文字", post(a, review, rating="1", body="图书馆"), 303)
    stats("更新后，仍只有三票", 3.3333, 3, [1, 0, 0, 1, 1])
    check("编辑后动态更新", "图书馆" in html(b, "/feed"), True)
    check("榜单次序与独立聚合查询一致", titles("/ranking"), ranked(connect))
    other = next(m["id"] for m in source if m["id"] != MID)
    later_review = f"/movie/{other}/review"
    check(
        "alice 首次发表另一部电影的评价",
        post(a, later_review, rating="4", body="较新发表"),
        303,
    )
    later_rid = scalar(
        "SELECT id FROM reviews WHERE user_id=%s AND movie_id=%s", aid, other
    )
    with connect() as c:
        # 固定两条记录的首发时间，避免机器速度影响排序断言。
        c.execute(
            "UPDATE reviews SET created_at='2020-01-01 UTC',updated_at='2020-01-01 UTC' WHERE id=%s",
            (rid,),
        )
        c.execute(
            "UPDATE reviews SET created_at='2020-01-02 UTC',updated_at='2020-01-02 UTC' WHERE id=%s",
            (later_rid,),
        )

    def feed_bodies():
        return [
            p.get_text()
            for p in BeautifulSoup(html(b, "/feed"), "html.parser").select(
                "article p.text"
            )
        ]

    check("动态按首次发表时间排序", feed_bodies(), ["较新发表", "图书馆"])
    before = read("SELECT created_at,updated_at FROM reviews WHERE id=%s", rid)
    post(a, review, rating="1", body="旧评价编辑后")
    after = read("SELECT created_at,updated_at FROM reviews WHERE id=%s", rid)
    check(
        "编辑旧评价保留首发时间，只推进更新时间",
        [
            after["created_at"] == before["created_at"],
            after["updated_at"] > before["updated_at"],
        ],
        [True, True],
    )
    check(
        "编辑旧评价不顶到动态首位，最新正文可见",
        feed_bodies(),
        ["较新发表", "旧评价编辑后"],
    )
    published = read("SELECT created_at,updated_at FROM reviews WHERE id=%s", later_rid)
    check(
        "编辑后的旧评价更新时间晚于新评价",
        after["updated_at"] > published["updated_at"],
        True,
    )
    with connect() as c:
        c.execute(
            "UPDATE reviews SET created_at='2020-01-01 UTC' WHERE id=%s", (later_rid,)
        )
    check(
        "同一首发时间按评价编号降序稳定排列",
        feed_bodies(),
        ["较新发表", "旧评价编辑后"],
    )
    post(
        a,
        f"/review/{later_rid}/delete",
        expected=review_form(a.get(f"/movie/{other}"), delete=True)["expected"],
    )
    with connect() as c:
        cid = c.execute(
            "INSERT INTO members(username,nickname,password_hash) VALUES ('carol','第三位测试用户','test-only-hash') RETURNING id"
        ).fetchone()["id"]
    with connect() as c:
        c.execute("UPDATE reviews SET body=NULL WHERE id=%s", (rid,))
        check(
            "会话一清空正文未提交，会话二尝试点赞须等待",
            lock_blocked("INSERT INTO likes VALUES (%s,%s)", cid, rid),
            "55P03",
        )
    check(
        "直接 SQL 清空短评，触发器删赞且保留 1 星",
        [
            scalar("SELECT count(*) FROM likes"),
            scalar("SELECT rating FROM reviews WHERE id=%s", rid),
        ],
        [0, 1],
    )
    rejected(f"INSERT INTO likes VALUES ({bid},{rid})", "23514")
    with connect() as c:
        c.execute("UPDATE reviews SET body='恢复文字' WHERE id=%s", (rid,))
    with connect() as c:
        c.execute("INSERT INTO likes VALUES (%s,%s)", (bid, rid))
        check(
            "会话一添加点赞未提交，会话二尝试清空正文须等待",
            lock_blocked("UPDATE reviews SET body=NULL WHERE id=%s", rid),
            "55P03",
        )
    post(a, review, rating="1")
    check(
        "只打星，清除旧赞，禁止给空正文点赞",
        [scalar("SELECT count(*) FROM likes"), post(b, like, action="add")],
        [0, 400],
    )
    check_concurrent_likes(connect, rid, bid)
    check_snapshot_likes(connect, rid, bid)
    post(a, review, body="只写文字")
    stats("撤回星级但保留文字", 4.5, 2, [0, 0, 0, 1, 1])
    post(a, review, rating="2", body="告别")
    post(b, like, action="add")
    check(
        "删除评价、级联删赞、保留标记、动态消失",
        [
            post(
                a, delete, expected=review_form(a.get(movie), delete=True)["expected"]
            ),
            scalar("SELECT count(*) FROM likes"),
            "看过" in html(a, ua),
            "告别" in html(b, "/feed"),
        ],
        [303, 0, True, False],
    )
    stats("删除后均分复原", 4.5, 2, [0, 0, 0, 1, 1])
    check(
        "取消关注并查询关系表",
        [
            post(b, ua + "/follow", action="remove"),
            scalar("SELECT count(*) FROM follows"),
        ],
        [303, 0],
    )
    check(
        "alice 创建周末片单",
        post(a, "/lists", name="周末", description="两部好片"),
        303,
    )
    pid = scalar("SELECT id FROM playlists")
    path = f"/lists/{pid}"
    item = "/lists/items"
    other = next(m["id"] for m in source if m["id"] != MID)
    check(
        "添加两部作品并更新第一部推荐语",
        [
            post(a, item, pid=pid, mid=i, note=n)
            for i, n in [(MID, "好看"), (other, "第二部"), (MID, "关于希望")]
        ],
        [303] * 3,
    )
    check(
        "bob 查看社区、片单和推荐语",
        [
            "周末" in html(b, "/community"),
            "关于希望" in html(b, path),
            scalar("SELECT count(*) FROM playlist_items"),
        ],
        [True, True, 2],
    )
    check(
        "bob 越权移除和删除",
        [post(b, item, pid=pid, mid=MID, action="remove"), post(b, path + "/delete")],
        [404, 404],
    )
    check(
        "未知片单操作指令不会修改已有推荐语",
        [
            post(a, item, pid=pid, mid=MID, action="other", note="不得写入"),
            scalar(
                "SELECT note FROM playlist_items WHERE playlist_id=%s AND movie_id=%s",
                pid,
                MID,
            ),
        ],
        [400, "关于希望"],
    )
    max_id = 2**63 - 1
    with connect() as c:
        c.execute(
            """INSERT INTO movies VALUES
            (%s,'编号边界',2020,'导演','简介',8.5,%s)""",
            (max_id, f"https://movie.douban.com/subject/{max_id}/"),
        )
    check(
        "片单可加入和移除 bigint 上界电影，拒绝越界、零和非数字编号",
        [
            post(a, item, pid=pid, mid=max_id),
            post(a, item, pid=pid, mid=max_id, action="remove"),
            post(a, item, pid=pid, mid=max_id + 1),
            post(a, item, pid=0, mid=MID),
            post(a, item, pid=pid, mid="1a"),
            a.get(f"/movie/{max_id + 1}").status_code,
        ],
        [303, 303, 400, 400, 400, 404],
    )
    with connect() as c:
        c.execute("DELETE FROM movies WHERE id=%s", (max_id,))
    check(
        "所有者移除作品并删除片单，核验级联",
        [
            post(a, item, pid=pid, mid=MID, action="remove"),
            scalar("SELECT count(*) FROM playlist_items"),
            post(a, path + "/delete"),
            scalar("SELECT count(*) FROM playlist_items"),
        ],
        [303, 1, 303, 0],
    )
    check_edits(connect, a, b, aid, bid, MID, check)
    check(
        "退出后查看动态", [post(a, "/logout"), a.get("/feed").status_code], [303, 401]
    )
    with connect() as c:
        c.execute("DELETE FROM reviews WHERE movie_id=%s", (MID,))
    stats("无票时接口 mean 原值为 null、票数和五档计数全为零", None, 0, [0] * 5)
    with connect() as c:
        text_id = c.execute(
            """INSERT INTO reviews(user_id,movie_id,body)
            VALUES (%s,%s,'只有短评') RETURNING id""",
            (aid, MID),
        ).fetchone()["id"]
        c.execute(
            "INSERT INTO likes VALUES (%s,%s),(%s,%s)", (bid, text_id, cid, text_id)
        )
    stats("只有一条纯文字短评及两赞，仍无票", None, 0, [0] * 5)
    detail = BeautifulSoup(html(a, movie), "html.parser")
    check(
        "零票作品排榜末，详情显示暂无、五档零票，纯文字与两赞可见",
        [
            titles("/ranking")[-1],
            detail.select_one("section h2 strong").get_text(),
            [bar["value"] for bar in detail.select("progress")],
            "只有短评" in detail.get_text(),
            "有用 · 2" in detail.get_text(),
        ],
        ["肖申克的救赎", "★ 暂无", ["0"] * 5, True, True],
    )
    with connect() as c:
        c.execute(
            """WITH voters AS (
            INSERT INTO members(username,nickname,password_hash)
            SELECT 'voter_'||i, '影迷'||i, 'test-only-hash' FROM generate_series(1,8) AS i
            RETURNING id,username)
            INSERT INTO reviews(user_id,movie_id,rating,body)
            SELECT id,%s,CASE WHEN username='voter_1' THEN 5 ELSE 4 END,'边界样例' FROM voters""",
            (MID,),
        )
        rated_id = c.execute(
            "SELECT id FROM reviews WHERE movie_id=%s AND rating=5", (MID,)
        ).fetchone()["id"]
        c.execute(
            "INSERT INTO likes VALUES (%s,%s),(%s,%s)", (bid, rated_id, cid, rated_id)
        )
    stats(
        "两个标签、多赞和纯文字共存，7 个四星与 1 个五星仍是 8 票",
        4.125,
        8,
        [0, 0, 0, 7, 1],
    )
    check(
        "33÷8 的展示值按 PostgreSQL 四舍五入，详情、列表和榜单一致",
        [
            "★ 4.13" in html(a, path)
            for path in (movie, "/?q=肖申克", "/ranking?q=肖申克")
        ],
        [True] * 3,
    )


def ranked(connect):
    with connect() as c:
        rows = c.execute("""SELECT title FROM movies m LEFT JOIN reviews r ON r.movie_id=m.id
                        GROUP BY m.id ORDER BY avg(r.rating) DESC NULLS LAST,count(r.rating) DESC,m.id""")
        return [r["title"] for r in rows]


def main():
    name = "test_" + uuid.uuid4().hex
    real = db.connect
    with real() as c:
        c.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(name)))

    def isolated():
        c = real()
        c.execute(sql.SQL("SET search_path TO {}, public").format(sql.Identifier(name)))
        c.commit()
        return c

    app.testing = True
    try:
        with patch.object(db, "connect", isolated):
            suite(isolated)
    finally:
        with real() as c:
            c.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(name)))
    print(len(checks), "PASS")
    if __import__("sys").argv[1:] == ["--report"]:
        import platform
        from datetime import datetime, timezone

        with real() as c:
            pg = c.execute("SHOW server_version").fetchone()["server_version"]
        lines = [
            "# 集成测试记录",
            "",
            f"{datetime.now(timezone.utc).date()} · Python {platform.python_version()} · PostgreSQL {pg} · 共 {len(checks)} 项通过。",
            "",
            "在项目目录运行 `python test_app.py --report` 可重建本文件。脚本创建随机 schema，真实执行 schema.sql，先连续导入两次，产生普通用户记录后再导入。使用 Flask 测试客户端维持两份独立会话，按表格顺序执行，结束后移除该测试 schema。用例源码见 [test_app.py](../test_app.py)。",
            "",
            "评分结果依次记录接口均分、人数和从一星到五星的人数数组。有数值时均分比较保留四位小数，JSON null 直接解析为 None，不根据票数替换均分。原第 44 项存在测试盲点，本轮修正并复测。涉及电影的写操作默认使用 1292052。alice 昵称小雨，bob 昵称小满，测试口令均为 `test-only-2026`。直接 SQL 使用本次运行分配的 ID。",
            "",
            "HTTP 303 表示写入后跳转，400 表示参数或约束错误，401 表示认证失败，404 表示目标不可用，409 表示唯一性或版本冲突。SQLSTATE 23505、23514、23503 分别表示唯一、检查、外键约束拒绝，55P03 表示锁等待超时，40001 表示旧快照写入失败、需要回滚后开启新事务。阻塞用例用 pg_blocking_pids 确认阻塞者后放锁。多页面测试从实际 HTML 表单读取版本和草稿，见 [check_edits.py](../check_edits.py)。另有 [离线解析与来源检查](../check_sources.py)。末段用例在隔离区生成边界样本。",
            "",
            "| # | 步骤及输入 | 预期 | 实际 | 结果 |",
            "|---|---|---|---|---|",
        ]
        lines += [
            f"| {i} | {step} | {expected} | {actual} | 通过 |"
            for i, (step, expected, actual) in enumerate(checks, 1)
        ]
        (db.ROOT / "docs/测试记录.md").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
