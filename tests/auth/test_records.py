"""第 08 轮只读个人记录与跨账号隔离。"""
from contextlib import closing
import secrets

import pytest
from fastapi.testclient import TestClient


EXTERNAL_BODY = "这是豆瓣外部短评，不得进入个人记录。"
A_BODY = "A 的本地短评"
B_BODY = "B 的本地短评"


def _account(prefix):
    token = secrets.token_hex(4)
    return {
        "username": f"{prefix}_{token}",
        "password": f"Correct-Horse-{token}!",
        "nickname": f"记录测试{token}",
    }


def _register(client, account):
    return client.post("/api/auth/register", json=account)


def _login(client, account):
    return client.post(
        "/api/auth/login",
        json={"username": account["username"], "password": account["password"]},
    )


@pytest.fixture(scope="session")
def seeded_records(auth_database, sample_movies, test_app):
    a = _account("records_a")
    b = _account("records_b")
    with TestClient(test_app) as setup_client:
        a_response = _register(setup_client, a)
        b_response = _register(setup_client, b)
        assert a_response.status_code == b_response.status_code == 201
    a_id = a_response.json()["user_id"]
    b_id = b_response.json()["user_id"]
    movie_a, movie_b = sample_movies["a"], sample_movies["b"]

    with closing(auth_database.connect("lab_owner")) as conn:
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO movie_statuses(user_id, movie_id, status)
                       VALUES (%s,%s,'want'),(%s,%s,'watched')""",
                    (a_id, movie_a, b_id, movie_b),
                )
                cur.execute(
                    "INSERT INTO ratings(user_id,movie_id,stars) VALUES (%s,%s,5),(%s,%s,3)",
                    (a_id, movie_a, b_id, movie_b),
                )
                cur.execute(
                    """INSERT INTO reviews(movie_id,origin,user_id,body,published_at,updated_at)
                       VALUES (%s,'local',%s,%s,now(),now()) RETURNING review_id""",
                    (movie_a, a_id, A_BODY),
                )
                a_review = cur.fetchone()[0]
                cur.execute(
                    """INSERT INTO reviews(movie_id,origin,user_id,body,published_at,updated_at)
                       VALUES (%s,'local',%s,%s,now(),now()) RETURNING review_id""",
                    (movie_b, b_id, B_BODY),
                )
                b_review = cur.fetchone()[0]
                cur.execute(
                    """INSERT INTO movie_lists(owner_id,name,description)
                       VALUES (%s,%s,%s) RETURNING list_id""",
                    (a_id, "A的片单", "A 的记录"),
                )
                a_list = cur.fetchone()[0]
                cur.execute(
                    """INSERT INTO movie_lists(owner_id,name,description)
                       VALUES (%s,%s,%s) RETURNING list_id""",
                    (b_id, "B的片单", "B 的记录"),
                )
                b_list = cur.fetchone()[0]
                cur.execute(
                    """INSERT INTO movie_list_items(list_id,movie_id,recommendation)
                       VALUES (%s,%s,%s),(%s,%s,%s)""",
                    (a_list, movie_a, "A的推荐", b_list, movie_b, "B的推荐"),
                )
                cur.execute(
                    "SELECT body FROM reviews WHERE review_id=%s",
                    (sample_movies["external_review"],),
                )
                assert cur.fetchone()[0] == EXTERNAL_BODY
    return {
        "a": dict(a, user_id=a_id, review_id=a_review, list_id=a_list),
        "b": dict(b, user_id=b_id, review_id=b_review, list_id=b_list),
        "movies": sample_movies,
    }


def _get_records(test_app, account, query="", headers=None):
    with TestClient(test_app) as client:
        assert _login(client, account).status_code == 200
        return client.get("/api/me/records" + query, headers=headers or {})


def test_a_sees_only_a_records(seeded_records, test_app):
    response = _get_records(test_app, seeded_records["a"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"statuses", "ratings", "reviews", "lists"}
    assert [item["movie_id"] for item in body["statuses"]] == [seeded_records["movies"]["a"]]
    assert body["statuses"][0]["status"] == "want"
    assert support_title(body["statuses"][0]) == "测试电影甲"
    assert [item["stars"] for item in body["ratings"]] == [5]
    assert [item["body"] for item in body["reviews"]] == [A_BODY]
    assert [item["name"] for item in body["lists"]] == ["A的片单"]
    assert [item["movie_id"] for item in body["lists"][0]["items"]] == [
        seeded_records["movies"]["a"]
    ]
    assert body["lists"][0]["items"][0]["recommendation"] == "A的推荐"
    assert B_BODY not in response.text
    assert EXTERNAL_BODY not in response.text


def test_b_sees_only_b_records(seeded_records, test_app):
    response = _get_records(test_app, seeded_records["b"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["movie_id"] for item in body["statuses"]] == [seeded_records["movies"]["b"]]
    assert body["statuses"][0]["status"] == "watched"
    assert [item["stars"] for item in body["ratings"]] == [3]
    assert [item["body"] for item in body["reviews"]] == [B_BODY]
    assert [item["name"] for item in body["lists"]] == ["B的片单"]
    assert [item["movie_id"] for item in body["lists"][0]["items"]] == [
        seeded_records["movies"]["b"]
    ]
    assert A_BODY not in response.text
    assert EXTERNAL_BODY not in response.text


def test_query_or_header_user_id_cannot_switch_records(seeded_records, test_app):
    response = _get_records(
        test_app,
        seeded_records["a"],
        query=f"?user_id={seeded_records['b']['user_id']}",
        headers={"X-User-Id": str(seeded_records["b"]["user_id"])},
    )
    assert response.status_code == 200
    body = response.json()
    assert [item["body"] for item in body["reviews"]] == [A_BODY]
    assert B_BODY not in response.text
    assert EXTERNAL_BODY not in response.text


def test_new_user_gets_empty_arrays(seeded_records, test_app):
    account = _account("empty")
    with TestClient(test_app) as setup_client:
        response = _register(setup_client, account)
    assert response.status_code == 201
    result = _get_records(test_app, account)
    assert result.status_code == 200
    assert result.json() == {"statuses": [], "ratings": [], "reviews": [], "lists": []}


def test_guest_cannot_read_personal_records(test_app):
    with TestClient(test_app) as client:
        assert client.get("/api/me/records").status_code == 401


def support_title(item):
    assert "title" in item
    return item["title"]
