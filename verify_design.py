"""Inspect the actual PostgreSQL schema and demonstrate two index access paths."""

import argparse
import uuid
from datetime import datetime, timezone

from psycopg import sql

import db
from check_dictionary import check_dictionary


def measure(conn, statement, params):
    rows = conn.execute(statement, params).fetchall()
    result = conn.execute(
        "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement, params
    ).fetchone()["QUERY PLAN"][0]
    root = result["Plan"]

    def paths(node):
        name = node["Node Type"]
        if "Index Name" in node:
            name += f" ({node['Index Name']})"
        return [name] + [n for child in node.get("Plans", []) for n in paths(child)]

    return (
        rows,
        " → ".join(paths(root)),
        root["Shared Hit Blocks"],
        root["Shared Read Blocks"],
        result["Execution Time"],
    )


def audit_ratings(conn):
    """Cross-check every movie, then make sure plausible mistakes are detectable."""
    statement = (db.ROOT / "audit_stats.sql").read_text(encoding="utf-8-sig")
    if conn.execute(statement).fetchall():
        raise AssertionError("样本电影的逐票重算与统计视图不一致")

    # 本函数只在 run() 新建的独立 schema 中执行。退出子事务就还原样本。
    with conn.transaction(force_rollback=True):
        conn.execute("""
            INSERT INTO movies(id,title,year,director,summary,source_score,source_url)
            SELECT i, '核对样本 '||i, 2000, '测试导演', '临时核对', 0,
                   'https://movie.douban.com/subject/'||i||'/'
            FROM generate_series(800000001,800000004) AS g(i)
        """)
        conn.execute("""
            WITH people AS (
                SELECT id, row_number() OVER (ORDER BY id) AS n
                FROM members WHERE is_seed
            )
            INSERT INTO reviews(user_id, movie_id, rating, body)
            SELECT id, movie_id, rating, '仅供核验'
            FROM people JOIN (VALUES
                (1,800000002,NULL), (1,800000003,1), (2,800000003,5),
                (1,800000004,4), (2,800000004,5), (3,800000004,5)
            ) AS inputs(n, movie_id, rating) USING (n)
        """)
        if conn.execute(statement).fetchall():
            raise AssertionError("空电影、纯文字、两档评分或循环小数的统计不一致")

        # 仅在这一个查询中用同名 CTE 模拟坏结果，正式视图的定义始终不变。
        # 片 3 的 1 星与 5 星各一票被错报为两个 3 星。人数、均分都没有变。
        simulated = (
            """
            WITH movie_stats AS (
                SELECT movie_id,
                       CASE WHEN movie_id=800000001 THEN 0 ELSE mean END AS mean,
                       CASE WHEN movie_id=800000002 THEN 1 ELSE votes END AS votes,
                       CASE WHEN movie_id=800000003 THEN 0 ELSE s1 END AS s1, s2,
                       CASE WHEN movie_id=800000003 THEN 2 ELSE s3 END AS s3, s4,
                       CASE WHEN movie_id=800000003 THEN 0 ELSE s5 END AS s5
                FROM movie_stats WHERE movie_id <> 800000004
            )
            SELECT movie_id FROM (
        """
            + statement.rstrip().removesuffix(";")
            + ") AS mismatches ORDER BY movie_id"
        )
        found = [row["movie_id"] for row in conn.execute(simulated)]
        if found != [800000001, 800000002, 800000003, 800000004]:
            raise AssertionError(f"只读核对未准确识别四处错误，返回 {found}")
    return (
        "[独立核对 SQL](../audit_stats.sql)从原始评价按星级分组并加权重算。"
        "12 部电影及 4 部临时样本与视图的差异均为 0 行。"
        "另在单条查询中模拟零票均分为 0、纯文字误算一票、"
        "将 1 星和 5 星各一票误报为两票 3 星、漏掉一部电影。"
        f"共查出 {len(found)} 部异常电影，无误报。核对结束后撤销临时样本。"
    )


def run():
    schema = "design_" + uuid.uuid4().hex
    with db.connect() as conn:
        try:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            conn.execute(
                sql.SQL("SET LOCAL search_path TO {}, public").format(
                    sql.Identifier(schema)
                )
            )
            conn.execute((db.ROOT / "schema.sql").read_text(encoding="utf-8-sig"))
            actual_schema = conn.execute(
                """SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                WHERE c.oid='members'::regclass"""
            ).fetchone()["nspname"]
            if actual_schema != schema:
                raise RuntimeError("核验 schema 定位错误，已停止")
            db.init(conn)
            dictionary_result = check_dictionary(conn, schema)
            ratings_result = audit_ratings(conn)
            version = conn.execute("SHOW server_version").fetchone()["server_version"]
            locale = conn.execute(
                "SELECT datcollate, datctype FROM pg_database WHERE datname=current_database()"
            ).fetchone()
            trigrams = conn.execute(
                "SELECT cardinality(show_trgm('肖申克')) AS count"
            ).fetchone()["count"]
            relation_rows = conn.execute(
                """SELECT relkind, count(*) AS count FROM pg_class
                WHERE relnamespace = %s::regnamespace AND relkind IN ('r','v')
                GROUP BY relkind""",
                (schema,),
            ).fetchall()
            constraints = conn.execute(
                """SELECT contype, count(*) AS count FROM pg_constraint
                WHERE connamespace = %s::regnamespace GROUP BY contype ORDER BY contype""",
                (schema,),
            ).fetchall()
            triggers = conn.execute(
                """SELECT tgname FROM pg_trigger JOIN pg_class ON tgrelid=pg_class.oid
                WHERE relnamespace=%s::regnamespace AND NOT tgisinternal ORDER BY tgname""",
                (schema,),
            ).fetchall()
            indexes = conn.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname=%s ORDER BY indexname",
                (schema,),
            ).fetchall()
            title = "SELECT id,title FROM movies WHERE title ILIKE %s"
            tag = "SELECT movie_id FROM movie_tags WHERE tag_id=%s"
            crime = conn.execute("SELECT id FROM tags WHERE name='犯罪'").fetchone()[
                "id"
            ]
            queries = (
                ("片名包含肖申克", title, ("%肖申克%",)),
                ("按犯罪标签找电影", tag, (crime,)),
            )
            conn.execute("ANALYZE movies; ANALYZE movie_tags")
            small = [
                measure(conn, statement, params) for _, statement, params in queries
            ]
            conn.execute(
                """INSERT INTO movies
                SELECT 900000000+i, '验证专用影片 '||i, 2000, '测试导演', '合成记录',
                       5.0, 'https://movie.douban.com/subject/'||(900000000+i)::text||'/'
                FROM generate_series(1,10000) AS s(i)"""
            )
            conn.execute("INSERT INTO tags(name) VALUES ('验证专用标签')")
            conn.execute(
                """INSERT INTO movie_tags
                SELECT m.id,t.id FROM movies m CROSS JOIN tags t
                WHERE m.id>900000000 AND t.name='验证专用标签'"""
            )
            conn.execute("ANALYZE movies; ANALYZE movie_tags")
            # 批量插入后整理 GIN pending list，避免把未整理的批量写入状态
            # 与稳定查询场景混为一谈。生产可由 VACUUM 等维护处理。
            conn.execute("SELECT gin_clean_pending_list('movies_title_trgm'::regclass)")
            indexed = [
                measure(conn, statement, params) for _, statement, params in queries
            ]
            conn.execute("DROP INDEX movies_title_trgm; DROP INDEX movie_tags_reverse")
            unindexed = [
                measure(conn, statement, params) for _, statement, params in queries
            ]
            for left, right in zip(indexed, unindexed):
                assert sorted(map(str, left[0])) == sorted(map(str, right[0]))
            for left, right in zip(small, indexed):
                assert sorted(map(str, left[0])) == sorted(map(str, right[0]))
            lines = [
                "# PostgreSQL 结构与索引核验",
                "",
                f"{datetime.now(timezone.utc).date()} · PostgreSQL {version} · 真实执行。",
                "",
                (
                    f"数据库 LC_COLLATE={locale['datcollate']}，LC_CTYPE={locale['datctype']}。"
                    f"show_trgm('肖申克') 提取 {trigrams} 个三元组（包括词首尾填充）。"
                    "C locale 下中文可能不被识别为词字符，此时包含查询仍正确，但索引可能无法加速。"
                    " 批量写入合成数据后执行 gin_clean_pending_list，再测量整理后的 GIN。"
                ),
                "",
                "脚本在随机 schema 中从空库建表并导入真实示例 JSON。只在该事务内追加 10000 部明确标注的合成影片与分类关联，验证索引路径，再回滚整个事务。合成数据不属于提交的豆瓣样本。运行 `python verify_design.py --report` 可重复实验。",
                "",
                "## 系统目录结果",
                "",
                dictionary_result,
                "",
                f"- 普通表与视图：{ {r['relkind']: r['count'] for r in relation_rows} }（r=表，v=视图）。",
                f"- 约束：{ {r['contype']: r['count'] for r in constraints} }（p=主键，f=外键，u=唯一，c=检查）。",
                "- 用户定义触发器：" + "、".join(r["tgname"] for r in triggers) + "。",
                "- 实际索引：" + "、".join(r["indexname"] for r in indexes) + "。",
                "",
                "## 逐票核对与反例",
                "",
                ratings_result,
                "",
                "## EXPLAIN (ANALYZE, BUFFERS)",
                "",
                "下面分别测量搜索条件与标签反查，便于隔离索引的作用。完整首页还包含统计视图与标签输出，不应将这里的时间当成整个页面响应时间。",
                "",
                "| 查询 | 场景 | 实际访问路径 | 行数 | 缓存命中块 | 读取块 | 执行 ms |",
                "|---|---|---|---:|---:|---:|---:|",
            ]
            for i, (label, _, _) in enumerate(queries):
                for scene, measurements in (
                    ("真实样本", small),
                    ("扩展数据有索引", indexed),
                    ("扩展数据移除相应索引", unindexed),
                ):
                    rows, path, hit, read, duration = measurements[i]
                    lines.append(
                        f"| {label} | {scene} | {path} | {len(rows)} | {hit} | {read} | {duration:.3f} |"
                    )
            lines += [
                "",
                "三种情况下查询结果逐行一致。小表可能顺序扫描，选择性高的条件在扩展样本中更有机会走索引；缓存、硬件、数据分布与统计信息会影响计划及耗时。本次为单轮实测，不能据此推断任何规模下的加速倍数。",
            ]
            return "\n".join(lines) + "\n"
        finally:
            conn.rollback()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    report = run()
    print(report)
    if args.report:
        (db.ROOT / "docs/数据库核验.md").write_text(report, encoding="utf-8")
