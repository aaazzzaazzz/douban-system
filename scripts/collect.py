"""第 02 轮。默认只试采一部。用 python -m scripts.collect --help 查看参数。"""
import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

if __package__:
    from .douban_source import Source, StopCollection, now, read_ids, save
else:
    from douban_source import Source, StopCollection, now, read_ids, save

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ("title", "year_or_date", "directors", "genres", "summary", "douban_rating", "comments")


def text(node):
    return node.get_text(" ", strip=True) if node else ""


def movie_schema(soup):
    for tag in soup.select('script[type="application/ld+json"]'):
        try:
            obj = json.loads(tag.string or "")
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("@type") == "Movie":
            return obj
    return {}


def parse_comments(soup):
    comments = []
    seen = set()
    for item in soup.select(".comment-item"):
        cid = item.get("data-cid", "") or item.get("id", "").removeprefix("comment-")
        # 部分长短评同时包含预览和展开全文，不能把预览、展开按钮一起拼入正文。
        body = (text(item.select_one(".comment-content .full"))
                or text(item.select_one(".short"))
                or text(item.select_one(".comment-content")))
        if re.fullmatch(r"[0-9]+", cid) and body and cid not in seen:
            comments.append({"source_id": cid, "text": body})
            seen.add(cid)
        if len(comments) == 3:
            break
    return comments


def parse(soup, movie_id, meta, origin):
    """优先从页面读取，其次用本页 Movie 结构化字段。"""
    def first(selector):
        return text(soup.select_one(selector))

    def many(selector):
        return [text(tag) for tag in soup.select(selector) if text(tag)]

    ld = movie_schema(soup)

    def values(key):
        value = ld.get(key)
        items = value if isinstance(value, list) else [value]
        result = []
        for item in items:
            entry = item.get("name") if isinstance(item, dict) else item
            if isinstance(entry, str) and entry.strip():
                result.append(entry.strip())
        return result

    og = soup.select_one('meta[property="og:title"][content]')
    title = first('h1 [property="v:itemreviewed"]') or next(iter(values("name")), "")
    if not title and og:
        title = og["content"].strip()
    dates = many('h1 .year, [property="v:initialReleaseDate"]') + values("datePublished")
    year = next((d for d in dates if re.search(r"\b[0-9]{4}(?![0-9])", d)), "")
    directors = many('#info a[rel="v:directedBy"]') or values("director")
    genres = many('#info [property="v:genre"]') or values("genre")
    summary = (first('#link-report .all.hidden, #link-report-intra .all.hidden')
               or first('[property="v:summary"]') or next(iter(values("description")), ""))
    score = first('[property="v:average"]')
    aggregate = ld.get("aggregateRating")
    if not score and isinstance(aggregate, dict) and str(aggregate.get("bestRating")) in {"10", "10.0"}:
        score = str(aggregate.get("ratingValue", ""))
    rating = float(score) if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", score) else None
    if rating is not None and not 0 < rating <= 10:
        rating = None
    comments = parse_comments(soup)
    extra = {}
    if not comments and "comment_page" in meta:
        comments, extra["comment_source"] = meta["comment_page"]
    if "time_basis" in meta:
        extra["time_basis"] = meta["time_basis"]
    return {
        "douban_id": movie_id, "source_url": meta["url"], "captured_at": meta["captured_at"],
        "source_mode": "offline" if origin == "offline" else "online", "sha256": meta["sha256"],
        "title": title, "year_or_date": year, "directors": directors, "genres": genres,
        "summary": summary, "douban_rating": rating, "rating_scale": 10, "comments": comments, **extra,
    }


def run(ids, source, output, *, batch=False, input_errors=None, preview=False):
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    dest = output / source.mode / run_id
    rows, records, failures = [], [], []
    report = {
        "started": now(), "mode": source.mode, "planned": ids, "requests": source.requests,
        "coverage": rows, "failures": failures, "missing": dict.fromkeys(FIELDS, 0),
        "input_errors": input_errors or [],
    }
    print("条目ID  读取方式 " + " ".join(FIELDS) + "  短评条数", flush=True)
    for movie_id in ids:
        try:
            soup, meta, origin = source.load(movie_id)
            record = parse(soup, movie_id, meta, origin)
        except (StopCollection, OSError, ValueError) as exc:
            reason = str(exc) if isinstance(exc, StopCollection) else type(exc).__name__
            failures.append(dict(douban_id=movie_id, reason=reason))
            print(movie_id, "未取得有效详情，字段未评估", reason)
            if batch and source.mode == "offline":
                continue
            break
        flags = {key: bool(record[key]) for key in FIELDS}
        missing = [key for key in FIELDS if not flags[key]]
        for key in missing:
            report["missing"][key] += 1
        count = len(record["comments"])
        rows.append(dict(douban_id=movie_id, origin=origin, fields=flags, comment_count=count,
                         provenance={key: bool(record[key]) for key in ("douban_id", "source_url", "captured_at")},
                         layout={"movie_json_ld": bool(movie_schema(soup)),
                                 "itemreviewed": bool(soup.select_one('h1 [property="v:itemreviewed"]')),
                                 "comment_items": len(soup.select(".comment-item")),
                                 "separate_comments": "comment_source" in record}))
        print(movie_id, origin, *("有" if x else "缺" for x in flags.values()), count, flush=True)
        if missing:
            failures.append(dict(douban_id=movie_id, reason="字段缺失", missing=missing))
            print("缺失字段", ", ".join(missing))
            if batch and source.mode == "offline":
                save(dest / f"partial-{movie_id}.json", record)
                continue
            save(dest / "partial.json", record)
            break
        records.append(record)
        save(dest / "movies.json", records)
        if preview and len(records) == 1:
            sample = {**record, "comments": [
                {**c, "text": c["text"][:40] + ("…" if len(c["text"]) > 40 else "")}
                for c in record["comments"]]}
            print("第一条完整记录（短评最多显示 40 字）")
            print(json.dumps(sample, ensure_ascii=False, indent=2))
    report.update(finished=now(), parsed=len(rows), complete=len(records),
                  comments=sum(len(x["comments"]) for x in records),
                  remaining=ids[len(records) + len(failures):])
    if not rows:
        report["missing"] = dict.fromkeys(FIELDS, None)
    save(dest / "report.json", report)
    save(dest / "failures.json", failures + report["input_errors"])
    print(f"本次请求 {len(source.requests)}，解析 {len(rows)}，完整 {len(records)}，"
          f"完整条目短评 {report['comments']}，失败 {len(failures)}，未处理 {len(report['remaining'])}，"
          f"输入问题 {len(report['input_errors'])}")
    print("缺失数（仅统计已解析页）", json.dumps(report["missing"]) if rows else "无可评估页面")
    print("本地报告", dest / "report.json")
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--urls", type=Path, default=ROOT / "scripts/urls.txt")
    cli.add_argument("--mode", choices=("online", "offline"), default="online")
    cli.add_argument("--limit", type=int, default=1, help="按清单顺序，默认只试第一部")
    cli.add_argument("--timeout", type=int, default=15)
    cli.add_argument("--retries", type=int, choices=(0, 1, 2), default=1, help="仅超时重试")
    cli.add_argument("--delay", type=int, default=8, help="网络请求间隔秒数，最少 5 秒")
    opts = cli.parse_args()
    if opts.limit < 1 or opts.timeout < 1 or opts.delay < 5:
        cli.error("数量和超时必须为正，间隔不得低于 5 秒")
    try:
        ids = read_ids(opts.urls)[:opts.limit]
    except (OSError, ValueError) as exc:
        cli.error(str(exc))
    source = Source(ROOT / "data/raw", opts.mode, opts.timeout, opts.retries, opts.delay)
    report = run(ids, source, ROOT / "data/interim")
    return 1 if report["failures"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
