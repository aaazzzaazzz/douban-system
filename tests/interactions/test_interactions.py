"""只在一次性库检验三种资源、权限与 PostgreSQL 写入结果。"""
from concurrent.futures import ThreadPoolExecutor
import threading

import pytest


def get(client, path):
    response = client.get(path)
    assert response.status_code == 200
    return response.json()


def check_state(lab, client, uid, status, stars, reviews, step):
    mine = get(client, lab.mine)
    assert mine == dict(movie_id=lab.mid, status=status, stars=stars, review_ids=reviews)
    records = get(client, "/api/me/records")
    for group, key, expected in (("statuses", "status", [] if status is None else [status]),
                                 ("ratings", "stars", [] if stars is None else [stars]),
                                 ("reviews", "review_id", reviews)):
        assert [r[key] for r in records[group] if r["movie_id"] == lab.mid] == expected
    votes = lab.sql("SELECT stars::int FROM ratings WHERE user_id=%s AND movie_id=%s", (uid,lab.mid))
    assert votes == ([] if stars is None else [(stars,)])
    assert lab.sql("SELECT status FROM movie_statuses WHERE user_id=%s AND movie_id=%s",
                   (uid,lab.mid)) == ([] if status is None else [(status,)])
    assert lab.sql("""SELECT review_id FROM reviews WHERE user_id=%s AND movie_id=%s
                      ORDER BY published_at DESC,review_id DESC""",
                   (uid,lab.mid)) == [(r,) for r in reviews]
    detail = get(client, lab.path)
    count, avg, review_count = lab.sql("""SELECT count(*),avg(stars),
        (SELECT count(*) FROM reviews WHERE movie_id=%s) FROM ratings WHERE movie_id=%s""",
        (lab.mid,lab.mid))[0]
    assert (detail["rating_count"],detail["average_rating"],detail["review_count"]) == (
        count, float(avg) if avg is not None else None, review_count)
    assert detail["douban_rating"] == 9.4
    lab.report["timeline"].append(dict(step=step, mine=mine, my_rating_rows=len(votes),
                                       total_ratings=count, average=detail["average_rating"],
                                       total_reviews=review_count, records_sql_match=True))


def test_lifecycle(lab, pair):
    a,b,aid,bid = pair
    status, rating, reviews = (lab.path+suffix for suffix in ("/status","/rating","/reviews"))
    assert a.put(status,json={"status":"want"}).status_code == 200
    check_state(lab,a,aid,"want",None,[],"只标想看")
    first = a.post(rating,json={"stars":3})
    assert first.status_code == 201
    duplicate = a.post(rating,json={"stars":1})
    assert duplicate.status_code == 409
    check_state(lab,a,aid,"want",3,[],"3 星后重复提交 1 星被拒")
    posted = a.post(reviews,json={"body":"临时库测试正文"})
    assert posted.status_code == 201
    rid = posted.json()["review_id"]
    path = f"/api/reviews/{rid}"
    changed = a.patch(rating,json={"stars":5})
    assert changed.status_code == 200
    assert changed.json()["created_at"] == first.json()["created_at"]
    check_state(lab,a,aid,"want",5,[rid],"改成 5 星")
    denials = {
        "B_edit": b.patch(path,json={"body":"不能生效"}).status_code,
        "B_delete": b.delete(path).status_code,
        "B_change_rating_without_own": b.patch(rating,json={"stars":2}).status_code,
        "B_delete_rating_without_own": b.delete(rating).status_code,
        "B_clear_status_without_own": b.delete(status).status_code,
        "B_spoof_user": b.patch(rating,json={"user_id":aid,"stars":2}).status_code,
        "B_spoof_query": b.delete(status,params={"user_id":aid}).status_code,
    }
    assert list(denials.values()) == [403,403,404,404,404,422,422]
    lab.report["ownership"] = denials
    assert get(b, lab.mine)["review_ids"] == []
    assert lab.sql("SELECT body FROM reviews WHERE review_id=%s",(rid,)) == [("临时库测试正文",)]
    check_state(lab,a,aid,"want",5,[rid],"B 越权被拒")
    assert a.delete(rating).status_code == 204
    check_state(lab,a,aid,"want",None,[rid],"撤分保留想看和短评")
    new_body = "修改后的正文\n第二行 ' 100%_"
    edited = a.patch(path,json={"body":new_body})
    assert edited.status_code == 200
    assert edited.json()["published_at"] == posted.json()["published_at"]
    assert get(a,"/api/me/records")["reviews"][0]["body"] == new_body
    assert [r["body"] for r in get(b,reviews)["items"] if r["review_id"]==rid] == [new_body]
    assert a.delete(path).status_code == 204
    check_state(lab,a,aid,"want",None,[],"删除本地短评仍保留想看")
    assert a.delete(status).status_code == 204
    check_state(lab,a,aid,None,None,[],"清除状态")


def test_only_rating_two_members(lab, pair):
    a,b,aid,bid = pair
    rating = lab.path+"/rating"
    assert a.patch(rating,json={"stars":3}).status_code == 404
    assert a.post(rating,json={"stars":1}).status_code == 201
    check_state(lab,a,aid,None,1,[],"只打 1 星")
    assert b.post(rating,json={"stars":5}).status_code == 201
    assert b.patch(rating,json={"stars":3}).status_code == 200
    check_state(lab,a,aid,None,1,[],"B 改自己的评分，A 不变")
    assert get(b,lab.mine)["stars"] == 3
    assert b.delete(rating).status_code == 204
    assert get(a,lab.mine)["stars"] == 1
    assert a.delete(rating).status_code == 204
    assert a.delete(rating).status_code == 404


def test_only_reviews_multiple(lab, pair):
    a,b,aid,_ = pair
    ids = []
    for _ in range(2):
        result = a.post(lab.path+"/reviews",json={"body":"独立短评"})
        assert result.status_code == 201
        ids.insert(0,result.json()["review_id"])
    assert ids[0] != ids[1]
    check_state(lab,a,aid,None,None,ids,"只发两条同文短评")
    assert a.delete(f"/api/reviews/{ids[0]}").status_code == 204
    check_state(lab,a,aid,None,None,ids[1:],"删一条保留另一条")
    assert a.delete(f"/api/reviews/{ids[1]}").status_code == 204


def test_switch_status_and_clear_keeps_others(lab, pair):
    a,_,aid,_ = pair
    path = lab.path+"/status"
    for state in ("want","watching","watched"):
        row = a.put(path,json={"status":state})
        assert row.status_code == 200
        assert a.put(path,json={"status":state}).json() == row.json()
        assert get(a,lab.mine)["status"] == state
    assert a.post(lab.path+"/rating",json={"stars":4}).status_code == 201
    rid = a.post(lab.path+"/reviews",json={"body":"保留"}).json()["review_id"]
    assert a.delete(path).status_code == 204
    check_state(lab,a,aid,None,4,[rid],"清除状态保留评分和短评")
    assert a.delete(f"/api/reviews/{rid}").status_code == 204
    assert get(a,lab.mine)["stars"] == 4
    assert a.delete(lab.path+"/rating").status_code == 204


@pytest.mark.parametrize("bad", [0,6,-1,2.5,3.0,"3",True,None,{},[]])
def test_strict_stars(lab, pair, bad):
    a = pair[0]
    for method in ("POST","PATCH"):
        assert a.request(method,lab.path+"/rating",json={"stars":bad}).status_code == 422
    assert get(a,lab.mine)["stars"] is None


@pytest.mark.parametrize("bad", ["", " \t\r\n　", "\u200b\ufeff", "A\x00B", None, 44])
def test_invalid_body(lab,pair,bad):
    assert pair[0].post(lab.path+"/reviews",json={"body":bad}).status_code == 422


@pytest.mark.parametrize("method,suffix,data", [
    ("PUT","/status",{"status":"want"}), ("DELETE","/status",None),
    ("POST","/rating",{"stars":4}), ("PATCH","/rating",{"stars":4}), ("DELETE","/rating",None),
    ("POST","/reviews",{"body":"临时"}), ("PATCH","review",{"body":"临时"}), ("DELETE","review",None),
])
def test_auth_and_csrf(lab,pair,method,suffix,data):
    url = "/api/reviews/1" if suffix=="review" else lab.path+suffix
    a,b,*_ = pair
    with lab.client() as guest:
        assert guest.request(method,url,json=data).status_code == 401
        assert guest.get(lab.mine).status_code == 401
        guest.cookies.update(a.cookies)
        assert guest.request(method,url,json=data).status_code == 403
        guest.headers["X-CSRF-Token"] = b.headers["X-CSRF-Token"]
        assert guest.request(method,url,json=data).status_code == 403


def test_external_cannot_change_or_create(lab,pair):
    a = pair[0]
    sql = "SELECT review_id,body FROM reviews WHERE origin='douban' ORDER BY review_id"
    before = lab.sql(sql)
    assert len(before) == 30
    url = f"/api/reviews/{before[0][0]}"
    assert a.patch(url,json={"body":"不能修改外评"}).status_code == 403
    assert a.delete(url).status_code == 403
    for extra in ({"origin":"douban"},{"source_id":"99"},{"user_id":pair[3]}):
        assert a.post(lab.path+"/reviews",json={"body":"测试",**extra}).status_code == 422
    assert lab.sql(sql) == before


def test_bad_edits_leave_existing_values_untouched(lab, pair):
    a, _, uid, _ = pair
    path = lab.path
    assert a.post(path+"/rating", json={"stars":3}).status_code == 201
    posted = a.post(path+"/reviews", json={"body":"留在原处"}).json()
    review = f"/api/reviews/{posted['review_id']}"
    assert a.patch(path+"/rating", json={"stars":4.5}).status_code == 422
    assert a.patch(review, json={"body":"  "}).status_code == 422
    assert a.patch(review, json={"body":"修改", "movie_id":1}).status_code == 422
    assert lab.sql("SELECT body FROM reviews WHERE review_id=%s",
                   (posted["review_id"],)) == [("留在原处",)]
    check_state(lab, a, uid, None, 3, [posted["review_id"]], "非法编辑未覆盖原值")
    assert a.delete(path+"/rating").status_code == 204
    assert a.delete(review).status_code == 204


def test_missing_or_invalid(lab,pair):
    a = pair[0]
    assert a.put(lab.path+"/status",json={"status":"invalid"}).status_code == 422
    assert a.put(lab.path+"/status",json={"status":"want","user_id":pair[3]}).status_code == 422
    missing = "/api/movies/2147483647"
    assert a.put(missing+"/status",json={"status":"want"}).status_code == 404
    assert a.post(missing+"/rating",json={"stars":3}).status_code == 404
    assert a.post(missing+"/reviews",json={"body":"测试"}).status_code == 404
    assert a.get("/api/me/movies/2147483647").status_code == 404
    assert a.patch("/api/reviews/2147483647",json={"body":"测试"}).status_code == 404
    assert a.delete("/api/reviews/2147483647").status_code == 404


def test_concurrent_rating(lab,pair):
    a,_,aid,_ = pair
    barrier = threading.Barrier(2,timeout=10)
    def post(stars):
        with lab.client() as client:
            client.cookies.update(a.cookies)
            client.headers["X-CSRF-Token"] = a.headers["X-CSRF-Token"]
            barrier.wait()
            return client.post(lab.path+"/rating",json={"stars":stars}).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(post,[2,5]))
    assert sorted(codes) == [201,409]
    votes = lab.sql("SELECT stars::int FROM ratings WHERE movie_id=%s AND user_id=%s",(lab.mid,aid))
    assert votes == [([2,5][codes.index(201)],)]
    lab.report["concurrent_rating"] = {"stars":[2,5],"codes":codes,"stored":votes}
    assert a.delete(lab.path+"/rating").status_code == 204


def test_logged_out_cookie_loses_write_access(lab):
    with lab.client() as member, lab.client() as old:
        lab.member(member,"注销测试")
        old.cookies.update(member.cookies)
        old.headers["X-CSRF-Token"] = member.headers["X-CSRF-Token"]
        assert member.post("/api/auth/logout").status_code == 204
        assert old.post(lab.path+"/rating",json={"stars":3}).status_code == 401


def test_swagger_declares_headers(lab):
    with lab.client() as client:
        assert "SwaggerUIBundle" in client.get("/docs").text
        paths = get(client,"/openapi.json")["paths"]
        writes = [op for path,entry in paths.items() if path.startswith(("/api/movies","/api/reviews"))
                  for method,op in entry.items() if method in ("post","put","delete","patch")]
        assert len(writes) == 8
        assert all(any(param["name"]=="X-CSRF-Token" for param in op["parameters"]) for op in writes)
