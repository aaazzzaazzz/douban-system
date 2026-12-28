"""第 13 轮，隔离 PostgreSQL + Uvicorn。用户操作通过 HTTP，同刻排序用 SQL 夹具，独立连接核对原表。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from threading import Barrier

import pytest

FOLLOWING = "/api/me/following"
FOLLOWERS = "/api/me/followers"
FEED = "/api/me/feed"
RECORDS = "/api/me/records"


def call(client, method, path, status=200, **kwargs):
    response = client.request(method, path, **kwargs)
    assert response.status_code == status, (method, path, response.status_code, status)
    if status != 204:
        return response.json()


def get(client, path, **params):
    return call(client, "GET", path, params=params)


def review(client, lab, body):
    return call(client, "POST", lab.path+"/reviews", 201, json={"body": body})


@pytest.fixture
def members(lab):
    with lab.client() as a, lab.client() as b, lab.client() as c:
        yield a, b, c, lab.member(a, "甲"), lab.member(b, "乙"), lab.member(c, "丙")


def test_three_members(lab, members):
    a, b, c, aid, bid, cid = members
    report = lab.report["social"] = dict(users={"A": aid, "B": bid, "C": cid})
    target = f"{FOLLOWING}/{bid}"
    assert get(a, FEED)["total"] == 0
    edge = call(a, "POST", target, 201)
    call(a, "POST", target, 409)
    call(a, "POST", f"{FOLLOWING}/{aid}", 422)
    edges = lab.sql("SELECT follower_id,followed_id FROM follows WHERE follower_id=%s", (aid,))
    assert edges == [(aid, bid)]
    assert (edge["follower_id"], edge["followed_id"]) == (aid, bid)
    outgoing, incoming = get(a, FOLLOWING), get(b, FOLLOWERS)
    assert outgoing["items"] == [dict(user_id=bid, nickname="乙", followed_at=edge["created_at"])]
    assert incoming["items"] == [dict(user_id=aid, nickname="甲", followed_at=edge["created_at"])]
    assert not get(a, FOLLOWERS)["items"] and not get(b, FOLLOWING)["items"]
    report.update(edges=edges, following=outgoing, followers=incoming, duplicate=409, self_follow=422)

    rating = lab.path + "/rating"
    b_vote = call(b, "POST", rating, 201, json={"stars": 5})
    b_review = review(b, lab, "乙的临时短评")
    c_vote = call(c, "POST", rating, 201, json={"stars": 2})
    c_review = review(c, lab, "丙的临时短评")
    rid = b_review["review_id"]
    report["inputs"] = dict(B=[b_vote, b_review], C=[c_vote, c_review])
    votes = lab.sql("""SELECT user_id,stars::int,created_at FROM ratings
                       WHERE user_id=ANY(%s) AND movie_id=%s ORDER BY user_id""", ([bid,cid],lab.mid))
    reviews = lab.sql("""SELECT user_id,review_id,body,published_at FROM reviews
                         WHERE user_id=ANY(%s) AND movie_id=%s ORDER BY user_id""", ([bid,cid],lab.mid))
    for vote, row, uid, v, r in zip(votes,reviews,[bid,cid],[b_vote,c_vote],[b_review,c_review]):
        assert vote == (uid, v["stars"], datetime.fromisoformat(v["created_at"]))
        assert row == (uid, r["review_id"], r["body"], datetime.fromisoformat(r["published_at"]))
    title = lab.sql("SELECT title FROM movies WHERE movie_id=%s", (lab.mid,))[0][0]
    common = dict(actor_id=bid, nickname="乙", movie_id=lab.mid, title=title)
    events = [dict(common, kind="rating", published_at=b_vote["created_at"], stars=5,
                   review_id=None, body=None, like_count=None),
              dict(common, kind="review", published_at=b_review["published_at"], stars=None,
                   review_id=rid, body=b_review["body"], like_count=0)]
    events.sort(key=lambda e: datetime.fromisoformat(e["published_at"]), reverse=True)
    initial = get(a, FEED)
    assert initial["items"] == events and initial["total"] == 2
    assert get(b, FEED)["items"] == []
    report["feed"] = initial

    # 同一人的四类记录同时存在，不能把关注对象或点赞当作本人创作。
    call(b, "PUT", lab.path+"/status", json={"status":"watched"})
    header = call(b, "POST", "/api/lists", 201, json={"name":"临时收藏"})
    call(b, "POST", header["detail_url"]+"/items", 201, json={"movie_id":lab.mid})
    personal = get(b, RECORDS)
    assert {k:len(v) for k,v in personal.items()} == dict(statuses=1,ratings=1,reviews=1,lists=1)
    assert personal["statuses"][0]["status"] == "watched"
    assert personal["ratings"][0]["stars"] == 5
    assert personal["reviews"][0]["review_id"] == rid
    assert personal["lists"][0]["items"][0]["movie_id"] == lab.mid
    assert get(b, personal["lists"][0]["detail_url"])["items"] == personal["lists"][0]["items"]
    report["records"] = personal

    like = f"/api/me/likes/{rid}"
    report["likes"] = []
    for method, expected in [("GET",0),("PUT",1),("PUT",1),("DELETE",0),("DELETE",0)]:
        state = call(a, method, like)
        assert state == dict(review_id=rid, liked=bool(expected), like_count=expected)
        assert get(a, like) == state
        counts = lab.sql("""SELECT (SELECT count(*) FROM review_likes WHERE review_id=%s),
                             like_count FROM review_like_stats WHERE review_id=%s""", (rid,rid))
        assert counts == [(expected,expected)]
        public, = [r for r in get(a,lab.path+"/reviews",page_size=100)["items"] if r["review_id"]==rid]
        assert public["author_id"] == bid and public["like_count"] == expected
        assert get(b,RECORDS)["reviews"][0]["like_count"] == expected
        assert all(not group for group in get(a,RECORDS).values())
        assert get(a,FEED)["items"] == [dict(e,like_count=expected) if e["kind"]=="review"
                                         else e for e in events]
        report["likes"].append(dict(method=method, state=state, raw_and_view=counts[0]))

    call(a, "PUT", like)
    assert call(c, "PUT", like)["like_count"] == 2
    assert call(c, "DELETE", like) == dict(review_id=rid, liked=False, like_count=1)
    assert get(a,like)["liked"]
    call(c, "PUT", like)
    call(b, "PATCH", rating, json={"stars":3})
    call(b, "PATCH", f"/api/reviews/{rid}", json={"body":"乙已编辑"})
    edited = get(a,FEED)["items"]
    assert edited == [dict(e, stars=3) if e["kind"]=="rating" else
                      dict(e, body="乙已编辑", like_count=2) for e in events]
    report["edited"] = edited
    call(a, "DELETE", target, 204)
    assert get(a, FOLLOWING)["items"] == get(b,FOLLOWERS)["items"] == []
    report["unfollowed"] = get(a, FEED)
    assert report["unfollowed"]["total"] == 0 and not report["unfollowed"]["items"]
    assert lab.sql("SELECT count(*) FROM follows WHERE follower_id=%s",(aid,)) == [(0,)]
    call(a, "POST", target, 201)
    assert get(a, FEED)["items"] == edited
    before = lab.sql("SELECT count(*) FROM review_likes WHERE review_id=%s",(rid,))[0][0]
    call(b, "DELETE", f"/api/reviews/{rid}", 204)
    after = lab.sql("SELECT count(*) FROM review_likes WHERE review_id=%s",(rid,))[0][0]
    assert (before, after) == (2,0)
    assert get(a,FEED)["items"] == [e for e in edited if e["kind"]=="rating"]
    call(a, "GET", like, 404)
    call(a, "PUT", like, 404)
    call(b, "DELETE", rating, 204)
    assert get(a,FEED)["items"] == []
    assert get(b,RECORDS)["ratings"] == get(b,RECORDS)["reviews"] == []
    assert get(c,RECORDS)["reviews"][0]["review_id"] == c_review["review_id"]
    report["after_delete"] = dict(likes_before=before, likes_after=after, feed=get(a,FEED))


def test_forbidden_and_missing(lab, members):
    a, b, _, aid, bid, _ = members
    rid = review(a, lab, "禁止自赞")["review_id"]
    external = lab.sql("SELECT min(review_id) FROM reviews WHERE origin='douban'")[0][0]
    for review_id in (rid, external):
        path = f"/api/me/likes/{review_id}"
        for method in ("PUT","DELETE"):
            call(a, method, path, 403)
        assert get(a,path) == dict(review_id=review_id, liked=False, like_count=0)
    assert lab.sql("SELECT count(*) FROM review_likes WHERE review_id=ANY(%s)", ([rid,external],)) == [(0,)]
    call(a,"POST",FOLLOWING+"/2147483647",404)
    call(a,"DELETE",f"{FOLLOWING}/{bid}",404)
    call(a,"POST",FOLLOWING+"/0",422)
    call(a,"POST",f"{FOLLOWING}/{bid}?user_id={bid}",422)
    call(b,"PUT",f"/api/me/likes/{rid}?user_id={aid}",422)
    assert get(a,FOLLOWING)["total"] == 0
    assert get(b,f"/api/me/likes/{rid}")["like_count"] == 0
    lab.report["forbidden"] = dict(self_like=403,external_like=403,external_id=external,rows=0)


def test_requires_session_and_csrf(lab, members):
    a,b,_,_,bid,_ = members
    rid = review(b,lab,"登录检查")["review_id"]
    like = f"/api/me/likes/{rid}"
    target = f"{FOLLOWING}/{bid}"
    with lab.client() as guest, lab.client() as no_header:
        no_header.cookies.update(a.cookies)
        for path in (FEED, FOLLOWERS, FOLLOWING, like):
            call(guest, "GET", path, 401)
        for method,path in [("POST",target),("DELETE",target),("PUT",like),("DELETE",like)]:
            call(guest,method,path,401)
            call(no_header,method,path,403)
        assert get(a,like)["like_count"] == get(a,FOLLOWING)["total"] == 0


@pytest.mark.parametrize("path", [FEED, FOLLOWING, FOLLOWERS])
def test_invalid_pagination(pair, path):
    call(pair[0], "GET", path, 422, params={"page":0})
    call(pair[0], "GET", path, 422, params={"page_size":101})


def test_tied_events_and_paging(lab, members):
    a,b,c,aid,bid,cid = members
    # 只在隔离库中用同一事务的 now() 制造相同时间戳，包含同人同片的两条短评。
    with closing(lab.fixture_connection()) as conn, conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO follows(follower_id,followed_id)
                       VALUES (%s,%s),(%s,%s),(%s,%s)""",(aid,bid,aid,cid,cid,bid))
        cur.execute("""INSERT INTO ratings(user_id,movie_id,stars)
                       VALUES (%s,%s,1),(%s,%s,4)""",(cid,lab.mid,bid,lab.mid))
        ids = []
        for text in ["同刻甲","同刻乙"]:
            cur.execute("""INSERT INTO reviews(user_id,movie_id,body,origin,published_at,updated_at)
                           VALUES (%s,%s,%s,'local',now(),now()) RETURNING review_id""",
                        (bid,lab.mid,text))
            ids.append(cur.fetchone()[0])
    for client, path, expected in [(a,FOLLOWING,[bid,cid]), (b,FOLLOWERS,[aid,cid])]:
        assert [get(client,path,page=p,page_size=1)["items"][0]["user_id"]
                for p in (1,2)] == expected
    full = get(a,FEED)
    assert len({r["published_at"] for r in full["items"]}) == 1
    assert [(e["kind"],e["actor_id"],e["review_id"]) for e in full["items"]] == [
        ("rating",bid,None),("rating",cid,None),("review",bid,ids[0]),("review",bid,ids[1])]
    pages = [get(a,FEED,page=i,page_size=1) for i in range(1,6)]
    assert all(page["total_pages"]==page["total"]==4 for page in pages)
    assert [row for page in pages for row in page["items"]] == full["items"]
    assert pages[-1]["items"] == [] and get(a,FEED) == full
    lab.report["ties"] = full


def test_concurrent_follow_and_like(lab, members):
    a,b,_,aid,bid,_ = members
    rid = review(b,lab,"并发点赞")["review_id"]

    def race(method, path):
        barrier = Barrier(2, timeout=10)

        def send(_):
            with lab.client() as client:
                client.cookies.update(a.cookies)
                client.headers["X-CSRF-Token"] = a.headers["X-CSRF-Token"]
                barrier.wait()
                return client.request(method, path)

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(send, range(2)))

    codes = sorted(r.status_code for r in race("POST",f"{FOLLOWING}/{bid}"))
    assert codes == [201,409]
    assert lab.sql("SELECT followed_id FROM follows WHERE follower_id=%s",(aid,)) == [(bid,)]
    results = race("PUT",f"/api/me/likes/{rid}")
    assert all(r.status_code == 200 and r.json()["like_count"] == 1 for r in results)
    assert lab.sql("SELECT user_id FROM review_likes WHERE review_id=%s",(rid,)) == [(aid,)]
    lab.report["races"] = dict(follow_codes=codes, likes=[r.json() for r in results],
                               follow_rows=1,like_rows=1)
