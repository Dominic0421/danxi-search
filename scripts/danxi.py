"""Search DanXi forum floors and Danke reviews. Use with Python 3.10+."""
import argparse
from datetime import datetime, timezone
from itertools import zip_longest
import json
import os
import re
from pathlib import Path
import sys
import tempfile
import unicodedata
import session_dx
from session_dx import Client, Problem, login, vault
from name_dx import Person

CONFIG = Path(os.environ["LOCALAPPDATA"]) / "danxi-search" / "blocked.json"
SIZE = 10
SCHEMA = "服务响应结构与预期不符，未将本次请求视为空结果。"


def norm(text):
    return unicodedata.normalize("NFKC", text).casefold().strip()


def unique(words):
    out = {}
    for word in words:
        out.setdefault(norm(word), word.strip())
    return list(out.values())


def blocklist(tags=False):
    path = CONFIG.with_name("blocked-tags.json") if tags else CONFIG
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, list) and all(isinstance(w, str) and norm(w) for w in data):
            return unique(data)
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        pass
    raise Problem(f"无法读取屏蔽列表，请检查 {path}。")


def change_blocks(action, words, tags=False):
    path = CONFIG.with_name("blocked-tags.json") if tags else CONFIG
    current = blocklist(tags)
    if action == "list":
        return {"tags" if tags else "words": current}
    if action == "add":
        updated = unique(current + words)
    else:
        removed = set(map(norm, words))
        updated = [w for w in current if norm(w) not in removed]
    CONFIG.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=CONFIG.parent, delete=False) as tmp:
        json.dump(updated, tmp, ensure_ascii=False)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    return {"count": len(updated), "changed": abs(len(current) - len(updated))}


class Match:
    def __init__(self, args):
        self.words = list(map(norm, unique(args.include)))
        self.blocks = set(map(norm, args.exclude + ([] if args.ignore_saved else blocklist())))
        self.any = args.match == "any"

    def accepts(self, text, context=""):
        content = norm(text)
        if any(w in content or w in norm(context) for w in self.blocks):
            return False
        return not self.words or (any if self.any else all)(w in content for w in self.words)


def rows(data):
    if not isinstance(data, list) or any(not isinstance(r, dict) for r in data):
        raise Problem(SCHEMA)
    return data


def number(obj, key):
    value = obj.get(key)
    if type(value) is not int or value < 0:
        raise Problem(SCHEMA)
    return value


def list_tags(client, args):
    query = norm(args.query or "")
    results = []
    for tag in rows(client.get("forum", "/tags")):
        name = tag.get("name")
        if isinstance(name, str) and norm(name) and query in norm(name):
            results.append(dict(name=name, tag_id=tag.get("tag_id", tag.get("id")),
                                temperature=tag.get("temperature")))
    results.sort(key=lambda item: -(item["temperature"] or 0))
    end = args.offset + args.limit
    return dict(total=len(results), offset=args.offset, items=results[args.offset:end],
                next_offset=end if end < len(results) else None)


def tag_names(post):
    if "tags" not in post:
        raise Problem("缺少帖子标签，无法判断筛选条件。")
    names = [tag.get("name") for tag in rows(post["tags"])]
    if not all(isinstance(name, str) for name in names):
        raise Problem(SCHEMA)
    return unique(name for name in names if norm(name))


class TagFilter:
    """A tag belongs to the whole thread. Never infer it from floor text."""
    def __init__(self, args, stats):
        self.tags = unique(args.tag)
        self.wanted = set(map(norm, self.tags))
        saved = [] if args.ignore_saved_tags else blocklist(tags=True)
        self.blocked = set(map(norm, saved + args.exclude_tag))
        self.any = args.tag_match == "any"
        self.active = bool(self.wanted or self.blocked)
        self.cache = {}
        self.stats = stats
        if self.active:
            stats.update(tag_lookups=0, unavailable_posts=0, tag_filtered=0)
            if self.wanted & self.blocked:
                stats["tag_conflict"] = [t for t in self.tags if norm(t) in self.blocked]

    def accepts(self, names):
        values = set(map(norm, names))
        if self.blocked & values:
            return False
        return not self.wanted or (bool(self.wanted & values) if self.any
                                   else self.wanted <= values)

    def lookup(self, client, hid):
        if hid not in self.cache:
            self.stats["tag_lookups"] += 1
            try:
                post = client.get("forum", f"/holes/{hid}")
            except session_dx.UnavailablePost:
                post = None
            if post is not None and number(post, "hole_id") != hid:
                raise Problem(SCHEMA)
            if post is None or post.get("hidden") or post.get("time_deleted"):
                self.stats["unavailable_posts"] += 1
                self.cache[hid] = None
            else:
                self.cache[hid] = tag_names(post)
        return self.cache[hid]


def floor_pages(client, keyword, hole, pages, stats, tag=None):
    offset = 0
    cursor = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    for _ in range(pages):
        if hole:
            batch = rows(client.get("forum", f"/holes/{hole}/floors", offset=offset, size=SIZE))
        elif keyword:
            batch = rows(client.get("forum", "/floors/search", search=keyword,
                                    offset=offset, size=SIZE, accurate="true"))
        else:
            params = dict(start_time=cursor, length=SIZE, order="time_created")
            if tag:
                params["tag"] = tag
            batch = rows(client.get("forum", "/holes", **params))
        stats["pages_read"] += 1
        offset += len(batch)
        if not keyword and not hole:
            if batch:
                cursor = batch[-1].get("time_created")
            page = []
            for post in batch:
                floor = (post.get("floors") or {}).get("first_floor")
                if floor and not post.get("hidden") and not post.get("time_deleted"):
                    if "hole_id" in post and post["hole_id"] != floor.get("hole_id"):
                        raise Problem(SCHEMA)
                    page.append((floor, post))
            yield page
        else:
            yield [(floor, None) for floor in batch]
        if len(batch) < SIZE:
            return
        if not cursor:
            raise Problem(SCHEMA)
    stats["bounded"] = True


def tree(client, args, match, stats):
    words = unique(args.include)
    tags = TagFilter(args, stats)
    person = Person(args.name, args.initials) if args.name or args.initials else None
    if person:
        stats["name_matches"] = {"full_name": 0, "initials": 0}
        stats["initials"] = person.forms
        if person.warning:
            stats["warning"] = person.warning
    if not words and not args.hole and not person:
        stats["scope"] = "标签下的近期主楼" if tags.tags else "最近的主楼"
        seeds = [t for t in tags.tags if norm(t) not in tags.blocked] if tags.any else tags.tags[:1]
        streams = [floor_pages(client, None, None, args.pages, stats, name)
                   for name in seeds or [None]]
    elif args.hole:
        stats["scope"] = f"树洞 #{args.hole} 内的主楼和回复"
        streams = [floor_pages(client, None, args.hole, args.pages, stats)]
    else:
        stats["scope"] = "关键词检索返回的主楼和回复"
        seeds = person.seeds if person else (words if match.any else words[:1])
        if person:
            stats["scope"] = "人名检索返回的主楼和回复，缩写仅作候选"
        streams = [floor_pages(client, word, None, args.pages, stats) for word in seeds]
    if tags.wanted and (tags.wanted <= tags.blocked or
                        (not tags.any and tags.wanted & tags.blocked)):
        return
    if args.hole and tags.active:
        names = tags.lookup(client, args.hole)
        if names is None or not tags.accepts(names):
            stats["post_excluded"] = True
            return
    seen = set()
    for batches in zip_longest(*streams, fillvalue=()):
        for group in zip_longest(*batches):
            for pair in group:
                if pair is None:
                    continue
                item, post = pair
                if item.get("deleted"):
                    continue
                fid = number(item, "floor_id")
                if fid in seen:
                    continue
                seen.add(fid)
                stats["scanned"] += 1
                text = item.get("content")
                if not isinstance(text, str):
                    raise Problem(SCHEMA)
                if not text.strip() or not match.accepts(text):
                    continue
                if person:
                    form = person.match(text)
                    if not form:
                        continue
                hid = number(item, "hole_id")
                if args.hole and hid != args.hole:
                    raise Problem(SCHEMA)
                result = dict(hole_id=hid, floor_id=fid, time=item.get("time_created"), content=text)
                if tags.active:
                    names = tag_names(post) if post is not None else tags.lookup(client, hid)
                    if names is None or not tags.accepts(names):
                        stats["tag_filtered"] += 1
                        continue
                    result["tags"] = names
                elif post is not None and isinstance(post.get("tags"), list):
                    result["tags"] = tag_names(post)
                if person:
                    result["name_match"] = form
                    stats["name_matches"][form] += 1
                yield result


def has_teacher(names, target):
    target, names = norm(target), norm(names)
    for part in re.split(r"[,、;|/＆&\n]+", names):
        name = re.sub(r"\([^()]*\)", "", part).strip()
        if name == target or target in name.split():
            return True
    return False


def reviews(client, args, match, stats):
    seen, groups = set(), set()
    stats.update(scope="匹配课程下的评价标题和正文", groups_read=0)
    for page in range(1, args.pages + 1):
        found = client.get("danke", "/v3/course_groups/search",
                           query=args.course or args.teacher, page=page, page_size=SIZE)
        stats["pages_read"] += 1
        hits = rows(found.get("items"))
        for summary in hits:
            gid = number(summary, "id")
            if gid in groups:
                continue
            groups.add(gid)
            if summary.get("review_count") == 0:
                continue
            if stats["groups_read"] >= args.groups:
                stats["bounded"] = True
                return
            detail = client.get("danke", f"/v3/course_groups/{gid}")
            stats["groups_read"] += 1
            courses = sorted(rows(detail.get("course_list")),
                             key=lambda c: (c.get("year") or 0, c.get("semester") or 0), reverse=True)
            for course in courses:
                teachers = course.get("teachers") or ""
                if args.teacher and not has_teacher(teachers, args.teacher):
                    continue
                name = course.get("name") or detail.get("name") or summary.get("name") or ""
                code = course.get("code") or detail.get("code") or summary.get("code") or ""
                for review in rows(course.get("review_list") or []):
                    if review.get("deleted"):
                        continue
                    rid = number(review, "id")
                    if rid in seen:
                        continue
                    seen.add(rid)
                    stats["scanned"] += 1
                    title, text = review.get("title") or "", review.get("content") or ""
                    if not title and not text:
                        continue
                    if match.accepts(title + "\n" + text, "\n".join([name, code, teachers])):
                        yield dict(group_id=gid, course_id=course.get("id"), review_id=rid,
                                   course=name, code=code, teachers=teachers, year=course.get("year"),
                                   semester=course.get("semester"), title=title, content=text,
                                   time=review.get("timeCreated") or review.get("time_created"))
        if len(hits) < SIZE:
            return
    stats["bounded"] = True


def search(client, args):
    match = Match(args)
    stats = dict(source=args.command, pages_read=0, scanned=0, bounded=False)
    items = []
    source = tree if args.command == "tree" else reviews
    for row in source(client, args, match, stats):
        items.append(row)
        if len(items) == args.limit:
            stats["bounded"] = True
            break
    stats["returned"] = len(items)
    if args.details:
        stats["items"] = items
    return stats


def clean(value):
    if not norm(value):
        raise argparse.ArgumentTypeError("关键词不能为空")
    return value.strip()


def initials(value):
    letters = re.sub(r"[.· \-]", "", norm(value))
    if not re.fullmatch("[a-z]{2,12}", letters):
        raise argparse.ArgumentTypeError("首字母缩写需要 2 至 12 个英文字母。")
    return letters


def positive(value):
    if int(value) < 1:
        raise argparse.ArgumentTypeError("请输入正整数")
    return int(value)


def parse(argv=None):
    parser = argparse.ArgumentParser(description="旦夕只读检索 · 输出 JSON，默认只显示统计")
    parser.add_argument("--system-proxy", action="store_true", help="遵循系统代理，默认直连")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="无需账号，检查三处服务的 HTTPS 连接")
    commands.add_parser("verify", help="必要时打开登录窗口，各检索一条，仅输出统计")
    for name, desc in [("login","在本机登录"), ("status","检查本机是否已存令牌"),
                       ("logout","清除本机 CLI 令牌")]:
        commands.add_parser(name, help=desc)
    tags = commands.add_parser("tags", help="按热度列出树洞标签，支持按名称查询")
    tags.add_argument("-q", "--query", type=clean, default=None, help="标签名包含的文字")
    tags.add_argument("--offset", type=int, default=0, help="跳过前几项")
    tags.add_argument("--limit", type=positive, default=20, help="默认列出 20 项")
    for name, desc in (("block", "管理常用屏蔽词"), ("block-tag", "管理树洞常用屏蔽标签")):
        blocks = commands.add_parser(name, help=desc).add_subparsers(dest="action", required=True)
        blocks.add_parser("list").set_defaults(words=[])
        for action in ("add", "remove"):
            blocks.add_parser(action).add_argument("words", nargs="+", type=clean)
    for name, desc in [("tree", "树洞主楼和回复"), ("reviews", "蛋壳课评")]:
        sub = commands.add_parser(name, help=desc, description=desc)
        sub.add_argument("-i","--include", type=clean, action="append", default=[], help="包含词，可重复")
        sub.add_argument("-x","--exclude", type=clean, action="append", default=[], help="临时屏蔽词，可重复")
        sub.add_argument("--match", choices=["all", "any"], default="all")
        sub.add_argument("--ignore-saved", action="store_true", help="本次忽略常用屏蔽词")
        sub.add_argument("--limit", type=positive, default=20, help="最多返回的匹配数，默认 20")
        sub.add_argument("--pages", type=positive, help="每个检索词或课程查询最多读取的页数")
        sub.add_argument("--details", action="store_true", help="包含命中明细，供汇总或回查")
        if name == "tree":
            sub.add_argument("--name", type=clean, help="同时检索全名与拼音首字母，不加称谓")
            sub.add_argument("--initials", type=initials, action="append", default=[],
                             help="指定首字母，可重复，覆盖自动推断，也可单独使用")
            sub.add_argument("--hole", type=positive, help="限定树洞编号")
            sub.add_argument("-t", "--tag", type=clean, action="append", default=[],
                             help="精确匹配帖子标签，可重复")
            sub.add_argument("--tag-match", choices=["all", "any"], default="all",
                             help="多个标签默认同时包含，any 表示任选其一")
            sub.add_argument("--exclude-tag", type=clean, action="append", default=[],
                             help="本次屏蔽标签，可重复，命中任一则排除整帖")
            sub.add_argument("--ignore-saved-tags", action="store_true",
                             help="本次忽略常用屏蔽标签，保留关键词屏蔽")
        else:
            sub.add_argument("--course", type=clean, help="课程名或代码")
            sub.add_argument("--teacher", type=clean, help="按授课教师筛选")
            sub.add_argument("--groups", type=positive, default=10, help="最多读取的课程组详情数")
    args = parser.parse_args(argv)
    if args.command == "tags" and args.offset < 0:
        parser.error("--offset 不能为负数。")
    if args.command == "reviews" and not (args.course or args.teacher):
        parser.error("评教检索需要 --course 或 --teacher。")
    if args.command in ("tree", "reviews"):
        args.pages = args.pages or max(5, (args.limit + SIZE - 1) // SIZE)
    return args


def main(args):
    session_dx.DIRECT = not args.system_proxy
    if args.command == "check":
        return {"direct": session_dx.DIRECT, "https": session_dx.connectivity()}
    if args.command == "verify":
        if not vault():
            login()
        client = Client()
        results = {}
        for query in (["tree", "-i", "期末"], ["reviews", "--course", "高等数学", "--groups", "2"]):
            try:
                options = parse(query + ["--limit", "1", "--pages", "1"])
                results[query[0]] = search(client, options)
            except Problem as error:
                results[query[0]] = {"error": str(error)}
        return results
    if args.command in ("block", "block-tag"):
        return change_blocks(args.action, args.words, tags=args.command == "block-tag")
    if args.command == "tags":
        return list_tags(Client(), args)

    if args.command == "login":
        login()
        return {"logged_in": True}
    if args.command == "logout":
        vault("clear")
        return {"stored": False}
    if args.command == "status":
        return {"stored": bool(vault())}
    return search(Client(), args)


if __name__ == "__main__":
    try:
        result = main(parse())
        print(json.dumps(result, ensure_ascii=False))
        if any(isinstance(value, dict) and "error" in value for value in result.values()):
            sys.exit(1)
    except (Problem, OSError, KeyError, AttributeError, TypeError, ValueError) as exc:
        msg = str(exc) if isinstance(exc, Problem) else (
            "无法访问本机配置文件。" if isinstance(exc, OSError) else SCHEMA)
        print(json.dumps({"error": msg}, ensure_ascii=False))
        sys.exit(1)
