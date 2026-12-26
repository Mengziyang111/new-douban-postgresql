"""新豆瓣 · local Flask application."""

import os
import re
import secrets

import psycopg
from flask import (
    Flask,
    abort,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

import db

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_SAMESITE="Lax",
    MAX_CONTENT_LENGTH=65536,
)


def query(statement, *params):
    return g.conn.execute(statement, params)


def one(statement, *params):
    return query(statement, *params).fetchone()


def required(statement, *params):
    return one(statement, *params) or abort(404, "记录不存在或已删除")


def field(key, limit, optional=False):
    value = request.form.get(key, "").strip()
    if len(value) > limit or (not optional and not value) or "\0" in value:
        abort(400, f"请检查 {key} 字段，长度上限为 {limit}")
    return value


def action(default=None):
    value = request.form.get("action", default)
    if value not in ("add", "remove"):
        abort(400, "不支持的操作类型")
    return value


def positive_id(key):
    value = field(key, 19)
    if not re.fullmatch("[0-9]+", value) or not 0 < int(value) < 2**63:
        abort(400, "编号无效")
    return int(value)


@app.before_request
def prepare():
    if request.endpoint == "static":
        return
    if any(value >= 2**63 for value in (request.view_args or {}).values()):
        abort(404, "记录不存在")
    if request.method == "POST":
        token = session.get("csrf")
        if not token or request.form.get("csrf") != token:
            abort(400, "表单已过期，请刷新页面后重试")
        if "uid" not in session and request.endpoint not in ("login", "register"):
            abort(401, "请先登录")
    session.setdefault("csrf", secrets.token_hex(24))
    g.conn = db.connect()
    if request.method in ("GET", "HEAD"):
        # 详情页的分布与短评来自多条查询，在同一个只读快照中渲染。
        g.conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        g.conn.read_only = True
    else:
        g.conn.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
    g.uid = session.get("uid")
    g.me = one("SELECT id,nickname FROM members WHERE id=%s AND NOT is_seed", g.uid)
    if g.uid and not g.me:
        session.clear()
        abort(401, "请重新登录")


@app.teardown_request
def close_connection(_error):
    if "conn" in g:
        g.conn.close()  # 未显式提交的事务（包括异常路径）自动回滚


def done(endpoint, **values):
    g.conn.commit()
    return redirect(url_for(endpoint, **values), code=303)


@app.errorhandler(psycopg.IntegrityError)
def conflict(error):
    g.conn.rollback()
    if isinstance(error, psycopg.errors.UniqueViolation):
        return render_template(
            "error.html", message="记录已存在，请勿重复提交或使用相同的名称"
        ), 409
    return render_template(
        "error.html", message="关联记录不存在或输入超出允许范围"
    ), 400


@app.errorhandler(HTTPException)
def invalid(error):
    return render_template("error.html", message=error.description), error.code


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method != "POST":
        return render_template("account.html", registering=True)
    user = field("username", 32).lower()
    nick = field("nickname", 40)
    password = request.form.get("password", "")
    if not re.fullmatch("[a-z0-9_]{3,32}", user) or user.startswith("seed_"):
        abort(400, "用户名需为 3 至 32 位英文、数字或下划线，seed_ 前缀保留")
    if not 8 <= len(password) <= 128:
        abort(400, "密码需为 8 至 128 位")
    query(
        "INSERT INTO members(username,nickname,password_hash) VALUES (%s,%s,%s)",
        user,
        nick,
        generate_password_hash(password),
    )
    return done("login")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method != "POST":
        return render_template("account.html", registering=False)
    member = one(
        "SELECT id,password_hash FROM members WHERE username=%s AND NOT is_seed",
        field("username", 32).lower(),
    )
    if not member or not check_password_hash(
        member["password_hash"], request.form.get("password", "")
    ):
        abort(401, "用户名或密码错误")
    session.clear()
    session.update(uid=member["id"], csrf=secrets.token_hex(24))
    return done("home")


@app.post("/logout")
def logout():
    session.clear()
    return done("home")


CATALOG = """
SELECT m.*,s.*,round(s.mean, 2) AS display_mean,
       array(SELECT name FROM tags t JOIN movie_tags mt ON t.id=mt.tag_id
                    WHERE mt.movie_id=m.id ORDER BY name) AS tags
FROM movies m JOIN movie_stats s ON s.movie_id=m.id
"""


@app.get("/ranking")
@app.get("/")
def home():
    keyword = request.args.get("q", "").strip()[:200]
    tag = request.args.get("tag", "").strip()[:40]
    if "\0" in keyword or "\0" in tag:
        abort(400, "搜索条件包含无效字符")
    rank = request.path == "/ranking"
    pattern = "%" + re.sub(r"([!%_])", r"!\1", keyword) + "%"
    order = "s.mean DESC NULLS LAST,s.votes DESC,m.id" if rank else "year DESC,m.id"
    movies = query(
        CATALOG
        + """
        WHERE m.title ILIKE %s ESCAPE '!' AND (%s='' OR EXISTS (
            SELECT 1 FROM movie_tags mt JOIN tags t ON mt.tag_id=t.id
            WHERE mt.movie_id=m.id AND t.name=%s)) ORDER BY """
        + order,
        pattern,
        tag,
        tag,
    ).fetchall()
    tags = query(
        "SELECT name FROM tags WHERE EXISTS (SELECT FROM movie_tags WHERE tag_id=tags.id) ORDER BY name"
    ).fetchall()
    return render_template(
        "index.html", movies=movies, tags=tags, rank=rank, q=keyword, tag=tag
    )


REVIEWS = """
SELECT r.*,u.nickname,u.is_seed,m.title,
       (SELECT count(*) FROM likes l WHERE l.review_id=r.id) AS useful,
       EXISTS(SELECT FROM likes l WHERE l.review_id=r.id AND l.user_id=%s) AS liked
FROM reviews r JOIN members u ON u.id=r.user_id JOIN movies m ON m.id=r.movie_id
"""
RECENT = " ORDER BY r.updated_at DESC,r.id DESC"
PUBLISHED = " ORDER BY r.created_at DESC,r.id DESC"


def playlists(uid):
    return query(
        "SELECT * FROM playlists WHERE user_id=%s ORDER BY created_at DESC", uid
    ).fetchall()


@app.get("/movie/<int:mid>")
def movie(mid):
    info = required(CATALOG + " WHERE m.id=%s", mid)
    reviews = query(REVIEWS + " WHERE r.movie_id=%s" + RECENT, g.uid, mid).fetchall()
    mine = next((r for r in reviews if r["user_id"] == g.uid), {})
    mark = one("SELECT status FROM marks WHERE movie_id=%s AND user_id=%s", mid, g.uid)
    return render_template(
        "movie.html",
        m=info,
        reviews=reviews,
        mine=mine,
        mark=mark,
        lists=playlists(g.uid),
    )


@app.get("/api/movies/<int:mid>/stats")
def stats(mid):
    result = required("SELECT * FROM movie_stats WHERE movie_id=%s", mid)
    if result["mean"] is not None:
        result["mean"] = float(result["mean"])
    return jsonify(result)


@app.post("/movie/<int:mid>/mark")
def mark(mid):
    status = field("status", 2, True)
    if status:
        query(
            """INSERT INTO marks(user_id,movie_id,status) VALUES (%s,%s,%s)
                 ON CONFLICT(user_id,movie_id) DO UPDATE SET status=excluded.status,updated_at=now()""",
            g.uid,
            mid,
            status,
        )
    else:
        query("DELETE FROM marks WHERE user_id=%s AND movie_id=%s", g.uid, mid)
    return done("movie", mid=mid)


def expected_review():
    """new 仅允许新建，已有评价必须同时匹配原行和版本。"""
    values = request.form.getlist("expected")
    if values == ["new"]:
        return None
    if len(values) == 1 and re.fullmatch(
        r"[1-9][0-9]{0,18}:[1-9][0-9]{0,18}", values[0]
    ):
        rid, revision = map(int, values[0].split(":"))
        if max(rid, revision) < 2**63:
            return rid, revision
    abort(400, "评价版本缺失或无效，请重新打开影片页面")


def review_conflict(current, draft=None):
    # 不持锁等待人确认。下一次提交还要重新核对屏幕上显示的版本。
    return (
        render_template("review_conflict.html", current=current, draft=draft),
        409,
        {"Cache-Control": "no-store"},
    )


@app.post("/movie/<int:mid>/review")
def review(mid):
    value = field("rating", 1, True)
    body = field("body", 500, True) or None
    if (value and value not in "12345") or not (body or value):
        abort(400, "请选择 1 至 5 星或输入短评")
    rating = int(value) if value else None
    expected = expected_review()
    if expected is None:
        row = one(
            """INSERT INTO reviews(user_id,movie_id,rating,body) VALUES (%s,%s,%s,%s)
               ON CONFLICT(user_id,movie_id) DO NOTHING RETURNING id""",
            g.uid,
            mid,
            rating,
            body,
        )
    else:
        row = one(
            """UPDATE reviews SET rating=%s,body=%s
               WHERE user_id=%s AND movie_id=%s AND id=%s AND revision=%s
               RETURNING id""",
            rating,
            body,
            g.uid,
            mid,
            *expected,
        )
    if not row:
        current = required(
            """SELECT m.id AS movie_id,m.title,r.id,r.revision,r.rating,r.body
               FROM movies m LEFT JOIN reviews r ON r.movie_id=m.id AND r.user_id=%s
               WHERE m.id=%s""",
            g.uid,
            mid,
        )
        return review_conflict(current, {"rating": rating, "body": body})
    return done("movie", mid=mid)


@app.post("/review/<int:rid>/delete")
def delete_review(rid):
    expected = expected_review()
    if expected is None or expected[0] != rid:
        abort(400, "待删除的评价与表单不一致，请刷新后重试")
    row = one(
        """DELETE FROM reviews WHERE id=%s AND user_id=%s AND revision=%s
           RETURNING movie_id""",
        rid,
        g.uid,
        expected[1],
    )
    if not row:
        # 原行不存在或无权管理时返回 404，不能把删除操作转到重发的新行上。
        current = required(
            """SELECT r.movie_id,m.title,r.id,r.revision,r.rating,r.body
               FROM reviews r JOIN movies m ON m.id=r.movie_id
               WHERE r.id=%s AND r.user_id=%s""",
            rid,
            g.uid,
        )
        return review_conflict(current)
    return done("movie", mid=row["movie_id"])


@app.post("/review/<int:rid>/like")
def like(rid):
    operation = action()
    row = required("SELECT * FROM reviews WHERE id=%s FOR UPDATE", rid)
    if row["user_id"] == g.uid or not row["body"]:
        abort(400, "只能给他人的文字短评点赞")
    if operation == "remove":
        query("DELETE FROM likes WHERE review_id=%s AND user_id=%s", rid, g.uid)
    else:
        query("INSERT INTO likes VALUES (%s,%s)", g.uid, rid)
    return done("movie", mid=row["movie_id"])


@app.get("/user/<int:uid>")
def profile(uid):
    user = required(
        "SELECT id,nickname,username,created_at,is_seed FROM members WHERE id=%s", uid
    )
    following = query(
        """SELECT u.id,u.nickname FROM follows f JOIN members u ON u.id=f.target_id
                         WHERE follower_id=%s ORDER BY u.id""",
        uid,
    ).fetchall()
    fans = query(
        """SELECT u.id,u.nickname FROM follows f JOIN members u ON u.id=f.follower_id
                    WHERE target_id=%s ORDER BY u.id""",
        uid,
    ).fetchall()
    marks = query(
        """SELECT m.id,m.title,a.status FROM marks a JOIN movies m ON m.id=a.movie_id
                     WHERE user_id=%s ORDER BY a.updated_at DESC""",
        uid,
    ).fetchall()
    reviews = query(REVIEWS + " WHERE r.user_id=%s" + RECENT, g.uid, uid).fetchall()
    return render_template(
        "profile.html",
        user=user,
        marks=marks,
        reviews=reviews,
        lists=playlists(uid),
        following=following,
        fans=fans,
        followed=any(f["id"] == g.uid for f in fans),
    )


@app.post("/user/<int:uid>/follow")
def follow(uid):
    if action() == "remove":
        query("DELETE FROM follows WHERE follower_id=%s AND target_id=%s", g.uid, uid)
    else:
        query("INSERT INTO follows VALUES (%s,%s)", g.uid, uid)
    return done("profile", uid=uid)


@app.get("/feed")
def feed():
    if not g.me:
        abort(401, "请先登录")
    rows = query(
        REVIEWS
        + """ JOIN follows f ON f.target_id=r.user_id
                              WHERE f.follower_id=%s"""
        + PUBLISHED
        + " LIMIT 50",
        g.uid,
        g.uid,
    ).fetchall()
    return render_template("community.html", feed=True, reviews=rows)


@app.get("/community")
def community():
    lists = query("""SELECT p.*,u.nickname,(SELECT count(*) FROM playlist_items i
                     WHERE i.playlist_id=p.id) AS total FROM playlists p JOIN members u
                     ON p.user_id=u.id ORDER BY p.created_at DESC""").fetchall()
    people = query(
        "SELECT id,nickname,username FROM members WHERE NOT is_seed ORDER BY id DESC"
    ).fetchall()
    return render_template("community.html", lists=lists, people=people, feed=False)


@app.post("/lists")
def create_list():
    row = one(
        "INSERT INTO playlists(user_id,name,description) VALUES (%s,%s,%s) RETURNING id",
        g.uid,
        field("name", 80),
        field("description", 500, True),
    )
    return done("playlist", pid=row["id"])


@app.get("/lists/<int:pid>")
def playlist(pid):
    p = required(
        "SELECT p.*,u.nickname FROM playlists p JOIN members u ON u.id=p.user_id WHERE p.id=%s",
        pid,
    )
    items = query(
        """SELECT m.*,i.note FROM playlist_items i JOIN movies m ON i.movie_id=m.id
                     WHERE playlist_id=%s ORDER BY i.added_at""",
        pid,
    ).fetchall()
    choices = query("SELECT id,title FROM movies ORDER BY title").fetchall()
    return render_template("list.html", p=p, items=items, choices=choices)


@app.post("/lists/<int:pid>/delete")
def delete_list(pid):
    required(
        "DELETE FROM playlists WHERE id=%s AND user_id=%s RETURNING id", pid, g.uid
    )
    return done("community")


@app.post("/lists/items")
def edit_item():
    operation = action(default="add")
    pid, mid = positive_id("pid"), positive_id("mid")
    required(
        "SELECT id FROM playlists WHERE id=%s AND user_id=%s FOR UPDATE", pid, g.uid
    )
    if operation == "remove":
        query(
            "DELETE FROM playlist_items WHERE playlist_id=%s AND movie_id=%s", pid, mid
        )
    else:
        query(
            """INSERT INTO playlist_items(playlist_id,movie_id,note) VALUES (%s,%s,%s)
                 ON CONFLICT(playlist_id,movie_id) DO UPDATE SET note=excluded.note""",
            pid,
            mid,
            field("note", 300, True),
        )
    return done("playlist", pid=pid)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5050")))
