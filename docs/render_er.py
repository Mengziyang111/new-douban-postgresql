"""Render the report's ER diagram with Pillow (python docs/render_er.py)."""

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT = 1228, 1280
ROW, HEADER = 32, 45
BOX_WIDTH = 320
INK = "#182b3a"
LINE = "#51717f"
MUTED = "#45616c"

# Coordinates, attributes with key markers, and optional composite unique keys.
TABLES = {
    "follows": (
        (40, 72),
        [("follower_id", "PK FK"), ("target_id", "PK FK")],
        "",
    ),
    "playlists": (
        (454, 72),
        [
            ("id", "PK"),
            ("user_id", "FK"),
            ("name", ""),
            ("description", ""),
            ("created_at", ""),
        ],
        "UK (user_id, name)",
    ),
    "playlist_items": (
        (868, 72),
        [
            ("playlist_id", "PK FK"),
            ("movie_id", "PK FK"),
            ("note", ""),
            ("added_at", ""),
        ],
        "",
    ),
    "members": (
        (40, 393),
        [
            ("id", "PK"),
            ("username", "UK"),
            ("nickname", ""),
            ("password_hash", ""),
            ("is_seed", ""),
            ("created_at", ""),
        ],
        "",
    ),
    "marks": (
        (454, 393),
        [
            ("user_id", "PK FK"),
            ("movie_id", "PK FK"),
            ("status", ""),
            ("updated_at", ""),
        ],
        "",
    ),
    "movies": (
        (868, 393),
        [
            ("id", "PK"),
            ("title", ""),
            ("year", ""),
            ("director", ""),
            ("summary", ""),
            ("source_score", ""),
            ("source_url", "UK"),
        ],
        "",
    ),
    "likes": (
        (40, 794),
        [("user_id", "PK FK"), ("review_id", "PK FK")],
        "",
    ),
    "reviews": (
        (454, 778),
        [
            ("id", "PK"),
            ("user_id", "FK"),
            ("movie_id", "FK"),
            ("rating", ""),
            ("body", ""),
            ("created_at", ""),
            ("updated_at", ""),
            ("revision", ""),
        ],
        "UK (user_id, movie_id)",
    ),
    "movie_tags": (
        (868, 794),
        [("movie_id", "PK FK"), ("tag_id", "PK FK")],
        "",
    ),
    "tags": (
        (868, 1038),
        [("id", "PK"), ("name", "UK")],
        "",
    ),
}


def bounds(table):
    (x, y), rows, unique = TABLES[table]
    return (
        x,
        y,
        x + BOX_WIDTH,
        y + HEADER + len(rows) * ROW + 12 + (32 if unique else 0),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path(__file__).with_name("er.png")
    )
    parser.add_argument("--font", default="C:/Windows/Fonts/msyh.ttc")
    parser.add_argument("--bold-font", default="C:/Windows/Fonts/msyhbd.ttc")
    args = parser.parse_args()
    font = {
        "title": ImageFont.truetype(args.bold_font, 30),
        "header": ImageFont.truetype(args.bold_font, 27),
        "field": ImageFont.truetype(args.font, 26),
        "key": ImageFont.truetype(args.bold_font, 19),
        "small": ImageFont.truetype(args.font, 22),
        "legend": ImageFont.truetype(args.font, 24),
    }
    image = Image.new("RGB", (WIDTH, HEIGHT), "white")
    draw = ImageDraw.Draw(image)

    def label(point, value, style="small", color=INK, anchor="mm"):
        draw.text(point, value, fill=color, font=font[style], anchor=anchor)

    def edge(points, one, many):
        # Each polyline is directed from the referenced parent to the FK table.
        draw.line(points, fill=LINE, width=3, joint="curve")
        label(one, "1", "small", INK)
        label(many, "N", "small", INK)

    _, _, _, follower_bottom = bounds("follows")
    _, members_top, _, members_bottom = bounds("members")
    _, _, _, items_bottom = bounds("playlist_items")
    _, movies_top, _, movies_bottom = bounds("movies")
    _, _, _, movie_tags_bottom = bounds("movie_tags")

    # members → follows: two distinct referencing roles.
    edge(
        [(120, members_top), (120, follower_bottom)],
        (105, 370),
        (105, follower_bottom + 20),
    )
    edge(
        [(280, members_top), (280, follower_bottom)],
        (265, 370),
        (265, follower_bottom + 20),
    )
    for center, text in [(120, "关注者"), (280, "被关注者")]:
        draw.rounded_rectangle(
            (center - 55, 258, center + 55, 291), radius=8, fill="white"
        )
        label((center, 274), text)

    # The three parallel paths from members to movies: marks, reviews, playlists.
    edge([(360, 423), (405, 423), (405, 146), (454, 146)], (381, 406), (433, 128))
    edge([(774, 146), (868, 146)], (792, 128), (850, 128))
    edge(
        [(1028, movies_top), (1028, items_bottom)],
        (1009, 372),
        (1009, items_bottom + 20),
    )
    edge([(360, 493), (454, 493)], (378, 474), (436, 474))
    edge([(868, 493), (774, 493)], (850, 474), (792, 474))
    edge([(360, 610), (405, 610), (405, 837), (454, 837)], (380, 591), (433, 818))
    edge([(868, 632), (821, 632), (821, 837), (774, 837)], (848, 613), (795, 818))

    # Likes join members to reviews, and movie_tags join movies to tags.
    edge([(200, members_bottom), (200, 794)], (184, members_bottom + 21), (184, 773))
    edge([(454, 874), (360, 874)], (436, 855), (378, 855))
    edge([(1028, movies_bottom), (1028, 794)], (1011, movies_bottom + 21), (1011, 773))
    edge(
        [(1028, 1038), (1028, movie_tags_bottom)],
        (1011, 1017),
        (1011, movie_tags_bottom + 21),
    )

    label((40, 27), "数据库 E-R 图", "title", anchor="lm")
    label((1188, 27), "10 张表 · 13 个外键", "legend", MUTED, anchor="rm")

    primary = {"members", "movies", "tags"}
    for table, (_, rows, unique) in TABLES.items():
        x, y, right, bottom = bounds(table)
        fill = "#19495b" if table in primary else "#315e71"
        draw.rounded_rectangle(
            (x, y, right, bottom), radius=8, fill="#f8fbfc", outline=LINE, width=2
        )
        draw.rounded_rectangle((x, y, right, y + HEADER), radius=8, fill=fill)
        draw.rectangle((x, y + HEADER - 8, right, y + HEADER), fill=fill)
        label((x + 14, y + HEADER / 2), table, "header", "white", "lm")
        for index, (field, key) in enumerate(rows):
            center_y = y + HEADER + ROW * (index + 0.5)
            label((x + 12, center_y + 1), key, "key", "#184e66", "lm")
            label((x + 80, center_y), field, "field", INK, "lm")
        if unique:
            y_line = y + HEADER + len(rows) * ROW + 4
            draw.line((x + 12, y_line, right - 12, y_line), fill="#bccbd0", width=1)
            label((x + 12, y_line + 16), unique, "small", "#184e66", "lm")

    # A view consumes rating facts from movies/reviews, but is not a stored entity.
    draw.rounded_rectangle((40, 974, 414, 1093), radius=10, fill="#edf4f6")
    label((55, 998), "movie_stats（视图）", "header", anchor="lm")
    label((55, 1035), "movies + reviews.rating", "small", anchor="lm")
    label((55, 1064), "评分均值、票数、1–5 星分布", "small", anchor="lm")

    draw.line((40, 1198, 1188, 1198), fill="#a9bac2", width=2)
    label(
        (40, 1224),
        "PK 主键　 FK 外键　 UK 唯一键　 同表多个 PK 字段构成复合主键",
        "legend",
        anchor="lm",
    )
    label(
        (40, 1254),
        "1：每条子记录对应一个父记录    N：每条父记录对应零至多条子记录",
        "legend",
        anchor="lm",
    )

    image.save(args.output)


if __name__ == "__main__":
    main()
