"""通过真实 HTTP 操作隔离库，再用独立的只读连接核对片单和明细。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier

import pytest


def read(client, path, **params):
    response = client.get(path, params=params)
    assert response.status_code == 200
    return response.json()


def create(client, name="周末片单", description=""):
    result = client.post("/api/lists", json=dict(name=name, description=description))
    assert result.status_code == 201
    header = result.json()
    assert header["detail_url"] == f"/api/lists/{header['list_id']}"
    assert read(client, header["detail_url"]) == dict(header, items=[])
    return header


def test_two_owners_and_cascade(lab, pair):
    a, b, aid, bid = pair
    movies = lab.sql("SELECT * FROM movies ORDER BY movie_id")
    mid = lab.mid
    second = lab.sql("SELECT movie_id FROM movie_sources WHERE douban_id='1292052'")[0][0]
    first = create(a, "太空与希望", "周末重看")
    other = create(b, "配乐收藏", "听电影")
    x, y = first["detail_url"], other["detail_url"]
    ids = [first["list_id"], other["list_id"]]
    notes = ["留意父女间的时间差。", "推荐听管风琴配乐。", "留意图书馆那一段。"]
    flow = lab.report["lists"] = dict(headers=[first, other], snapshots=[])
    for owner, viewer, uid, header in [(a, b, aid, first), (b, a, bid, other)]:
        assert header["owner_id"] == uid
        assert header["item_count"] == 0
        assert read(owner, "/api/me/lists")["items"] == [header]
        assert read(viewer, "/api/lists", owner_id=uid)["items"] == [header]
        assert lab.sql("""SELECT owner_id,name,description,created_at FROM movie_lists
                          WHERE list_id=%s""", (header["list_id"],)) == [
            (uid, header["name"], header["description"], datetime.fromisoformat(header["created_at"]))]

    def snapshot(step, remaining, expected):
        owners = lab.sql("""SELECT list_id,owner_id FROM movie_lists
                            WHERE list_id=ANY(%s) ORDER BY list_id""", (ids,))
        rows = lab.sql("""SELECT list_id,movie_id,recommendation FROM movie_list_items
                          WHERE list_id=ANY(%s) ORDER BY list_id,movie_id""", (ids,))
        assert owners == remaining
        assert rows == sorted(expected)
        assert lab.sql("SELECT * FROM movies ORDER BY movie_id") == movies
        flow["snapshots"].append(dict(step=step, lists=owners, items=rows,
                                      unchanged_movie_rows=len(movies)))

    for owner, path, movie, note in [(a, x, mid, notes[0]), (b, y, mid, notes[1]),
                                     (a, x, second, notes[2])]:
        inserted = owner.post(path+"/items", json=dict(movie_id=movie, recommendation=note))
        assert inserted.status_code == 201
        assert inserted.json()["recommendation"] == note
    owners = [(ids[0], aid), (ids[1], bid)]
    shared = [(ids[0], mid, notes[0]), (ids[1], mid, notes[1])]
    all_items = shared + [(ids[0], second, notes[2])]
    snapshot("加入后", owners, all_items)
    for owner, viewer, path, recs in [(a, b, x, {mid: notes[0], second: notes[2]}),
                                      (b, a, y, {mid: notes[1]})]:
        detail = read(viewer, path)
        assert detail == read(owner, path)
        assert detail["item_count"] == len(recs)
        assert {i["movie_id"]: i["recommendation"] for i in detail["items"]} == recs
        records = read(owner, "/api/me/records")["lists"]
        assert len(records) == 1 and records[0]["detail_url"] == path
        assert records[0]["items"] == detail["items"]
        assert read(owner, records[0]["detail_url"]) == detail
        assert all(i["douban_rating"] and "rating_count" in i for i in detail["items"])
        assert "username" not in detail
        flow.setdefault("cross_read", []).append(detail)

    with lab.client() as guest:
        assert read(guest, x) == read(a, x)
        assert read(guest, "/api/lists", owner_id=aid)["items"][0]["item_count"] == 2
    free = lab.sql("SELECT min(movie_id) FROM movies WHERE movie_id NOT IN (%s,%s)",
                   (mid, second))[0][0]
    for client, path in [(b, x), (a, y)]:
        item = path + f"/items/{mid}"
        codes = [client.post(path+"/items", json={"movie_id": free}).status_code,
                 client.patch(item, json={"recommendation": "改写"}).status_code,
                 client.delete(item).status_code, client.delete(path).status_code]
        assert codes == [403]*4
        flow.setdefault("other_write_codes", {})[path] = codes
    duplicate = a.post(x+"/items", json={"movie_id": mid, "recommendation": "重复"})
    assert duplicate.status_code == 409
    flow["duplicate"] = duplicate.status_code
    snapshot("双向越权和重复添加后", owners, all_items)
    assert a.delete(x+f"/items/{second}").status_code == 204
    assert read(b, x)["item_count"] == 1
    snapshot("甲移除第二部后", owners, shared)
    assert a.delete(x).status_code == 204
    assert b.get(x).status_code == 404
    assert read(a, "/api/me/records")["lists"] == []
    assert read(a, y) == flow["cross_read"][1]
    snapshot("甲删单后", owners[1:], shared[1:])
    assert b.delete(y).status_code == 204


def test_same_name_paging_and_optional_recommendation(lab, pair):
    a, b, aid, _ = pair
    first, second = create(a), create(a)
    assert first["list_id"] != second["list_id"]
    for page, header in enumerate([second, first], 1):
        result = read(b, "/api/lists", owner_id=aid, page=page, page_size=1)
        assert result == dict(items=[header], page=page, total_pages=2, total=2, page_size=1)
    assert read(a, "/api/me/lists", page=3, page_size=1)["items"] == []
    path = first["detail_url"]+"/items"
    result = a.post(path, json={"movie_id": lab.mid})
    assert result.status_code == 201 and result.json()["recommendation"] is None
    for note in ["推荐\n再看一次", None]:
        updated = a.patch(path+f"/{lab.mid}", json={"recommendation": note})
        assert updated.status_code == 200
        assert updated.json() == dict(result.json(), recommendation=note)
        assert read(b, first["detail_url"])["items"][0]["recommendation"] == note
    for header in (first, second):
        assert a.delete(header["detail_url"]).status_code == 204


def test_all_writes_require_login_and_csrf(lab, pair):
    a = pair[0]
    path = create(a)["detail_url"]
    item = path+f"/items/{lab.mid}"
    calls = [("POST", "/api/lists", {"name": "空单"}),
             ("POST", path+"/items", {"movie_id": lab.mid}),
             ("PATCH", item, {"recommendation": "更新"}),
             ("DELETE", item, None), ("DELETE", path, None)]
    with lab.client() as guest, lab.client() as no_header:
        no_header.cookies.update(a.cookies)
        assert guest.get("/api/me/lists").status_code == 401
        for method, url, body in calls:
            assert guest.request(method, url, json=body).status_code == 401
            assert no_header.request(method, url, json=body).status_code == 403
    assert read(a, path)["items"] == []
    assert a.delete(path).status_code == 204


@pytest.mark.parametrize("data", [
    {"name": ""}, {"name": "\u200b　"}, {"name": "有效", "description": "\0"},
    {"name": "有效", "owner_id": 2}, {"name": "有效", "user_id": 2},
])
def test_invalid_header(pair, data):
    assert pair[0].post("/api/lists", json=data).status_code == 422


def test_invalid_item_and_missing_records(lab, pair):
    a, _, _, bid = pair
    path = create(a)["detail_url"]
    items = path+"/items"
    item = items+f"/{lab.mid}"
    for body in [{"movie_id": False}, {"movie_id": "1"}, {"movie_id": 0},
                 {"movie_id": lab.mid, "owner_id": bid},
                 {"movie_id": lab.mid, "recommendation": " \ufeff"}]:
        assert a.post(items, json=body).status_code == 422
    assert a.delete(path, params={"owner_id": bid}).status_code == 422
    assert a.get("/api/lists?page_size=101").status_code == 422
    assert a.get("/api/lists?owner_id=0").status_code == 422
    assert a.post(items, json={"movie_id": 2147483647}).status_code == 404
    assert a.patch(item, json={}).status_code == 422
    assert a.patch(item, json={"recommendation": None}).status_code == 404
    assert a.delete(item).status_code == 404
    assert read(a, path)["item_count"] == 0
    assert a.delete(path).status_code == 204
    assert a.delete(path).status_code == 404
    assert a.post(items, json={"movie_id": lab.mid}).status_code == 404


def test_concurrent_add(lab, pair):
    a = pair[0]
    path = create(a)["detail_url"]
    barrier = Barrier(2, timeout=10)

    def submit(note):
        with lab.client() as client:
            client.cookies.update(a.cookies)
            client.headers["X-CSRF-Token"] = a.headers["X-CSRF-Token"]
            barrier.wait()
            return client.post(path+"/items", json=dict(movie_id=lab.mid,
                                                       recommendation=note)).status_code

    notes = ["第一次", "第二次"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(submit, notes))
    assert sorted(codes) == [201, 409]
    result = read(a, path)
    assert result["item_count"] == 1
    stored = result["items"][0]["recommendation"]
    assert stored == notes[codes.index(201)]
    lab.report["concurrent_add"] = dict(notes=notes, codes=codes, stored=stored)
    assert a.delete(path).status_code == 204
