"""Local database setup and repeatable, transactional seed import."""

import json
import os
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


def seed(conn):
    movies = json.loads((ROOT / "data/movies.json").read_text(encoding="utf-8-sig"))
    if not movies or len({m["id"] for m in movies}) != len(movies):
        raise ValueError("数据为空或电影 ID 重复")
    for m in movies:
        mid = int(m["id"])
        if not m["tags"] or not m["comments"]:
            raise ValueError(f"{mid} 缺少标签或短评")
        conn.execute(
            """INSERT INTO movies VALUES (%(id)s,%(title)s,%(year)s,%(director)s,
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
                            SET rating=excluded.rating,body=excluded.body""",
                (uid, mid, comment["stars"], comment["text"].strip()),
            )
    return len(movies)


def migrate(conn):
    conn.execute(
        (ROOT / "migrations/001_review_created_at.sql").read_text(encoding="utf-8-sig")
    )


def init(conn):
    if not conn.execute("SELECT to_regclass('members') AS t").fetchone()["t"]:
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
