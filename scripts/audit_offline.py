"""第 02.2 轮：只读对照两次离线批次与本地快照，另写验收报告，不改采集结果。"""
import argparse
import hashlib
import json
import random
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from lxml import html

from .collect import ROOT
from .douban_source import BASE, read_ids, save

FIELDS = ("douban_id", "title", "year_or_date", "directors", "genres", "summary",
          "douban_rating", "rating_scale", "comments", "comment_ids",
          "source_url", "captured_at", "source_mode")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def repeated(values):
    return {value: n for value, n in Counter(values).items() if n > 1}


def coverage(movie):
    comments = movie.get("comments") or []
    flags = {key: bool(movie.get(key)) for key in FIELDS}
    flags["comments"] = bool(comments) and all(c.get("text", "").strip() for c in comments)
    flags["comment_ids"] = bool(comments) and all(
        bool(re.fullmatch("[0-9]+", c.get("source_id", ""))) for c in comments)
    for key in ("directors", "genres"):
        flags[key] = flags[key] and all(entry.strip() for entry in movie[key])
    return flags


def node_text(node):
    return " ".join(part.strip() for part in node.itertext() if part.strip())


def inspect_movie(movie, path):
    raw = path.read_bytes()
    markup = raw.decode("utf-8-sig")
    tree = html.fromstring(markup)
    side = read(path.with_suffix(".json"))
    mid = movie["douban_id"]
    url = f"{BASE}/subject/{mid}/"
    digest = hashlib.sha256(raw).hexdigest()
    checks = {}

    def values(expr):
        return [node_text(node) for node in tree.xpath(expr)]

    def prop(name):
        return values(f'//*[@property="v:{name}"]')

    og = tree.xpath('//meta[@property="og:url"]/@content')
    checks["source"] = (url == movie["source_url"] == side["url"]
                        and url in og and movie["source_mode"] == "offline"
                        and side.get("kind") == "detail")
    checks["file_id"] = path.stem == mid == side["douban_id"]
    checks["hash"] = digest == side["sha256"] == movie["sha256"]
    stamp = datetime.fromisoformat(movie["captured_at"])
    checks["time"] = (stamp.tzinfo is not None and side["captured_at"] == movie["captured_at"]
                      and side.get("time_basis") == movie.get("time_basis")
                      and (side.get("time_basis") == "user_provided" or
                           (side.get("time_basis") == "confirmed_file_mtime" and
                            stamp == datetime.fromtimestamp(path.stat().st_mtime, timezone.utc))))
    checks["detail"] = bool(tree.xpath('//*[@id="info"]') and tree.xpath("//h1")
                            and not re.search("安全验证|访问受限|登录豆瓣|验证码|异常请求",
                                              " ".join(values("//title|//h1"))))
    checks["title"] = prop("itemreviewed") == [movie["title"]]
    years = values('//h1/*[@class="year"]')
    dates = tree.xpath('//*[@property="v:initialReleaseDate"]/@content')
    year = re.search(r"\d{4}", movie["year_or_date"])
    checks["year"] = (years == [movie["year_or_date"]] and year is not None
                      and any(date.startswith(year.group()) for date in dates))
    checks["directors"] = values('//*[@id="info"]//a[@rel="v:directedBy"]') == movie["directors"]
    checks["genres"] = prop("genre") == movie["genres"]
    summaries = values('//*[@id="link-report-intra" or @id="link-report"]'
                       '//*[contains(concat(" ",normalize-space(@class)," ")," all ")'
                       ' and contains(concat(" ",normalize-space(@class)," ")," hidden ")]')
    original = summaries or prop("summary")
    checks["summary"] = bool(original and movie["summary"] == original[0]
                             and (summaries or not original[0].rstrip().endswith("...")))
    checks["rating"] = (movie["rating_scale"] == 10 and 0 < movie["douban_rating"] <= 10
                        and prop("average") == [str(movie["douban_rating"])])
    comment_tree = tree
    if "comment_source" in movie:
        extra = movie["comment_source"]
        source = path.with_name(f"{mid}-comments.html")
        checks["comment_source"] = (extra["url"] == url + "comments/" and
                                    source.is_file() and sha(source) == extra["sha256"])
        if checks["comment_source"]:
            comment_tree = html.fromstring(source.read_bytes().decode("utf-8-sig"))
    original_comments = {}
    expanded_comments = []
    for node in comment_tree.xpath('//*[@data-cid and contains(@class, "comment-item")]'):
        cid = node.get("data-cid")
        body = node.xpath('.//span[contains(concat(" ",normalize-space(@class)," ")," full ")'
                          ' and normalize-space(.)]')
        if body:
            expanded_comments.append(cid)
        else:
            body = node.xpath('.//span[@class="short"]')
        if cid.isdecimal() and body and node_text(body[0]):
            original_comments.setdefault(cid, node_text(body[0]))
    found = [(c["source_id"], c["text"]) for c in movie["comments"]]
    checks["comments"] = bool(found and found == list(original_comments.items())[:3])
    payload = json.dumps(movie, ensure_ascii=False)
    checks["encoding"] = not any(ch in payload for ch in ("\ufffd", "锟斤拷", "\\u0000", "ï¿½"))
    checks["privacy"] = not re.search(
        r'/(people|user)/|[\w.+-]+@[\w-]+\.[a-z]{2,}|(?<!\d)1[3-9]\d{9}(?!\d)|'
        r'(?i:cookie|password|sessionid|access_token|nickname|author_id|avatar)\s*"?\s*[:=]', payload)
    checks["no_fixture_markers"] = not any(v in payload for v in
                                          ("合成结构测试", "测试片", "仅供测试", "测试导演", "合成测试页"))
    flags = coverage(movie)
    return {"id": mid, "file": path.name, "bytes": len(raw), "sha256": digest,
            "encoding": "UTF-8", "title": movie["title"], "year": movie["year_or_date"],
            "release_dates": dates, "directors": movie["directors"],
            "genres": movie["genres"], "rating": movie["douban_rating"],
            "rating_scale": movie["rating_scale"], "summary_chars": len(movie["summary"]),
            "summary_source": "expanded" if summaries else "v:summary",
            "comments": len(found), "available_comments": len(original_comments),
            "expanded_comment_ids": [cid for cid, _ in found if cid in expanded_comments],
            "comment_ids": [cid for cid, _ in found], "source": url, "saved": movie["captured_at"],
            "fields": flags, "checks": checks, "passed": all(flags.values()) and all(checks.values())}


def audit(first, second, root=ROOT):
    if first.resolve() == second.resolve():
        raise ValueError("需提供两个独立的离线运行目录")
    candidates = read_ids(root / "scripts/urls.txt")
    raw = root / "data/raw/offline"
    records = read(first / "movies.json")
    report = read(first / "report.json")
    repeat = read(second / "report.json")
    if any(r.get("mode") != "offline" or r.get("requests") for r in (report, repeat)):
        raise ValueError("只核验离线批次")
    paths = [p for p in raw.iterdir() if p.is_file() and p.suffix.lower() in (".htm", ".html")]
    by_hash = {sha(p): p for p in paths}
    ids = [m["douban_id"] for m in records]
    sample = random.SystemRandom().sample(ids, k=min(len(ids), 3))
    rows = [inspect_movie(m, by_hash[m["sha256"]]) for m in records]
    comments = [c for m in records for c in m["comments"]]
    duplicates = {"movie_ids": repeated(ids), "comment_ids": repeated(c["source_id"] for c in comments),
                  "comment_text_hash": repeated(hashlib.sha256(c["text"].encode()).hexdigest() for c in comments),
                  "raw_hash": repeated(sha(p) for p in paths)}
    missing = {field: sum(not row["fields"][field] for row in rows) for field in FIELDS}
    stats = {"candidates": len(candidates), "parsed": report["parsed"], "complete": len(rows),
             "comments": len(comments), "unique_directors": len({d for m in records for d in m["directors"]}),
             "unique_genres": len({v for m in records for v in m["genres"]}),
             "multi_director": sum(len(m["directors"]) > 1 for m in records),
             "multi_genre": sum(len(m["genres"]) > 1 for m in records),
             "missing_fields_in_output": sum(missing.values()),
             "failures": len(report["input_errors"]) + len(report["failures"]),
             "duplicates": {k: sum(n - 1 for n in v.values()) for k, v in duplicates.items()}}
    stable = (sha(first / "movies.json") == sha(second / "movies.json")
              and all(report[k] == repeat[k] for k in ("planned", "coverage", "missing", "failures",
                                                        "input_errors", "parsed", "complete", "comments")))
    result = {"stats": stats, "batches": [first.name, second.name], "stable": stable,
              "movies_sha256": sha(first / "movies.json"), "candidate_ids": candidates,
              "missing_from_output": [mid for mid in candidates if mid not in ids],
              "extra_ids": [mid for mid in ids if mid not in candidates],
              "random_sample": sample, "method": "lxml XPath on original HTML; cross-check all rows",
              "duplicate_details": duplicates, "missing_in_output": missing,
              "input_errors": report["input_errors"], "failures": report["failures"],
              "rows": rows}
    result["checks_passed"] = (stable and len(sample) == 3 and not stats["failures"]
                               and not any(duplicates.values()) and all(r["passed"] for r in rows)
                               and not result["extra_ids"] and not result["missing_from_output"]
                               and len(rows) == report["complete"] and len(comments) == report["comments"])
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("first", type=Path)
    cli.add_argument("second", type=Path)
    args = cli.parse_args()
    result = audit(args.first, args.second)
    save(args.first / "quality.json", result)
    print(result["stats"], "stable", result["stable"], "sample", result["random_sample"])
    for row in result["rows"]:
        print(row["id"], row["title"], "checks failed:", [k for k,v in row["checks"].items() if not v])
    print("missing", result["missing_from_output"], "extra", result["extra_ids"])
    raise SystemExit(0 if result["checks_passed"] else 1)
