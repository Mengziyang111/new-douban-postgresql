"""Integration checks for editing the same review from multiple real Flask forms."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from bs4 import BeautifulSoup
from psycopg import errors

import db


def review_form(response, *, delete=False):
    """Read the actual signed-in HTML, including the version shown on that page."""
    html = BeautifulSoup(response.data, "html.parser", from_encoding="utf-8")
    form = html.select_one("form.review-delete" if delete else "form.review-editor")
    if form is None:
        raise AssertionError(f"未找到评价表单，HTTP {response.status_code}")
    fields = {f["name"]: f["value"] for f in form.select('input[type="hidden"]')}
    if not delete:
        selected = form.select_one("select option[selected]") or form.select_one(
            "option"
        )
        fields.update(
            rating=selected["value"], body=form.select_one("textarea").get_text()
        )
    return fields


def check_edits(connect, owner, other, aid, bid, mid, check):
    page = f"/movie/{mid}"
    save = page + "/review"
    stats = f"/api/movies/{mid}/stats"

    def snapshot():
        with connect() as conn:
            return conn.execute(
                """SELECT r.id, r.rating, r.body, r.revision, r.created_at, r.updated_at,
                          (SELECT count(*) FROM likes WHERE review_id=r.id) AS likes
                   FROM reviews r WHERE user_id=%s AND movie_id=%s""",
                (aid, mid),
            ).fetchone()

    def submit(form, **changes):
        return owner.post(save, data={**form, **changes})

    first, second = [review_form(owner.get(page)) for _ in range(2)]
    check(
        "未发表时两张页面都只允许新建",
        [first["expected"], second["expected"]],
        ["new", "new"],
    )
    create = submit(first, rating="3", body="旧稿")
    duplicate = submit(second, rating="1", body="后一页")
    v1 = snapshot()
    check(
        "两张空白表单先后发表，后提交者保留草稿，原票仍是 3 星",
        [
            create.status_code,
            duplicate.status_code,
            review_form(duplicate)["body"],
            v1["rating"],
            v1["revision"],
        ],
        [303, 409, "后一页", 3, 1],
    )
    rid = v1["id"]
    remove = f"/review/{rid}/delete"
    a, b = [review_form(owner.get(page)) for _ in range(2)]
    delete_v1 = review_form(owner.get(page), delete=True)
    check(
        "正文和星级都未改变，保存不刷新版本和时间",
        [submit(a).status_code, snapshot() == v1],
        [303, True],
    )
    with connect() as conn:
        conn.execute("INSERT INTO likes VALUES (%s,%s)", (bid, rid))
    check("甲页从三星改到五星", submit(a, rating="5").status_code, 303)
    v2 = snapshot()
    expected_stats = owner.get(stats).get_json()
    text = "乙页的草稿 <雨夜> & 归家"
    conflict = submit(b, body=text)
    draft = review_form(conflict)
    rendered = BeautifulSoup(conflict.data, "html.parser", from_encoding="utf-8")
    latest = rendered.select_one(".latest").get_text()
    check(
        "乙旧页提交 3 星新正文，409 同时显示最新 5 星、原正文和可编辑草稿",
        [
            conflict.status_code,
            "5 星" in latest,
            "旧稿" in latest,
            draft["rating"],
            draft["body"] == text,
            draft["expected"] == f"{rid}:2",
            conflict.headers.get("Cache-Control"),
        ],
        [409, True, True, "3", True, True, "no-store"],
    )
    stale_delete = owner.post(remove, data=delete_v1)
    clear = submit(b, body="")
    check(
        "旧页清空、旧页删除都被拒绝，确认删除针对新版本，原票和 1 赞不变",
        [
            clear.status_code,
            stale_delete.status_code,
            review_form(stale_delete, delete=True)["expected"] == draft["expected"],
            snapshot() == v2,
            v2["likes"],
            owner.get(stats).get_json() == expected_stats,
        ],
        [409, 409, True, True, 1, True],
    )
    with connect() as conn:
        conn.execute("UPDATE reviews SET body='第三次改动' WHERE id=%s", (rid,))
    stale_again = submit(draft)
    latest_draft = review_form(stale_again)
    check(
        "确认前直接 SQL 再改正文，原确认页再次冲突且不丢草稿",
        [
            stale_again.status_code,
            "第三次改动" in stale_again.get_data(as_text=True),
            latest_draft["body"] == text,
            latest_draft["expected"] == f"{rid}:3",
            snapshot()["revision"],
        ],
        [409, True, True, True, 3],
    )
    accepted = submit(latest_draft, rating="5")
    now = snapshot()
    check(
        "核对后沿用 5 星、采用草稿正文，仍为同一票、原首发时间和原点赞",
        [
            accepted.status_code,
            now["id"] == rid,
            now["revision"],
            now["rating"],
            now["body"] == text,
            now["created_at"] == v1["created_at"],
            now["likes"],
            owner.get(stats).get_json() == expected_stats,
        ],
        [303, True, 4, 5, True, True, 1, True],
    )

    valid = review_form(owner.get(page))
    without = {k: v for k, v in valid.items() if k != "expected"}
    check(
        "缺失、零值、半截、重复或越界版本都不能退回无条件写入",
        [submit(without, body="不应保存").status_code]
        + [
            submit(valid, expected=x, body="不应保存").status_code
            for x in (
                "0:1",
                "1:",
                "-2:1",
                ["new", valid["expected"]],
                f"{rid}:{2**63}",
                f"{2**63}:1",
            )
        ]
        + [snapshot() == now],
        [400] * 7 + [True],
    )
    with other.session_transaction() as session:
        token = session["csrf"]
    blocked = other.post(save, data={**valid, "csrf": token, "body": "不应覆盖"})
    check(
        "其他账号携带正确编号和版本也不能编辑，冲突页不带出原作者的私人表单",
        [blocked.status_code, snapshot() == now, review_form(blocked)["expected"]],
        [409, True, "new"],
    )
    try:
        with connect() as conn:
            conn.execute("UPDATE reviews SET revision=1 WHERE id=%s", (rid,))
    except errors.CheckViolation as exc:
        check(
            "直接 SQL 强制回退版本被拒，评价原值不变",
            [exc.sqlstate, snapshot() == now],
            ["23514", True],
        )
    else:
        raise AssertionError("数据库允许直接回退版本")
    with connect() as conn:
        seed_query = """SELECT r.id, r.revision, r.updated_at FROM reviews r JOIN members m
                      ON m.id=r.user_id WHERE m.is_seed ORDER BY r.id"""
        before = conn.execute(seed_query).fetchall()
        db.init(conn)
        after = conn.execute(seed_query).fetchall()
    check(
        "重跑初始化，24 条样本的版本和修改时间不变，普通评价仍为第 4 版并保留赞",
        [len(before), before == after, snapshot() == now],
        [24, True, True],
    )

    fresh = review_form(owner.get(page), delete=True)
    removed = owner.post(remove, data=fresh)
    ghost = submit(valid)
    resubmit = review_form(ghost)
    check(
        "删除后旧编辑页不能自动复活，草稿仍在并提供明确重发选项",
        [
            removed.status_code,
            ghost.status_code,
            snapshot() is None,
            resubmit["expected"],
            resubmit["body"] == text,
            "确认重新发表" in ghost.get_data(as_text=True),
        ],
        [303, 409, True, "new", True, True],
    )
    recreated = submit(resubmit)
    new = snapshot()
    check(
        "明确重发从 1 版起计，旧 1 版不能覆盖或删掉新行，原来的赞不复活",
        [
            recreated.status_code,
            new["id"] != rid,
            new["revision"],
            new["likes"],
            submit(a).status_code,
            owner.post(remove, data=delete_v1).status_code,
            snapshot() == new,
        ],
        [303, True, 1, 0, 409, 404, True],
    )

    # 两个独立客户端持有同一份已登录会话，各自从页面读出版本再同时提交。
    peer = owner.application.test_client()
    with owner.session_transaction() as session:
        signed_in = dict(session)
    with peer.session_transaction() as session:
        session.update(signed_in)
    peers = (owner, peer)
    forms = [review_form(c.get(page)) for c in peers]
    drafts = ("并行草稿甲", "并行草稿乙")
    start = Barrier(2, timeout=10)

    def send(i):
        start.wait()
        return peers[i].post(save, data={**forms[i], "body": drafts[i]})

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, range(2)))
    codes = [r.status_code for r in results]
    check("同一版两条请求并行提交，恰好一次成功、一次冲突", sorted(codes), [303, 409])
    winner = codes.index(303)
    loser = 1 - winner
    saved = snapshot()
    check(
        "并行写入只加一版，胜者进入数据库，另一份正文留在冲突页",
        [
            saved["revision"],
            saved["body"] == drafts[winner],
            review_form(results[loser])["body"] == drafts[loser],
        ],
        [2, True, True],
    )
    new_delete = f"/review/{new['id']}/delete"
    stale = owner.post(
        new_delete, data={"expected": forms[0]["expected"], "csrf": forms[0]["csrf"]}
    )
    final = owner.post(new_delete, data=review_form(stale, delete=True))
    check(
        "核对新版本后明确删除，电影恢复为样本两票",
        [
            stale.status_code,
            final.status_code,
            snapshot() is None,
            owner.get(stats).get_json()["votes"],
        ],
        [409, 303, True, 2],
    )
