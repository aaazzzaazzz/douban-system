"""第 09 轮只读验收。对运行中的本机 API 发 GET 请求，与 PostgreSQL 原表对账。"""
import argparse
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sys
import time

import httpx

from db_config import APP, DB, ROOT, connect, read_snapshot
from import_data import load_source, FORMAL_MOVIES_SHA256, verify_batch

sys.path.insert(0, str(ROOT))
from app.services.movies import PAGE_SQL, search_params


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def reference(cur, mid):
    """按电影独立读原表，无统计视图。"""
    cur.execute("""SELECT title,raw_title,original_title,release_year,summary
                   FROM movies WHERE movie_id=%s""", (mid,))
    title, raw, original, year, summary = cur.fetchone()
    cur.execute("""SELECT douban_id,source_url,douban_rating,rating_scale
                   FROM movie_sources WHERE movie_id=%s""", (mid,))
    douban, source, score, scale = cur.fetchone()
    cur.execute("""SELECT d.name FROM directors d JOIN movie_directors md USING(director_id)
                   WHERE movie_id=%s ORDER BY billing_order""", (mid,))
    directors = [r[0] for r in cur.fetchall()]
    cur.execute("""SELECT name FROM genres WHERE genre_id IN
                   (SELECT genre_id FROM movie_genres WHERE movie_id=%s) ORDER BY genre_id""", (mid,))
    genres = [r[0] for r in cur.fetchall()]
    cur.execute("SELECT avg(stars),count(*) FROM ratings WHERE movie_id=%s", (mid,))
    avg, count = cur.fetchone()
    stats = dict(movie_id=mid, average_rating=float(avg) if avg is not None else None,
                 rating_count=count, **{f"star_{i}": 0 for i in range(1, 6)})
    cur.execute("SELECT stars::int,count(*) FROM ratings WHERE movie_id=%s GROUP BY stars", (mid,))
    stats.update({f"star_{i}": n for i,n in cur.fetchall()})
    cur.execute("""SELECT r.review_id,r.origin,r.source_id,r.body,r.published_at,r.user_id,
                   (SELECT nickname FROM users u WHERE u.user_id=r.user_id),
                   (SELECT count(*) FROM review_likes l WHERE l.review_id=r.review_id)
                   FROM reviews r WHERE movie_id=%s
                   ORDER BY published_at DESC NULLS LAST,review_id DESC""", (mid,))
    reviews = [dict(review_id=rid, movie_id=mid, origin=origin, source_id=sid, body=body,
                    published_at=stamp, author_id=uid, nickname=nick, like_count=likes)
               for rid,origin,sid,body,stamp,uid,nick,likes in cur.fetchall()]
    movie = dict(**stats, douban_id=douban, title=title, original_title=original,
                 release_year=year, directors=directors, genres=genres,
                 douban_rating=float(score), rating_scale=scale)
    detail = dict(movie, raw_title=raw, summary=summary, source_url=source,
                  review_count=len(reviews), reviews_url=f"/api/movies/{mid}/reviews")
    return movie, detail, stats, reviews


def audit(cur, client, report):
    def get(path, status=200, **params):
        response = client.get(path, params=params)
        report["http"].append({"url": str(response.url), "expected": status,
                               "actual": response.status_code, "seconds": response.elapsed.total_seconds()})
        require(response.status_code == status, report["http"][-1])
        return response.text if path == "/docs" else response.json()

    cur.execute("""SELECT current_database(),current_user,current_setting('transaction_read_only'),
                          current_setting('server_version'),(SELECT count(*) FROM users)""")
    info = cur.fetchone()
    require(info[:3] == (DB, APP, "on"), "数据库、身份或只读状态不符")
    report["database"] = dict(zip(("database","user","read_only","version","users"), info))
    batch = load_source(expected_sha256=FORMAL_MOVIES_SHA256)
    report["verified_batch"] = verify_batch(cur, batch)
    require("SwaggerUIBundle" in get("/docs"), "缺少 Swagger UI")
    routes = ["/api/movies","/api/genres","/api/movies/top-rated","/api/movies/{movie_id}",
              "/api/movies/{movie_id}/reviews","/api/movies/{movie_id}/rating-stats"]
    spec = get("/openapi.json")
    require(all("get" in spec["paths"][route] for route in routes), "OpenAPI 缺接口")
    report["routes"] = routes
    list_routes = {"/api/lists": ["get", "post"], "/api/me/lists": ["get"],
                   "/api/lists/{list_id}": ["get", "delete"],
                   "/api/lists/{list_id}/items": ["post"],
                   "/api/lists/{list_id}/items/{movie_id}": ["patch", "delete"]}
    for path, methods in list_routes.items():
        for method in methods:
            op = spec["paths"][path][method]
            if method != "get":
                require(any(p["name"] == "X-CSRF-Token" for p in op["parameters"]),
                        "片单写入缺少 CSRF 声明")
    cur.execute("SELECT count(*) FROM movie_lists")
    total = cur.fetchone()[0]
    public = get("/api/lists")
    require(public["total"] == total and len(public["items"]) == min(total, 10),
            "片单列表与数据库不一致")
    get("/api/me/lists", 401)
    report["lists"] = dict(routes=list_routes, total=total, version=spec["info"]["version"])
    social_routes = {"/api/me/likes/{review_id}": ["get", "put", "delete"],
                     "/api/me/following/{target_id}": ["post", "delete"],
                     "/api/me/following": ["get"], "/api/me/followers": ["get"],
                     "/api/me/feed": ["get"]}
    for path, methods in social_routes.items():
        for method in methods:
            op = spec["paths"][path][method]
            if method != "get":
                require(any(p["name"] == "X-CSRF-Token" for p in op["parameters"]),
                        "社区写入缺少 CSRF 声明")
        if "get" in methods:
            get(path.replace("{review_id}", "1"), 401)
    report["social"] = social_routes
    get("/api/me", 401)
    cur.execute("""SELECT genre_id,name,(SELECT count(*) FROM movie_genres mg
                   WHERE mg.genre_id=g.genre_id) FROM genres g ORDER BY genre_id""")
    tags = [dict(genre_id=i,name=name,movie_count=n) for i,name,n in cur.fetchall()]
    require(get("/api/genres") == tags, "类型目录不一致")
    report["genres"] = tags
    cur.execute("SELECT movie_id FROM movies ORDER BY movie_id")
    ids = [r[0] for r in cur.fetchall()]
    expected = {mid: reference(cur, mid) for mid in ids}
    cur.execute("""SELECT movie_id FROM ratings GROUP BY movie_id
                   ORDER BY avg(stars) DESC, count(*) DESC, movie_id ASC""")
    ranked = [row[0] for row in cur.fetchall()]
    board = get("/api/movies/top-rated", page_size=100)
    require(board["total"] == len(ranked) and board["items"] ==
            [dict(expected[mid][0], rank=i) for i, mid in enumerate(ranked, 1)],
            "榜单与原表不符")
    report["ranking"] = board
    for query in ({}, {"q":"星际"}, {"q":"Interstellar"}, {"q":"iNtErStElLaR"}, {"q":"肖申克"},
                  {"genre":"科幻"}, {"genre":"剧情"}, {"genre":"犯罪"},
                  {"q":"星际","genre":"科幻"}, {"q":"星际","genre":"爱情"}):
        cur.execute("""SELECT movie_id FROM movies
                       WHERE (strpos(lower(title),lower(%s))>0 OR
                              strpos(lower(original_title),lower(%s))>0)
                         AND (%s IS NULL OR movie_id IN (
                            SELECT movie_id FROM movie_genres JOIN genres USING(genre_id)
                            WHERE name=%s)) ORDER BY movie_id""",
                    (query.get("q",""),)*2 + (query.get("genre"),)*2)
        matches = [r[0] for r in cur.fetchall()]
        result = get("/api/movies", **query)
        actual = [m["movie_id"] for m in result["items"]]
        require(matches == actual and result["total"] == len(matches), query)
        require(result["items"] == [expected[i][0] for i in matches], "列表字段不一致")
        report["search"].append(dict(params=query, expected_ids=matches, actual_ids=actual,
                                     total=result["total"]))
    pages = []
    for page in range(1, (len(ids)+2)//3+1):
        data = get("/api/movies", page=page, page_size=3)
        require((data["total"],data["page"],data["total_pages"]) ==
                (len(ids),page,(len(ids)+2)//3), "电影分页信息不符")
        pages.append([item["movie_id"] for item in data["items"]])
    require(sum(pages, []) == ids, "电影翻页遗漏或重复")
    report["movie_pages"] = pages
    for mid, (movie, detail, stats, reviews) in expected.items():
        path = f"/api/movies/{mid}"
        actual = get(path)
        require(actual == detail, f"电影 {mid} 详情不符")
        require(get(path+"/rating-stats") == stats, f"电影 {mid} 投票分布不符")
        if movie["douban_id"] in ("1889243","1292052"):
            report["examples"].append(actual)
        received = []
        for page in range(1, max(1,(len(reviews)+1)//2)+1):
            block = get(detail["reviews_url"], page=page, page_size=2)
            require((block["total"],block["page"],block["total_pages"]) ==
                    (len(reviews),page,(len(reviews)+1)//2), "短评分页不符")
            received.extend(block["items"])
        for item in received:
            if item["published_at"] is not None:
                item["published_at"] = datetime.fromisoformat(item["published_at"])
        require(received == reviews, f"电影 {mid} 短评与原表不一致")
        for item in received:
            if item["source_id"] == "565268377":
                report["long_review"] = dict(source_id=item["source_id"], movie_id=mid,
                    characters=len(item["body"]), sha256=sha256(item["body"].encode()).hexdigest(),
                    matches_db_and_clean=True)
        report["comparison"].append(dict(**movie, summary_chars=len(detail["summary"]),
            review_count=len(received), external=sum(r["origin"]=="douban" for r in received),
            detail_reviews_and_stats_match=True))
    require("long_review" in report, "指定短评未找到")
    missing = next(i for i in range(1, len(ids)+2) if i not in ids)
    for suffix in ("", "/reviews", "/rating-stats"):
        get(f"/api/movies/{missing}{suffix}", 404)
    get("/api/movies", 422, page=0)
    cur.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) " + PAGE_SQL,
                search_params("星际", "科幻", 1, 10))
    report["plan"] = [row[0] for row in cur.fetchall()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--port", default=8000, type=int)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("拒绝覆盖证据")
    start = time.perf_counter()
    report = dict(start=datetime.now().astimezone().isoformat(), http=[], search=[],
                  comparison=[], examples=[])
    with httpx.Client(base_url=f"http://127.0.0.1:{args.port}", trust_env=False, timeout=15) as client:
        with closing(connect("app")) as conn, read_snapshot(conn) as cur:
            audit(cur, client, report)
    report["seconds"] = round(time.perf_counter()-start,3)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x",encoding="utf8") as stream:
        json.dump(report,stream,ensure_ascii=False,indent=2)
    print("PASS",len(report["http"]),"HTTP requests,",len(report["comparison"]),
          "movies,",report["seconds"],"seconds")


if __name__ == "__main__":
    main()
