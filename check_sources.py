"""Offline checks of the frozen source records and the HTML parser."""

import hashlib
import json
import re

from data import crawl


def check_pipeline(movies, check):
    # The fixture is invented and contains no users or copied source text.
    html = """<script type="application/ld+json">{"url":"/subject/123/"}</script>
    <h1 property="v:itemreviewed">测试影片 Test Film</h1><span class="year">(2020)</span>
    <a rel="v:directedBy"> 导演甲 </a><a rel="v:directedBy"> 导演乙 </a>
    <span property="v:genre">剧情</span><span property="v:genre">科幻</span>
    <span property="v:genre">剧情</span><span property="v:summary">一段\n  简介</span>
    <strong class="rating_num">8.2</strong>"""
    samples = [
        ("allstar10 rating", "  一星\n文字 "),
        ("rating allstar20 fixed", "二星文字"),
        ("allstar30", "三星文字"),
        ("allstar40", "四星文字"),
        ("allstar50", "五星文字"),
        ("allstar40", "　 "),
        ("rating", "无星"),
        ("allstar60", "六星"),
        ("allstar500", "非法星级"),
        ("notallstar50", "非法前缀"),
        ("allstar30", "@2026 打卡"),
        ("allstar20", None),
    ]
    for mark, body in samples:
        short = f'<span class="short">{body}</span>' if body is not None else ""
        html += f'<div class="comment-item"><span class="{mark}"></span>{short}</div>'
    detail = crawl.parse(html)
    check(
        "合成详情：片名、年份、双导演、重复标签、空白简介、评分、ID",
        [
            detail[k]
            for k in ("title", "year", "director", "tags", "summary", "score", "id")
        ],
        ["测试影片", 2020, "导演甲 / 导演乙", ["剧情", "科幻"], "一段 简介", 8.2, 123],
    )
    check(
        "合成详情：十二条短评保留五档合法星级、有正文、非打卡的五条",
        [(c["stars"], c["text"]) for c in detail["comments"]],
        [
            (1, "一星 文字"),
            (2, "二星文字"),
            (3, "三星文字"),
            (4, "四星文字"),
            (5, "五星文字"),
        ],
    )
    crlf = crawl.parse(html.replace("\n", "\r\n"))
    check(
        "合成详情 LF、CRLF 两版解析相同字段数",
        sum(crlf[k] == v for k, v in detail.items()),
        len(detail),
    )

    def rejection(operation):
        try:
            operation()
        except ValueError as exc:
            return str(exc)
        return "未拒绝"

    check(
        "删除合成详情年份字段，解析拒绝缺失字段",
        rejection(lambda: crawl.parse(html.replace('class="year"', 'class="other"'))),
        "详情字段缺失：.year",
    )
    listing = {k: detail[k] for k in ("id", "url", "title", "year", "tags", "score")}
    listing.update(tags=["科幻", "剧情"], score=8.9)
    merged = detail.copy()
    crawl.merge_top(merged, listing)
    check(
        "合成榜单评分8.9、类型顺序变化：采用榜单值并保留详情导演",
        [merged["score"], merged["tags"], merged["director"]],
        [8.9, ["科幻", "剧情"], "导演甲 / 导演乙"],
    )
    bad_identity = {
        "id": 456,
        "url": "https://movie.douban.com/subject/456/",
        "title": "错片",
        "year": 2021,
    }
    check(
        "分别改变榜单 ID、地址、片名、年份，四种错配均拒绝",
        [
            rejection(
                lambda k=k, v=v: crawl.merge_top(detail.copy(), dict(listing, **{k: v}))
            )
            for k, v in bad_identity.items()
        ],
        ["123 榜单与详情身份不一致"] * 4,
    )
    check(
        "榜单漏掉科幻类型、评分超出10分，分别拒绝",
        [
            rejection(
                lambda: crawl.merge_top(detail.copy(), dict(listing, tags=["剧情"]))
            ),
            rejection(
                lambda: crawl.merge_top(detail.copy(), dict(listing, score=10.1))
            ),
        ],
        ["123 类型变化，需先核对", "123 豆瓣评分无效"],
    )

    audit = json.loads((crawl.HERE / "crawl_audit.json").read_bytes())
    raw_movies = (crawl.HERE / "movies.json").read_bytes().replace(b"\r\n", b"\n")
    variants = [raw_movies, raw_movies.replace(b"\n", b"\r\n")]
    check(
        "冻结数据 LF、CRLF 读入后重序列化的字节数",
        [len(crawl.json_bytes(json.loads(raw))) for raw in variants],
        [audit["output"]["size_bytes"]] * 2,
    )
    check(
        "冻结数据两种行尾规范化后 SHA-256 一致的版本数",
        sum(
            hashlib.sha256(crawl.json_bytes(json.loads(raw))).hexdigest()
            == audit["output"]["sha256"]
            for raw in variants
        ),
        2,
    )
    check(
        "审计清单版本、来源、存档修订号一致",
        [
            audit["schema_version"],
            audit["source"],
            audit["archive_revision"] == crawl.REV,
        ],
        [2, "douban_top250_and_archived_details", True],
    )

    by_id = {movie["id"]: movie for movie in movies}
    check(
        "冻结电影与 PAGES 逐条映射顺序",
        list(by_id),
        [mid for _, mid, _, _ in crawl.PAGES],
    )
    pages = audit["pages"]
    check(
        "审计12页的存档文件编号顺序",
        [p["source_file"] for p in pages],
        [f"douban-{number}.html" for number, _, _, _ in crawl.PAGES],
    )
    pairs = [
        (page, by_id[mid], number, summary, notes)
        for page, (number, mid, summary, notes) in zip(pages, crawl.PAGES)
    ]
    check(
        "审计存档 URL 与豆瓣条目链接逐页对应数量",
        sum(
            page["source_url"] == crawl.ARCHIVE + f"douban-{number}.html"
            and page["douban_url"] == movie["url"]
            for page, movie, number, _, _ in pairs
        ),
        12,
    )
    check(
        "审计原始文件指纹格式正确且字节数为正的页数",
        sum(
            bool(re.fullmatch(r"[0-9a-f]{64}", p["source_sha256"]))
            and p["source_size_bytes"] > 0
            for p in pages
        ),
        12,
    )
    check(
        "审计记录标明9项源字段完整且字段名一致的页数",
        sum(
            p["source_field_presence"] == dict.fromkeys(movie, True)
            for p, movie, _, _, _ in pairs
        ),
        12,
    )
    check(
        "PAGES 简介转述、短评星级与转述逐项核对的影片数",
        sum(
            movie["summary"] == summary
            and movie["comments"]
            == [{"stars": stars, "text": text} for stars, _, text in notes]
            for _, movie, _, summary, notes in pairs
        ),
        12,
    )
    check(
        "审计有效短评61条、每部选2条，共24条，星级顺序符合导入数据的影片数",
        [
            sum(p["valid_comment_count"] for p in pages),
            sum(p["selected_comment_count"] for p in pages),
            sum(
                p["valid_comment_count"]
                >= p["selected_comment_count"]
                == len(movie["comments"])
                == 2
                and p["selected_stars"] == [c["stars"] for c in movie["comments"]]
                for p, movie, _, _, _ in pairs
            ),
        ],
        [61, 24, 12],
    )
    check(
        "逐页核对评分有效范围及入库分与电影数据对应的影片数",
        sum(
            0 < p["detail_score"] <= 10 and p["import_score"] == movie["score"]
            for p, movie, _, _, _ in pairs
        ),
        12,
    )
    zootopia = next(p for p, movie, _, _, _ in pairs if movie["id"] == 25662329)
    check(
        "疯狂动物城存档分与入库分的差异",
        [zootopia["detail_score"], zootopia["import_score"]],
        [9.2, 9.3],
    )
    check(
        "审计输出 UTF-8/LF 和电影、短评数量",
        [
            audit["output"][k]
            for k in ("encoding", "line_endings", "movie_count", "comment_count")
        ],
        ["UTF-8", "LF", len(movies), sum(len(m["comments"]) for m in movies)],
    )
