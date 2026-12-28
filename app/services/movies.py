"""电影目录查询。调用方在每个请求的同一只读快照中提供游标。"""
from pathlib import Path

RANKING_SQL = (Path(__file__).resolve().parents[2] / "sql/ranking.sql").read_text(
    encoding="utf8").strip().removesuffix(";")

# SQL 仅拼接固定片段；所有用户输入都通过 psycopg2 参数传递。
FILTER = """
    FROM movies m
    WHERE (%(pattern)s IS NULL OR m.title ILIKE %(pattern)s ESCAPE '!'
           OR m.original_title ILIKE %(pattern)s ESCAPE '!')
      AND (%(genre)s IS NULL OR EXISTS (
          SELECT 1 FROM movie_genres mg JOIN genres g USING (genre_id)
          WHERE mg.movie_id=m.movie_id AND g.name=%(genre)s))
"""
PAGE_SQL = "SELECT m.movie_id " + FILTER + """
    ORDER BY m.movie_id LIMIT %(size)s OFFSET %(offset)s
"""
MOVIE_SQL = """
    SELECT m.movie_id, m.title, m.original_title, m.release_year,
           s.douban_id, s.douban_rating, s.rating_scale,
           v.average_rating, v.rating_count, v.star_1, v.star_2, v.star_3, v.star_4, v.star_5,
           ARRAY(SELECT d.name FROM movie_directors md JOIN directors d USING (director_id)
                 WHERE md.movie_id=m.movie_id ORDER BY md.billing_order) AS directors,
           ARRAY(SELECT g.name FROM movie_genres mg JOIN genres g USING (genre_id)
                 WHERE mg.movie_id=m.movie_id ORDER BY g.genre_id) AS genres
    {detail}
    FROM movies m LEFT JOIN movie_sources s USING (movie_id)
    JOIN movie_rating_stats v USING (movie_id)
    WHERE m.movie_id=ANY(%s) ORDER BY m.movie_id
"""
LIST_SQL = MOVIE_SQL.format(detail="")
DETAIL_SQL = MOVIE_SQL.format(detail=""",
    m.summary, m.raw_title, s.source_url,
    (SELECT count(*) FROM reviews r WHERE r.movie_id=m.movie_id) AS review_count""")


def _rows(cur):
    keys = [column.name for column in cur.description]
    return [dict(zip(keys, row)) for row in cur.fetchall()]


def _page(items, total, page, size):
    return {"items": items, "total": total, "page": page, "page_size": size,
            "total_pages": (total + size - 1) // size}


def search_params(q, genre, page, size):
    keyword = (q or "").strip()
    literal = keyword.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    return {"pattern": f"%{literal}%" if keyword else None,
            "genre": (genre or "").strip() or None,
            "size": size, "offset": (page - 1) * size}


def list_movies(cur, q, genre, page, size):
    params = search_params(q, genre, page, size)
    cur.execute("SELECT count(*) " + FILTER, params)
    total = cur.fetchone()[0]
    cur.execute(PAGE_SQL, params)
    ids = [row[0] for row in cur.fetchall()]
    if not ids:
        return _page([], total, page, size)
    cur.execute(LIST_SQL, (ids,))
    return _page(_rows(cur), total, page, size)


def top_rated(cur, page, size):
    """在 PostgreSQL 内完成排序和分页。回填电影信息时保留数据库顺序。"""
    offset = (page - 1) * size
    cur.execute("SELECT count(*) FROM public.movie_rating_stats WHERE rating_count > 0")
    total = cur.fetchone()[0]
    if offset >= total:
        return _page([], total, page, size)
    cur.execute(RANKING_SQL + " LIMIT %s OFFSET %s", (size, offset))
    ids = [row[0] for row in cur.fetchall()]
    cur.execute(LIST_SQL, (ids,))
    by_id = {row["movie_id"]: row for row in _rows(cur)}
    items = [dict(by_id[mid], rank=rank) for rank, mid in enumerate(ids, start=offset+1)]
    return _page(items, total, page, size)


def attach_scores(cur, records):
    """一次批量读取个人记录涉及的电影，不按记录条数重复发 SQL。"""
    if not records:
        return
    cur.execute("""SELECT v.movie_id, v.average_rating, v.rating_count,
                          v.star_1, v.star_2, v.star_3, v.star_4, v.star_5,
                          s.douban_rating, s.rating_scale
                   FROM movie_rating_stats v LEFT JOIN movie_sources s USING (movie_id)
                   WHERE v.movie_id=ANY(%s)""", (sorted({r["movie_id"] for r in records}),))
    scores = {row["movie_id"]: row for row in _rows(cur)}
    for record in records:
        record.update(scores[record["movie_id"]])


def list_genres(cur):
    cur.execute("""SELECT genre_id, name, count(mg.movie_id) AS movie_count
                   FROM genres g LEFT JOIN movie_genres mg USING (genre_id)
                   GROUP BY g.genre_id ORDER BY g.genre_id""")
    return _rows(cur)


def get_movie(cur, movie_id):
    cur.execute(DETAIL_SQL, ([movie_id],))
    rows = _rows(cur)
    if not rows:
        return None
    return {**rows[0], "reviews_url": f"/api/movies/{movie_id}/reviews"}


def get_rating_stats(cur, movie_id):
    cur.execute("""SELECT movie_id, average_rating, rating_count,
                          star_1, star_2, star_3, star_4, star_5
                   FROM movie_rating_stats WHERE movie_id=%s""", (movie_id,))
    rows = _rows(cur)
    return rows[0] if rows else None


def list_reviews(cur, movie_id, page, size):
    cur.execute("""SELECT count(r.review_id) FROM movies m
                   LEFT JOIN reviews r USING (movie_id)
                   WHERE m.movie_id=%s GROUP BY m.movie_id""", (movie_id,))
    result = cur.fetchone()
    if result is None:
        return None
    cur.execute("""SELECT r.review_id, r.movie_id, r.origin, r.source_id, r.body,
                          r.user_id AS author_id, u.nickname, r.published_at, s.like_count
                   FROM reviews r LEFT JOIN users u USING (user_id)
                   JOIN review_like_stats s USING (review_id)
                   WHERE r.movie_id=%s
                   ORDER BY r.published_at DESC NULLS LAST, r.review_id DESC
                   LIMIT %s OFFSET %s""", (movie_id, size, (page - 1) * size))
    return _page(_rows(cur), result[0], page, size)
