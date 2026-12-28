"""真实批次验证浏览行为；特殊字符与多导演等使用独立边界库。"""
from contextlib import closing
import secrets

import pytest

from app.services.movies import list_movies
from scripts.db_config import read_snapshot


def read(client, url="/api/movies", **params):
    response = client.get(url, params=params)
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize(("keyword", "douban"), [
    ("星际", "1889243"), (" interSTELLAR ", "1889243"), ("肖申克", "1292052"),
    ("sull'oceano", "1292001"),
])
def test_partial_title(visitor, keyword, douban):
    result = read(visitor, q=keyword)
    assert result["total"] == 1
    assert result["items"][0]["douban_id"] == douban


def test_genre_counts_and_pagination(visitor):
    genres = read(visitor, "/api/genres")
    assert len(genres) == 15 and sum(row["movie_count"] for row in genres) == 29
    for genre in genres:
        result = read(visitor, genre=genre["name"])
        assert result["total"] == genre["movie_count"]
        assert all(genre["name"] in item["genres"] for item in result["items"])
    ids = []
    for page in range(1, 5):
        result = read(visitor, genre="剧情", page_size=3, page=page)
        assert result["total"] == 10 and result["total_pages"] == 4
        ids.extend(row["movie_id"] for row in result["items"])
    assert ids == sorted(set(ids)) and len(ids) == 10
    empty = read(visitor, page=5, page_size=3)
    assert empty["items"] == [] and empty["total"] == 10


@pytest.mark.parametrize("params", [
    {"q": "星际", "genre": "爱情"}, {"genre": "不存在类型"},
    {"q": "%"}, {"q": "_"}, {"q": "' OR '1'='1"}, {"genre": "剧情' OR true --"},
])
def test_empty_and_literal_search(visitor, params):
    result = read(visitor, **params)
    assert result["total"] == result["total_pages"] == 0 and not result["items"]


def test_public_endpoints_guest_and_signed_in(visitor):
    result = read(visitor, q="星际", genre="科幻")
    assert result["total"] == 1
    movie = result["items"][0]
    assert set(movie["genres"]) == {"剧情", "冒险", "科幻"}
    path = f"/api/movies/{movie['movie_id']}"
    urls = ["/api/movies?q=星际&genre=科幻", "/api/genres", path, path+"/reviews", path+"/rating-stats"]
    assert visitor.get("/api/me").status_code == 401
    guest = [read(visitor, url) for url in urls]
    assert guest[2]["directors"] == ["克里斯托弗·诺兰"]
    assert guest[2]["douban_rating"] == 9.4 and guest[2]["rating_scale"] == 10
    assert guest[2]["average_rating"] is guest[4]["average_rating"] is None
    assert guest[2]["rating_count"] == guest[4]["rating_count"] == 0
    login = {"username": "member09", "password": secrets.token_urlsafe(24)}
    assert visitor.post("/api/auth/register", json={**login, "nickname": "临时用户"}).status_code == 201
    assert visitor.post("/api/auth/login", json=login).status_code == 200
    assert read(visitor, "/api/me")["username"] == login["username"]
    assert [read(visitor, url) for url in urls] == guest


def test_external_reviews_entire_text(visitor, cluster):
    with closing(cluster.connect("xmovies", "lab_app")) as conn, conn.cursor() as cur:
        cur.execute("SELECT movie_id,body FROM reviews WHERE source_id=%s", ("565268377",))
        movie_id, body = cur.fetchone()
    detail = read(visitor, f"/api/movies/{movie_id}")
    assert detail["review_count"] == 3
    rows = [row for page in (1, 2) for row in
            read(visitor, detail["reviews_url"], page=page, page_size=2)["items"]]
    assert len(set(row["review_id"] for row in rows)) == 3
    assert all(row["origin"] == "douban" and row["nickname"] is None
               and row["published_at"] is None and row["like_count"] == 0 for row in rows)
    assert [r["body"] for r in rows if r["source_id"] == "565268377"] == [body]


@pytest.mark.parametrize("suffix", ["", "/reviews", "/rating-stats"])
def test_missing_movie(visitor, suffix):
    assert visitor.get("/api/movies/2147483647"+suffix).status_code == 404


@pytest.mark.parametrize("path", [
    "?page=0", "?page_size=101", "?page=-1", "?page=2.5", "?page_size=0",
    "/1/reviews?page_size=-1", "/abc", "/0", "/2147483648",
    "?q=%00", "?genre=%00", "?q="+"a"*201,
])
def test_invalid_parameters(visitor, path):
    assert visitor.get("/api/movies"+path).status_code == 422


def test_same_title_and_literal_pattern(edge):
    client, one, two = edge
    result = read(client, q="%_!")
    assert [r["movie_id"] for r in result["items"]] == [one, two]
    assert read(client, q="edge case")["total"] == 1
    assert read(client, f"/api/movies/{two}/reviews")["total"] == 0


def test_directors_order_and_tags(edge):
    client, one, _ = edge
    movies = read(client, genre="类型乙")
    assert movies["total"] == 1
    movie = movies["items"][0]
    assert movie["movie_id"] == one and movie["douban_id"] is None
    assert movie["directors"] == ["先署名", "后署名"]
    assert movie["genres"] == ["类型甲", "类型乙"]


def test_votes_and_local_likes(edge):
    client, one, _ = edge
    path = f"/api/movies/{one}"
    detail = read(client, path)
    stats = read(client, path+"/rating-stats")
    assert detail["rating_count"] == stats["rating_count"] == stats["star_4"] == 2
    assert detail["average_rating"] == stats["average_rating"] == 4
    rows = read(client, detail["reviews_url"])["items"]
    assert len(rows) == detail["review_count"] == 2
    assert [r["like_count"] for r in rows] == [0, 1]
    assert all(r["nickname"] == "甲" and r["source_id"] is None and r["published_at"]
               and r["origin"] == "local" and "username" not in r for r in rows)


def test_constant_round_trips(cluster):
    class Counter:
        def __init__(self, cursor):
            self.cursor = cursor
            self.calls = 0

        def execute(self, *args):
            self.calls += 1
            return self.cursor.execute(*args)

        def __getattr__(self, attr):
            return getattr(self.cursor, attr)

    with closing(cluster.connect("xmovies", "lab_app")) as conn, read_snapshot(conn) as cur:
        for size in (1, 10):
            counter = Counter(cur)
            assert len(list_movies(counter, None, None, 1, size)["items"]) == size
            assert counter.calls == 3
