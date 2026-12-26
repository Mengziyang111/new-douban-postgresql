"""Cross-check the submitted field dictionary and ER edges against the live PG catalog."""

import re
from collections import Counter, defaultdict

import db


def compare(label, actual, documented):
    if actual != documented:
        raise ValueError(
            f"{label}与设计文档不一致。库中多出 {actual - documented}，文档多出 {documented - actual}"
        )


def check_dictionary(conn, schema):
    doc = (db.ROOT / "docs/数据库设计.md").read_text(encoding="utf-8-sig")
    fields, references, keys = Counter(), Counter(), defaultdict(list)
    table = None
    for line in doc.splitlines():
        if section := re.match(r"^### 3\.\d+ (\w+) ·", line):
            table = section[1]
        elif line.startswith("##"):
            table = None
        elif table and re.match(r"^\| [a-z_]+ \|", line):
            col, kind, required, rules, meaning = (
                s.strip() for s in line.strip("|").split("|")
            )
            if required not in ("是", "否") or not meaning:
                raise ValueError(f"{table}.{col} 缺少非空说明或字段含义")
            fields[table, col, kind, required == "是"] += 1
            if fk := re.search(r"外键 → (\w+)\.(\w+)", rules):
                references[table, col, fk[1], fk[2]] += 1
            for name, code in (("主键", "p"), ("唯一", "u")):
                if name in rules:
                    keys[table, code].append(col)
    columns = conn.execute(
        """
        SELECT c.relname AS tbl, a.attname AS col, a.attnotnull AS required,
               format_type(a.atttypid,a.atttypmod) AS kind
        FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
        WHERE c.relnamespace=%s::regnamespace AND c.relkind='r'
          AND a.attnum>0 AND NOT a.attisdropped
    """,
        (schema,),
    ).fetchall()
    actual = Counter()
    for r in columns:
        kind = (
            r["kind"]
            .replace("character varying", "varchar")
            .replace("timestamp with time zone", "timestamptz")
        )
        actual[r["tbl"], r["col"], kind, r["required"]] += 1
    compare("字段名、类型或必填性", actual, fields)

    constraints = conn.execute(
        """
        SELECT c.relname AS tbl,k.contype AS code,
            ARRAY(SELECT a.attname FROM unnest(k.conkey) WITH ORDINALITY AS u(id,pos)
                  JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=u.id ORDER BY u.pos) AS cols
        FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
        WHERE c.relnamespace=%s::regnamespace AND k.contype IN ('p','u')
    """,
        (schema,),
    ).fetchall()
    compare(
        "主键、唯一键或列顺序",
        Counter((r["tbl"], r["code"], tuple(r["cols"])) for r in constraints),
        Counter((tbl, kind, tuple(cols)) for (tbl, kind), cols in keys.items()),
    )

    links = conn.execute(
        """
        SELECT c.relname AS child,a.attname AS fk,p.relname AS parent,b.attname AS pk,
               p.relnamespace=c.relnamespace AND k.confdeltype='c' AND k.convalidated AS valid
        FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
        JOIN pg_class p ON p.oid=k.confrelid
        CROSS JOIN LATERAL unnest(k.conkey,k.confkey) AS pair(src,dst)
        JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=pair.src
        JOIN pg_attribute b ON b.attrelid=p.oid AND b.attnum=pair.dst
        WHERE c.relnamespace=%s::regnamespace AND k.contype='f'
    """,
        (schema,),
    ).fetchall()
    if not all(r["valid"] for r in links):
        raise ValueError("外键存在跨 schema、未验证或非级联删除的定义")
    compare(
        "外键列与引用目标",
        Counter((r["child"], r["fk"], r["parent"], r["pk"]) for r in links),
        references,
    )
    compare(
        "ER 图的方向和连线数",
        Counter((r["parent"], r["child"]) for r in links),
        Counter(re.findall(r"^\s+(\w+) \|\|--o\{ (\w+) :", doc, re.MULTILINE)),
    )
    indexes = conn.execute(
        """
        SELECT idx.relname AS name FROM pg_index i JOIN pg_class idx ON i.indexrelid=idx.oid
        WHERE idx.relnamespace=%s::regnamespace AND NOT i.indisunique AND i.indisvalid
    """,
        (schema,),
    ).fetchall()
    compare(
        "显式索引名",
        Counter(r["name"] for r in indexes),
        Counter(re.findall(r"^\| (\w+) \| (?:GIN|B-tree) \(", doc, re.MULTILINE)),
    )
    return (
        f"逐项核对[数据库设计文档](数据库设计.md)。{len(columns)} 个字段的表名、列名、类型和必填性，"
        f"{len(constraints)} 组主键与唯一键的列顺序，{len(links)} 条外键的引用目标、级联删除与 Mermaid 图的连线，"
        f"{len(indexes)} 个显式索引名称均相符。"
    )
