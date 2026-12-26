"""Local database setup and repeatable, transactional seed import."""

import json
import os
from decimal import Decimal, InvalidOperation
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parent


def connect():
    if os.getenv("DATABASE_URL"):
        return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)
    return psycopg.connect(
        dbname=os.getenv("PGDATABASE", "newdouban"),
        host=os.getenv("PGHOST", "127.0.0.1"),
        user=os.getenv("PGUSER", "postgres"),
        row_factory=dict_row,
    )


def validate_movies(movies):
    """Reject malformed cleaned data before executing any database writes."""
    if not isinstance(movies, list) or not movies:
        raise ValueError("示例数据应为非空电影数组")
    seen = set()

    def text(value, limit=None):
        return (
            isinstance(value, str)
            and bool(value.strip())
            and "\0" not in value
            and (limit is None or len(value) <= limit)
        )

    for m in movies:
        if not isinstance(m, dict) or type(m.get("id")) is not int:
            raise ValueError("电影 ID 必须为整数")
        mid = m["id"]
        if not 0 < mid < 2**63 or mid in seen:
            raise ValueError(f"电影 ID 越界或重复: {mid}")
        seen.add(mid)
        if m.get("url") != f"https://movie.douban.com/subject/{mid}/":
            raise ValueError(f"{mid} 来源链接与电影 ID 不一致")
        year = m.get("year")
        if type(year) is not int or not 1888 <= year <= 2100:
            raise ValueError(f"{mid} 年份无效")
        if not all(
            text(m.get(k), limit)
            for k, limit in (("title", 200), ("director", None), ("summary", None))
        ):
            raise ValueError(f"{mid} 缺失或超长的作品信息")
        try:
            score = Decimal(str(m.get("score")))
            valid_score = (
                score.is_finite()
                and 0 <= score <= 10
                and score == score.quantize(Decimal("0.1"))
            )
        except (InvalidOperation, ValueError):
            valid_score = False
        if not valid_score:
            raise ValueError(f"{mid} 来源评分不符合 0 至 10、一位小数的规则")
        tags, comments = m.get("tags"), m.get("comments")
        if not isinstance(tags, list) or not tags or not all(text(t, 40) for t in tags):
            raise ValueError(f"{mid} 标签无效")
        if len({t.strip() for t in tags}) != len(tags):
            raise ValueError(f"{mid} 清洗数据出现重复标签")
        if not isinstance(comments, list) or not comments:
            raise ValueError(f"{mid} 缺少短评")
        for comment in comments:
            if (
                not isinstance(comment, dict)
                or type(comment.get("stars")) is not int
                or not 1 <= comment["stars"] <= 5
                or not text(comment.get("text"), 500)
            ):
                raise ValueError(f"{mid} 短评或星级无效")


def seed(conn, movies=None):
    if movies is None:
        movies = json.loads((ROOT / "data/movies.json").read_text(encoding="utf-8-sig"))
    validate_movies(movies)
    for m in movies:
        mid = int(m["id"])
        conn.execute(
            """INSERT INTO movies(id,title,year,director,summary,source_score,source_url)
                        VALUES (%(id)s,%(title)s,%(year)s,%(director)s,
                        %(summary)s,%(score)s,%(url)s)
                        ON CONFLICT (id) DO UPDATE SET title=excluded.title, year=excluded.year,
                        director=excluded.director, summary=excluded.summary,
                        source_score=excluded.source_score, source_url=excluded.source_url""",
            m,
        )
        conn.execute("DELETE FROM movie_tags WHERE movie_id=%s", (mid,))
        for tag in dict.fromkeys(t.strip() for t in m["tags"]):
            conn.execute(
                "INSERT INTO tags(name) VALUES(%s) ON CONFLICT DO NOTHING", (tag,)
            )
            conn.execute(
                "INSERT INTO movie_tags SELECT %s,id FROM tags WHERE name=%s",
                (mid, tag),
            )
        for n, comment in enumerate(m["comments"], 1):
            # 每条公开样本使用独立匿名身份，不推断跨片作者关联。
            user = f"seed_{mid}_{n}"
            conn.execute(
                """INSERT INTO members(username,nickname,is_seed)
                            VALUES (%s,%s,true) ON CONFLICT DO NOTHING""",
                (user, f"样本影迷 {mid % 10000:04d} · {n}"),
            )
            uid = conn.execute(
                "SELECT id FROM members WHERE username=%s AND is_seed", (user,)
            ).fetchone()["id"]
            conn.execute(
                """INSERT INTO reviews(user_id,movie_id,rating,body) VALUES (%s,%s,%s,%s)
                            ON CONFLICT(user_id,movie_id) DO UPDATE
                            SET rating=excluded.rating,body=excluded.body
                            WHERE (reviews.rating,reviews.body)
                                  IS DISTINCT FROM (excluded.rating,excluded.body)""",
                (uid, mid, comment["stars"], comment["text"].strip()),
            )
    return len(movies)


def migrate(conn):
    # 旧库缺表时禁止 search_path 回落到其他 schema 的同名表。
    missing = conn.execute("""
        SELECT name FROM unnest(ARRAY[
            'members','movies','tags','movie_tags','marks','reviews','likes',
            'follows','playlists','playlist_items','movie_stats'
        ]) AS required(name)
        WHERE to_regclass(format('%I.%I', current_schema(), name)) IS NULL
    """).fetchall()
    if missing:
        raise ValueError(
            "当前 schema 缺少对象：" + ", ".join(r["name"] for r in missing)
        )
    for path in sorted((ROOT / "migrations").glob("*.sql")):
        conn.execute(path.read_text(encoding="utf-8-sig"))


def init(conn):
    if not conn.execute(
        "SELECT to_regclass(format('%I.members', current_schema())) AS t"
    ).fetchone()["t"]:
        conn.execute((ROOT / "schema.sql").read_text(encoding="utf-8-sig"))
    migrate(conn)
    return seed(conn)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--create", action="store_true", help="尝试新建本地数据库")
    args = parser.parse_args()
    if args.create:
        if os.getenv("DATABASE_URL"):
            parser.error("DATABASE_URL 模式请自行建库后运行 python db.py")
        name = os.getenv("PGDATABASE", "newdouban")
        with psycopg.connect(
            dbname="postgres",
            host=os.getenv("PGHOST", "127.0.0.1"),
            user=os.getenv("PGUSER", "postgres"),
            autocommit=True,
        ) as admin:
            if not admin.execute(
                "SELECT 1 FROM pg_database WHERE datname=%s", (name,)
            ).fetchone():
                admin.execute(
                    sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name))
                )
    with connect() as conn:
        count = init(conn)
    print(f"已导入 {count} 部电影")
