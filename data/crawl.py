"""Parse a small fixed selection of archived Douban pages, or fetch allowed public pages."""

import argparse
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
HOST = "https://movie.douban.com"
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
    meta = json.loads(
        page.select_one('script[type="application/ld+json"]').string, strict=False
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
        star = re.search(r"allstar([1-5])0", " ".join(mark["class"]))
        text = clean(body.get_text())
        if star and text and not text.startswith("@20"):
            comments.append({"stars": int(star[1]), "text": text})
    return {
        "id": mid,
        "title": clean(page.select_one('[property="v:itemreviewed"]').get_text()).split(
            " "
        )[0],
        "year": int(re.search(r"\d{4}", page.select_one(".year").text)[0]),
        "director": " / ".join(directors),
        "tags": tags,
        "summary": clean(page.select_one('[property="v:summary"]').get_text()),
        "score": float(page.select_one(".rating_num").text),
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


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--html-dir", type=Path, help="存放 douban-N.html 的本地存档目录")
    mode.add_argument(
        "--live", action="store_true", help="仅在获准时直采，写入单独的待复核文件"
    )
    cli.add_argument("--output", type=Path, help="指定输出文件，便于独立重放核对")
    cli.add_argument(
        "--audit", type=Path, help="同时输出来源哈希、字段完整性和短评选择的审计清单"
    )
    args = cli.parse_args()
    path = args.output or HERE / ("movies.fresh.json" if args.live else "movies.json")
    if args.live and path.resolve() == (HERE / "movies.json").resolve():
        cli.error("直采结果必须写入单独的待复核文件")
    if args.audit and args.audit.resolve() == path.resolve():
        cli.error("输出文件与审计清单不能是同一文件")
    if args.live:
        robots = RobotFileParser()
        robots.parse(fetch(HOST + "/robots.txt").decode("utf-8-sig").splitlines())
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
        if args.live:
            data["comments"] = data["comments"][:2]
        else:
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
            "schema_version": 1,
            "source": "live" if args.live else "archive",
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
