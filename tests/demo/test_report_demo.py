"""在独立临时库中复核报告图 1–6 和第五章的五步评分变化。"""
from contextlib import closing
import os
from pathlib import Path
import sys

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from demo_interactions import demo_app, prepare_report_demo
from verify_pages import verify


def test_report_demo():
    report = {}
    pg_bin = Path(os.environ["DOUBAN_TEST_PG_BIN"])
    with demo_app(pg_bin, report, replay=True) as (app, _):
        assert report["imported"] == {
            "movies": 10, "movie_sources": 10, "directors": 10, "movie_directors": 10,
            "genres": 15, "movie_genres": 29, "reviews": 30,
        }
        with closing(app.state.connection_factory()) as conn, conn.cursor() as cur:
            cur.execute("SELECT length(body) FROM reviews WHERE origin = 'douban' AND source_id = %s",
                        ("565268377",))
            assert cur.fetchall() == [(348,)]

        with TestClient(app) as guest:
            guest.follow_redirects = False
            pages = verify(guest)
            assert len(pages["get"]) == 33 and pages["posters"] == 10
            films = guest.get("/api/movies").json()
            assert films["total"] == 10
            match = guest.get("/api/movies", params={"q": "星际", "genre": "科幻"}).json()
            movie, = match["items"]
            assert movie["douban_id"] == "1889243"
            assert set(movie["genres"]) == {"剧情", "冒险", "科幻"}
            target = movie["movie_id"]
            path = f"/api/movies/{target}"

            def check_scores(mean, people, stars):
                with closing(app.state.connection_factory()) as conn, conn.cursor() as cur:
                    cur.execute("SELECT stars FROM ratings WHERE movie_id = %s", (target,))
                    votes = [row[0] for row in cur.fetchall()]
                    assert len(votes) == people
                    assert [votes.count(i) for i in range(1, 6)] == stars
                    assert (sum(votes) / len(votes) if votes else None) == mean
                    cur.execute("""
                        SELECT average_rating, rating_count, star_1, star_2, star_3, star_4, star_5
                        FROM movie_rating_stats WHERE movie_id = %s
                    """, (target,))
                    assert cur.fetchone() == (mean, people, *stars)
                detail = guest.get(path).json()
                assert (detail["douban_rating"], detail["rating_scale"]) == (9.4, 10)
                assert (detail["average_rating"], detail["rating_count"]) == (mean, people)
                assert [detail[f"star_{i}"] for i in range(1, 6)] == stars
                assert guest.get("/api/movies/top-rated").json()["total"] == int(people > 0)

            check_scores(None, 0, [0, 0, 0, 0, 0])
            assert guest.get(path + "/reviews").json()["total"] == 3
            accounts = prepare_report_demo(app)
            check_scores(5, 1, [0, 0, 0, 0, 1])

            with TestClient(app) as lin, TestClient(app) as qing:
                for name, client in (("小林", lin), ("阿青", qing)):
                    login = client.post("/api/auth/login", json=accounts[name]).json()
                    assert login["user"]["nickname"] == name
                    client.headers["X-CSRF-Token"] = login["csrf_token"]
                records = lin.get("/api/me/records").json()
                assert [records[k][0]["movie_id"] for k in ("statuses", "ratings", "reviews")] == [target] * 3
                weekend, = records["lists"]
                assert weekend["name"] == "周末重看"
                assert {item["title"]: item["recommendation"] for item in weekend["items"]} == {
                    "星际穿越 Interstellar": "留意手表的细节。", "霸王别姬": "周末细看。",
                }
                url = weekend["detail_url"]
                assert qing.patch(f"{url}/items/{target}", json={"recommendation": "改写"}).status_code == 403
                assert qing.get(url).json()["items"] == weekend["items"]
                assert qing.delete(url).status_code == 403
                events = qing.get("/api/me/feed").json()["items"]
                assert sorted(e["kind"] for e in events) == ["rating", "review"]
                assert all(e["nickname"] == "小林" and e["movie_id"] == target for e in events)

                rating = path + "/rating"
                assert qing.post(rating, json={"stars": 3}).status_code == 201
                check_scores(4, 2, [0, 0, 1, 0, 1])
                assert lin.patch(rating, json={"stars": 3}).status_code == 200
                check_scores(3, 2, [0, 0, 2, 0, 0])
                assert qing.delete(rating).status_code == 204
                check_scores(3, 1, [0, 0, 1, 0, 0])
                assert lin.delete(rating).status_code == 204
                check_scores(None, 0, [0, 0, 0, 0, 0])
                after = lin.get("/api/me/records").json()
                assert after["ratings"] == []
                assert after["statuses"][0]["status"] == "watched"
                assert after["reviews"][0]["review_id"] == records["reviews"][0]["review_id"]
                assert after["reviews"][0]["like_count"] == 1
    assert report["temporary_cluster_removed"]
