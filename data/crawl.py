"""采集豆瓣公开榜单，按条目 ID 与固定版详情存档合并。"""

import argparse
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
HOST = "https://movie.douban.com"
TOP_URL = HOST + "/top250"
REV = "37e3f3501659e7447a080443029d67aa6e9414e9"
ARCHIVE = f"https://raw.githubusercontent.com/LesslsMore/top250/{REV}/douban/"
AGENT = "NewDoubanCourseBot/1.0"
# 存档页号、预期条目号、简介转述，以及短评的星级、匹配前缀和转述。
# 文本转述仅适用于这个版本；匹配前缀或星级变化时停止套用。
PAGES = [
    [
        1,
        1292052,
        "银行家安迪因谋杀罪入狱，在肖申克监狱结识瑞德，用多年的耐心为自由寻找出口。",
        [
            [
                5,
                "当年的奥斯卡",
                "那年颁奖季的风头大多属于阿甘，这部作品却经受住了时间的考验。",
            ],
            [4, "人的生命", "隧道和大雨把一次逃离拍成了重生。"],
        ],
    ],
    [
        2,
        1291546,
        "程蝶衣与段小楼从戏班学徒成为搭档。时代变迁和一段婚姻逐渐改变了舞台内外的关系。",
        [
            [5, "陈凯歌", "只凭这部作品，导演就足以在影史留名。"],
            [5, "他竟当面", "两人对戏和人生的投入并不对等，悲剧早已有了伏笔。"],
        ],
    ],
    [
        3,
        1292720,
        "阿甘向陌生人讲起自己的成长、战场经历、创业和他与珍妮多年的聚散。",
        [
            [5, "羡慕珍妮", "珍妮总有一个愿意等她回家的人，让人羡慕。"],
            [4, "他的十二", "船名和漫长的奔跑，都藏着阿甘对珍妮的思念。"],
        ],
    ],
    [
        4,
        1292722,
        "一位幸存者回忆在远洋客轮上与画家杰克的相遇，以及撞上冰山后两人的选择。",
        [
            [3, "剧本居然", "从课本就能看出这部电影当年在国内的影响。"],
            [5, "“我甚至", "没有照片留下，记忆却能保存一个人那么久。"],
        ],
    ],
    [
        6,
        1291561,
        "千寻随父母误入神灵出没的小镇，为了救回双亲，她在汤屋工作并寻找回家的路。",
        [
            [5, "每次看", "想到这些场景是画师逐笔完成的，就更佩服制作团队。"],
            [4, "有那么", "这次观看的感受比预期平淡，可能和年龄有关。"],
        ],
    ],
    [
        8,
        1889243,
        "地球的耕作条件持续恶化，库珀告别孩子，加入穿越虫洞寻找人类新家园的队伍。",
        [
            [5, "时间可以", "宇宙中不同的时间流速，让父女重逢有了格外沉重的代价。"],
            [4, "一边太空", "太空探索的复杂设定之下，仍是一段容易理解的亲情故事。"],
        ],
    ],
    [
        10,
        3541415,
        "柯布擅长潜入梦境窃取秘密。为了返回家中，他和团队接下了一次向梦中植入想法的任务。",
        [
            [5, "大概广电", "层层相扣的情节恐怕很难找到能剪掉的部分。"],
            [4, "1、电影", "叙事很精彩，跟着线索看也没有传说中那么费解。"],
        ],
    ],
    [
        11,
        1292064,
        "楚门发现小镇生活屡有异常。他想离开家乡，却遭到身边人一次又一次的阻拦。",
        [
            [5, "“如果", "最后那句日常问候，作为告别尤其动人。"],
            [4, "我是不是", "看完以后也忍不住怀疑自己的生活是否被人安排。"],
        ],
    ],
    [
        13,
        1292001,
        "在客轮上长大的钢琴师以音乐认识来往的旅客。一段感情让他开始考虑是否离船上岸。",
        [
            [5, "某一天", "让他留下的或许是养育他的海洋，船只是其中的一部分。"],
            [4, "我总觉得", "主角面对未知时的退缩，让这个传奇变得可信。"],
        ],
    ],
    [
        16,
        2131459,
        "独自在地球清理垃圾的机器人瓦力遇见探测机器人伊娃，一株幼苗将它们带到太空。",
        [
            [5, "这是一只", "两位机器人的外形差异让我联想到两种手机阵营。"],
            [5, "把所有", "瓦力见到喜欢的东西就想带给伊娃，这份心意很可爱。"],
        ],
    ],
    [
        17,
        25662329,
        "兔子警官朱迪来到动物城，与狐狸尼克联手寻找失踪的居民，逐渐发现案件背后的偏见。",
        [
            [4, "树懒", "树懒办事的那场戏靠节奏就让人笑个不停。"],
            [5, "看过了这一", "这部动画让我更愿意一直追看迪士尼的新片。"],
        ],
    ],
    [
        18,
        1307914,
        "一名警察潜入犯罪集团，另一名卧底在警队任职。一次行动失败后，双方开始追查内鬼。",
        [
            [5, "牛就牛", "难得有一部戏让整个演员阵容都发挥得这么出色。"],
            [4, "刘嘉玲", "听到关于梁朝伟拍摄时长的幕后故事，更好奇他的表演方式。"],
        ],
    ],
]


def clean(text):
    return " ".join(text.split())


def parse(html):
    page = BeautifulSoup(html, "html.parser")

    def required(selector):
        element = page.select_one(selector)
        if element is None:
            raise ValueError(f"详情字段缺失：{selector}")
        return element

    meta = json.loads(
        required('script[type="application/ld+json"]').string, strict=False
    )
    mid = int(re.search(r"/subject/(\d+)", meta["url"])[1])
    directors = [clean(a.get_text()) for a in page.select('a[rel="v:directedBy"]')]
    tags = list(
        dict.fromkeys(clean(s.get_text()) for s in page.select('[property="v:genre"]'))
    )
    comments = []
    for row in page.select(".comment-item"):
        mark, body = row.select_one('[class*="allstar"]'), row.select_one(".short")
        if not mark or not body:
            continue
        star = re.search(r"(?:^| )allstar([1-5])0(?: |$)", " ".join(mark["class"]))
        text = clean(body.get_text())
        if star and text and not text.startswith("@20"):
            comments.append({"stars": int(star[1]), "text": text})
    return {
        "id": mid,
        "title": clean(required('[property="v:itemreviewed"]').get_text()).split(" ")[
            0
        ],
        "year": int(re.search(r"\d{4}", required(".year").text)[0]),
        "director": " / ".join(directors),
        "tags": tags,
        "summary": clean(required('[property="v:summary"]').get_text()),
        "score": float(required(".rating_num").text),
        "url": f"{HOST}/subject/{mid}/",
        "comments": comments,
    }


def fetch(url):
    response = requests.get(
        url, headers={"User-Agent": AGENT}, timeout=25, allow_redirects=False
    )
    if response.status_code != 200:
        raise RuntimeError(f"{url} HTTP {response.status_code}，已停止")
    return response.content


def json_bytes(data):
    """Serialize UTF-8 JSON with LF line endings for reproducible hashes."""
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def collect_top(html_file=None):
    """一次请求获得榜单，保留本项目的元数据与原始响应指纹。"""
    if html_file:
        raw = html_file.read_bytes()
        captured = datetime.fromtimestamp(html_file.stat().st_mtime, timezone.utc)
    else:
        robots = RobotFileParser()
        robots.parse(fetch(HOST + "/robots.txt").decode("utf-8-sig").splitlines())
        if not robots.can_fetch(AGENT, TOP_URL):
            raise RuntimeError("robots.txt 不允许采集榜单，已停止")
        time.sleep(max(5, robots.crawl_delay(AGENT) or 0))
        raw = fetch(TOP_URL)
        captured = datetime.now(timezone.utc)
    rows = BeautifulSoup(raw.decode("utf-8-sig"), "html.parser").select(
        "ol.grid_view .item"
    )
    wanted = {mid for _, mid, _, _ in PAGES}
    selected = []
    for row in rows:
        url = row.select_one(".hd a")["href"]
        match = re.fullmatch(re.escape(HOST) + r"/subject/(\d+)/", url)
        if not match or int(match[1]) not in wanted:
            continue
        mid = int(match[1])
        release = list(row.select_one(".bd p").stripped_strings)[-1]
        year, _, genres = release.split("/")
        selected.append(
            {
                "id": mid,
                "url": url,
                "title": clean(row.select_one(".title").get_text()),
                "year": int(year.strip()),
                "tags": list(dict.fromkeys(genres.split())),
                "score": float(row.select_one(".rating_num").get_text()),
            }
        )
    if len(selected) != len(wanted) or {m["id"] for m in selected} != wanted:
        raise ValueError("榜单未完整覆盖选片或出现重复条目，请检查页面和选片")
    return {
        "source_url": TOP_URL,
        "captured_utc": captured.isoformat(timespec="seconds"),
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "source_size_bytes": len(raw),
        "listed_count": len(rows),
        "movies": selected,
    }


def merge_top(data, listing):
    mid = data["id"]
    if any(data[key] != listing[key] for key in ("id", "url", "title", "year")):
        raise ValueError(f"{mid} 榜单与详情身份不一致")
    if set(data["tags"]) != set(listing["tags"]):
        raise ValueError(f"{mid} 类型变化，需先核对")
    if not 0 < listing["score"] <= 10:
        raise ValueError(f"{mid} 豆瓣评分无效")
    for key in ("title", "year", "tags", "score", "url"):
        data[key] = listing[key]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--html-dir", type=Path, help="存放 douban-N.html 的本地存档目录")
    mode.add_argument(
        "--fetch-top", action="store_true", help="直采豆瓣榜单首页，单独保存快照"
    )
    mode.add_argument(
        "--top-html", type=Path, help="从保存的榜单原始响应提取快照，时间取文件修改时间"
    )
    cli.add_argument(
        "--snapshot", type=Path, default=HERE / "top250.json", help="用于合并的榜单快照"
    )
    mode.add_argument(
        "--live", action="store_true", help="仅在获准时直采，写入单独的待复核文件"
    )
    cli.add_argument("--output", type=Path, help="指定输出文件，便于独立重放核对")
    cli.add_argument(
        "--audit", type=Path, help="同时输出来源哈希、字段完整性和短评选择的审计清单"
    )
    args = cli.parse_args()
    movies_path = (HERE / "movies.json").resolve()
    snapshot_paths = {(HERE / "top250.json").resolve(), args.snapshot.resolve()}
    audit_path = (HERE / "crawl_audit.json").resolve()
    if args.fetch_top or args.top_html:
        if args.audit:
            cli.error("榜单快照已包含请求指纹，无需另设 --audit")
        target = args.output or HERE / "top250.fresh.json"
        if target.resolve() in snapshot_paths | {movies_path, audit_path} or (
            args.top_html and target.resolve() == args.top_html.resolve()
        ):
            cli.error("请选择独立文件保存待复核的榜单快照")
        snapshot = collect_top(args.top_html)
        target.write_bytes(json_bytes(snapshot))
        print(
            snapshot["listed_count"],
            "条中选取",
            len(snapshot["movies"]),
            "部，已写入",
            target,
        )
        return
    path = args.output or HERE / ("movies.fresh.json" if args.live else "movies.json")
    if path.resolve() in snapshot_paths | {audit_path}:
        cli.error("请勿覆盖榜单快照或审计清单")
    if args.live and path.resolve() == movies_path:
        cli.error("直采结果必须写入单独的待复核文件")
    if args.audit and args.audit.resolve() in snapshot_paths | {
        path.resolve(),
        movies_path,
    }:
        cli.error("清单路径与数据文件冲突")
    if args.live and args.audit and args.audit.resolve() == audit_path:
        cli.error("直采结果须另存清单")
    if args.live:
        robots = RobotFileParser()
        robots.parse(fetch(HOST + "/robots.txt").decode("utf-8-sig").splitlines())
    else:
        snapshot = json.loads(args.snapshot.read_text(encoding="utf-8-sig"))
        listing = {m["id"]: m for m in snapshot["movies"]}
        if (
            snapshot["source_url"] != TOP_URL
            or len(listing) != len(snapshot["movies"])
            or set(listing) != {mid for _, mid, _, _ in PAGES}
        ):
            raise ValueError("榜单快照来源、选片或唯一性校验失败")
    results = []
    pages = []
    for index, (number, mid, summary, notes) in enumerate(PAGES):
        name = f"douban-{number}.html"
        url = f"{HOST}/subject/{mid}/" if args.live else ARCHIVE + name
        if args.html_dir:
            raw_html = (args.html_dir / name).read_bytes()
        else:
            if args.live and not robots.can_fetch(AGENT, url):
                raise RuntimeError("robots.txt 不允许采集，已停止")
            if index or args.live:
                time.sleep(max(5, robots.crawl_delay(AGENT) or 0) if args.live else 1)
            raw_html = fetch(url)
        data = parse(raw_html.decode("utf-8-sig"))
        field_presence = {key: bool(value) for key, value in data.items()}
        valid_comment_count = len(data["comments"])
        if (
            data["id"] != mid
            or not all(field_presence.values())
            or valid_comment_count < 2
        ):
            raise ValueError(f"{number} 资料不完整或 ID 不符")
        detail_score = data["score"]
        if args.live:
            data["comments"] = data["comments"][:2]
        else:
            merge_top(data, listing[mid])
            selected = []
            for stars, prefix, paraphrase in notes:
                match = next(
                    (
                        r
                        for r in data["comments"]
                        if r["stars"] == stars and r["text"].startswith(prefix)
                    ),
                    None,
                )
                if not match:
                    raise ValueError(f"{mid} 短评与存档不匹配，请重新核对")
                selected.append({"stars": match["stars"], "text": paraphrase})
            data.update(summary=summary, comments=selected)
        results.append(data)
        pages.append(
            {
                "source_file": name,
                "source_url": url,
                "source_sha256": hashlib.sha256(raw_html).hexdigest(),
                "source_size_bytes": len(raw_html),
                "douban_url": data["url"],
                "detail_score": detail_score,
                "import_score": data["score"],
                "source_field_presence": field_presence,
                "valid_comment_count": valid_comment_count,
                "selected_comment_count": len(data["comments"]),
                "selected_stars": [comment["stars"] for comment in data["comments"]],
            }
        )
    output = json_bytes(results)
    path.write_bytes(output)
    if args.audit:
        audit = {
            "schema_version": 2,
            "source": "live" if args.live else "douban_top250_and_archived_details",
            "listing_sha256": None
            if args.live
            else hashlib.sha256(json_bytes(snapshot)).hexdigest(),
            "archive_revision": None if args.live else REV,
            "pages": pages,
            "output": {
                "encoding": "UTF-8",
                "line_endings": "LF",
                "sha256": hashlib.sha256(output).hexdigest(),
                "size_bytes": len(output),
                "movie_count": len(results),
                "comment_count": sum(len(movie["comments"]) for movie in results),
            },
        }
        args.audit.write_bytes(json_bytes(audit))
    print(len(results), path.name)


if __name__ == "__main__":
    main()
