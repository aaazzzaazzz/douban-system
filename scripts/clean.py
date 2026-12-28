"""第三轮。仅读取一份采集 JSON，离线生成清洗数据、质量报告和拒绝清单。"""
import argparse
import hashlib
import json
import math
import re
from collections import Counter
from datetime import date, datetime, timezone
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory

OUTPUTS = ("movies.json", "quality_report.json", "rejected_records.json")
REQUIRED = ("douban_id", "title", "year_or_date", "directors", "genres", "summary",
            "douban_rating", "rating_scale", "comments", "source_url", "source_mode",
            "captured_at", "time_basis", "sha256")
CONTACT = re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}|(?<!\d)1[3-9]\d{9}(?!\d)"
                     r"|https?://(?:\w+\.)?douban\.com/people/|(?:微信|QQ)\s*[:：]", re.I)


def ident(value):
    if type(value) not in (str, int) or not re.fullmatch(r"[1-9][0-9]*", str(value).strip()):
        raise ValueError("ID 应为无前导零的正整数")
    return str(value).strip()


class PlainText(HTMLParser):
    """仅解释带标记的文本。保留段落分隔，忽略脚本、样式及标签属性。"""
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden = True
        elif tag in ("br", "div", "p", "li", "section"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = False
        elif tag in ("div", "p", "li", "section"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def tidy(value, *, multiline=False):
    if not isinstance(value, str):
        raise ValueError("应为文本")
    if re.search(r"&lt;/?(?:br|p|span|div|b|i|strong|a|script|style)\b", value, re.I):
        value = unescape(value)
    if re.search(r"<(?:/?[a-zA-Z][\w:-]*(?:\s[^>]*)?/?|!--.*?--)>", value, re.S):
        parser = PlainText()
        parser.feed(value)
        parser.close()
        if parser.hidden:
            raise ValueError("未闭合的脚本或样式")
        value = "".join(parser.parts)
    elif re.search(r"&(?:#\d+|#x[\da-fA-F]+|[A-Za-z]+);", value):
        value = unescape(value)
    if "\ufffd" in value or "锟斤拷" in value:
        raise ValueError("疑似乱码")
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b\ufeff]", "", value)
    if multiline:
        lines = [" ".join(line.split()) for line in value.splitlines()]
        value = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    else:
        value = " ".join(value.split())
    if not value:
        raise ValueError("正文或字段为空")
    return value


def labels(values):
    if not isinstance(values, list):
        raise ValueError("应为数组")
    names = {}
    for item in values:
        if item is None or (isinstance(item, str) and not item.strip(" \r\n\t\u200b\ufeff").strip()):
            continue
        names[tidy(item)] = None
    if not names:
        raise ValueError("至少需要一个有效值")
    return list(names)


def year_of(value):
    """同一发行字段有多项明确日期时取最早年份，任一无法识别就交人工复核。"""
    values = value if isinstance(value, list) else [value]
    years = []
    for item in values:
        s = str(item).strip()
        if re.fullmatch(r"\([0-9]{4}\)|[0-9]{4}", s):
            year = int(s.strip("()"))
        elif re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:\([^()]+\))?", s):
            year = date.fromisoformat(s[:10]).year
        else:
            raise ValueError("无法识别的年份或发行日期")
        if not 1888 <= year <= date.today().year:
            raise ValueError("年份超出已上映电影的核验范围")
        years.append(year)
    if not years:
        raise ValueError("没有可用年份")
    return min(years)


def rating(score, scale):
    for n in (score, scale):
        if type(n) not in (str, int, float) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", str(n).strip()):
            raise ValueError("评分或量表不是有效数值")
    number = float(score)
    if float(scale) != 10 or not math.isfinite(number) or not 0 < number <= 10:
        raise ValueError("要求十分制且 0 < 评分 ≤ 10")
    return number


def timestamp(value):
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d\d-\d\d[T ]\d\d:\d\d", value.strip()):
        raise ValueError("缺少完整采集时间")
    try:
        t = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise ValueError("采集时间格式错误") from exc
    if t.tzinfo is None or t > datetime.now(timezone.utc):
        raise ValueError("时间无时区或晚于当前时间")
    return t.astimezone(timezone.utc).isoformat()


def metadata(m, mid):
    url = m.get("source_url")
    if url not in (f"https://movie.douban.com/subject/{mid}/", f"https://movie.douban.com/subject/{mid}"):
        raise ValueError("source_url 与电影 ID 不一致或有额外参数")
    if m.get("source_mode") not in ("online", "offline"):
        raise ValueError("source_mode 无效")
    if m.get("time_basis") not in ("confirmed_file_mtime", "user_provided", "existing_sidecar",
                                   "request_time", "response_time"):
        raise ValueError("time_basis 缺失或无法识别")
    if not isinstance(m.get("sha256"), str) or not re.fullmatch("[a-fA-F0-9]{64}", m["sha256"]):
        raise ValueError("sha256 缺失或格式错误")
    result = {k: m[k] for k in ("source_url", "source_mode", "time_basis", "sha256")}
    result["captured_at"] = timestamp(m.get("captured_at"))
    if "comment_source" in m:
        extra = m["comment_source"]
        if (not isinstance(extra, dict) or extra.get("url") != url.rstrip("/") + "/comments/"
                or not re.fullmatch("[a-fA-F0-9]{64}", str(extra.get("sha256", "")))):
            raise ValueError("短评页来源无效")
        result["comment_source"] = {"url": extra["url"], "sha256": extra["sha256"],
                                    "captured_at": timestamp(extra.get("captured_at"))}
    return result


def normalize(m):
    mid = ident(m.get("douban_id"))
    try:
        title = tidy(m.get("title"))
    except ValueError as exc:
        raise ValueError(f"title 无效或缺失，{exc}") from exc
    original = None
    status = "unsplit"
    # 不能从语言或空格推断原名。仅采信另有明确原名且能与标题末尾核对的输入。
    if m.get("original_title"):
        original = tidy(m["original_title"])
        prefix = title.removesuffix(" " + original)
        if prefix == title or not re.search(r"[\u3400-\u9fff]", prefix):
            raise ValueError("独立原名与标题不能可靠对应")
        title, status = prefix, "explicit"
    result = dict(douban_id=mid, title=title, raw_title=m["title"], original_title=original,
                  title_status=status)
    for key, output, fn in (("year_or_date", "release_year", year_of),
                            ("directors", "directors", labels), ("genres", "genres", labels),
                            ("summary", "summary", lambda v: tidy(v, multiline=True))):
        try:
            result[output] = fn(m.get(key))
        except (ValueError, OverflowError) as exc:
            raise ValueError(f"{key} 无效或缺失，{exc}") from exc
    result["douban_rating"] = rating(m.get("douban_rating"), m.get("rating_scale"))
    result["rating_scale"] = 10
    result["comments"] = []
    result.update(metadata(m, mid))
    return result


def as_list(v):
    return v if isinstance(v, list) else []


def present(v):
    if isinstance(v, list):
        return any(present(x) for x in v)
    return v is not None and (not isinstance(v, str) or bool(v.strip()))


def invalid(fn, *args):
    try:
        fn(*args)
        return False
    except (ValueError, OverflowError):
        return True


def metrics(records, *, cleaned=False):
    rows = [r if isinstance(r, dict) else {} for r in records]
    parts = [c if isinstance(c, dict) else {} for r in rows for c in as_list(r.get("comments"))]
    ids = [ident(r.get("douban_id")) for r in rows if not invalid(ident, r.get("douban_id"))]
    cids = [ident(c.get("source_id")) for c in parts if not invalid(ident, c.get("source_id"))]
    year_key = "release_year" if cleaned else "year_or_date"
    fields = [year_key if key == "year_or_date" else key for key in REQUIRED]
    missing = {k: sum(not present(r.get(k)) for r in rows) for k in fields}
    for k in ("source_id", "text"):
        missing["comments." + k] = sum(not present(c.get(k)) for c in parts)
    def names(field):
        return [[s for s in as_list(r.get(field)) if isinstance(s, str) and s.strip()] for r in rows]
    directors, genres = names("directors"), names("genres")
    counts = Counter(g for group in genres for g in set(group))
    return dict(movies=len(rows), unique_movie_ids=len(set(ids)), duplicate_movies=len(ids)-len(set(ids)),
                comments=len(parts), unique_comment_ids=len(set(cids)), duplicate_comments=len(cids)-len(set(cids)),
                unique_director_names=len({n for group in directors for n in group}),
                director_links=sum(map(len, directors)), unique_genres=len(counts),
                genre_links=sum(map(len, genres)), genre_counts=dict(sorted(counts.items())),
                missing_fields=sum(missing.values()), missing_by_field=missing,
                invalid_ratings=sum(invalid(rating, r.get("douban_rating"), r.get("rating_scale")) for r in rows),
                invalid_years=sum(invalid(year_of, r.get(year_key)) for r in rows),
                empty_genres=sum(not present(g) for r in rows for g in as_list(r.get("genres"))),
                no_directors=directors.count([]), no_comments=sum(not as_list(r.get("comments")) for r in rows))


RULES = {
    "douban_id": "统一为十进制字符串",
    "title": "规范空白或按独立原名拆分",
    "year_or_date": "转换为整数 release_year，多项明确日期取最早年份",
    "directors": "规范姓名，片内按首次出现顺序去空去重",
    "genres": "规范类型，片内按首次出现顺序去空去重",
    "summary": "去标记、异常字符和冗余空白，保留段落",
    "douban_rating": "转为十分制浮点数",
    "rating_scale": "原量表转整数",
    "comments": "仅保留来源 ID 和正文，规范格式，排除重复或异常项",
    "captured_at": "等价转换为 UTC ISO 8601",
    "comment_source": "核对独立短评页时间和来源，去除其他属性",
}


def clean(records):
    """冲突按源文件顺序取首条有效记录。仅已接受的电影才能占用短评 ID。"""
    if not isinstance(records, list) or not records:
        raise ValueError("输入必须是非空电影数组")
    kept, owners = {}, {}
    rejected, duplicates, changes, checks = [], [], [], []
    for index, raw in enumerate(records, 1):
        m = raw if isinstance(raw, dict) else {}
        ref = {"row": index, "douban_id": None}
        try:
            ref["douban_id"] = ident(m.get("douban_id"))
            movie = normalize(m)
        except (ValueError, OverflowError) as exc:
            rejected.append({**ref, "kind": "movie", "reason": str(exc)})
            continue
        mid = movie["douban_id"]
        local = {}
        for pos, c in enumerate(as_list(m.get("comments")), 1):
            item = {**ref, "kind": "comment", "position": pos}
            try:
                if not isinstance(c, dict):
                    raise ValueError("短评不是对象")
                cid = ident(c.get("source_id"))
                item["source_id"] = cid
                for k in ("movie_id", "douban_id"):
                    if k in c and ident(c[k]) != mid:
                        raise ValueError("短评标注的所属电影不匹配")
                body = tidy(c.get("text"), multiline=True)
                if CONTACT.search(body):
                    raise ValueError("短评疑似含联系方式，需人工核实")
                if cid in local:
                    if local[cid] != body:
                        raise ValueError("同一短评 ID 的正文冲突")
                    duplicates.append({**item, "reason": "片内同 ID 同正文"})
                    continue
                if cid in owners and owners[cid] != (mid, body):
                    raise ValueError("短评 ID 的电影归属或正文冲突")
                local[cid] = body
            except ValueError as exc:
                rejected.append({**item, "reason": str(exc)})
        movie["comments"] = [{"source_id": k, "text": v} for k, v in local.items()]
        if mid in kept:
            different = [k for k in movie.keys() | kept[mid].keys() if movie.get(k) != kept[mid].get(k)]
            if different:
                rejected.append({**ref, "kind": "movie", "reason": "同电影 ID 字段冲突",
                                 "conflicting_fields": sorted(different)})
            else:
                duplicates.append({**ref, "kind": "movie", "reason": "同 ID 同内容"})
            continue
        if not local:
            rejected.append({**ref, "kind": "movie", "reason": "comments 无可用短评"})
            continue
        kept[mid] = movie
        owners.update({k: (mid, v) for k, v in local.items()})
        for key, reason in RULES.items():
            before = m.get(key)
            after = movie.get("release_year" if key == "year_or_date" else key)
            if type(before) is not type(after) or before != after:
                changes.append({**ref, "field": key, "reason": reason})
        checks.append({**ref, "title_status": movie["title_status"],
                       "summary_chars_before": len(m["summary"]), "summary_chars_after": len(movie["summary"]),
                       "summary_identical": m["summary"] == movie["summary"],
                       "director_count": len(movie["directors"]), "genre_count": len(movie["genres"]),
                       "comment_chars": {k: len(v) for k, v in local.items()},
                       "complete": not metrics([movie], cleaned=True)["missing_fields"]})
    movies = list(kept.values())
    report = dict(before=metrics(records), after=metrics(movies, cleaned=True),
                  rejected_records=len(rejected), rejected_movies=sum(x["kind"] == "movie" for x in rejected),
                  rejected_comments=sum(x["kind"] == "comment" for x in rejected),
                  duplicates_removed=duplicates, modified_field_count=len(changes),
                  modified_by_field=dict(Counter(x["field"] for x in changes)),
                  changes=changes, per_movie=checks)
    return movies, report, rejected


def encode(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def run(source, output, expected=None):
    source, output = Path(source).resolve(), Path(output).resolve()
    for name in OUTPUTS:
        target = output / name
        if target.exists() and not target.is_file():
            raise ValueError("输出目标不是普通文件")
        if source == target.resolve() or target.is_symlink() or (target.exists() and target.samefile(source)):
            raise ValueError("禁止覆盖原始文件或通过链接输出")
    raw = source.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if expected is not None and digest != expected.lower():
        raise ValueError(f"输入 SHA-256 不一致，实际为 {digest}，未写入")
    movies, report, rejected = clean(json.loads(raw.decode("utf-8-sig")))
    data = encode(movies)
    report.update(input_sha256=digest, movies_sha256=hashlib.sha256(data).hexdigest())
    payloads = (data, encode(report), encode(rejected))
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as folder:
        for name, content in zip(OUTPUTS, payloads):
            (Path(folder) / name).write_bytes(content)
        for name in reversed(OUTPUTS):
            (Path(folder) / name).replace(output / name)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--input", required=True, type=Path, help="单个采集 JSON 文件")
    cli.add_argument("--output-dir", required=True, type=Path, help="清洗结果目录")
    cli.add_argument("--expected-sha256", help="不匹配则停止，不写入文件")
    args = cli.parse_args()
    try:
        report = run(args.input, args.output_dir, args.expected_sha256)
    except (OSError, ValueError) as exc:
        cli.error(str(exc))
    print("input", report["input_sha256"])
    print("movies", report["movies_sha256"])
    print("电影", report["after"]["movies"], "短评", report["after"]["comments"],
          "字段变更", report["modified_field_count"], "拒绝", report["rejected_records"])
    return int(bool(report["rejected_records"]))


if __name__ == "__main__":
    raise SystemExit(main())
