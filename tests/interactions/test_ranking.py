"""第 11 轮。真实 HTTP 写入、PostgreSQL 原票、视图及所有读取入口逐步核对。"""
from contextlib import closing
import secrets

import pytest


BOARD = "/api/movies/top-rated"
FIELDS = ("average_rating", "rating_count", "star_1", "star_2", "star_3", "star_4", "star_5")


def read(client, path, **params):
    result = client.get(path, params=params)
    assert result.status_code == 200, path
    return result.json()


def write(client, method, path, data, status):
    result = client.request(method, path, json=data)
    assert result.status_code == status, (path, result.status_code)
    if status != 204:
        return result.json()


def scores(row):
    return [row[field] for field in FIELDS]


def one(items, mid):
    movie, = [item for item in items if item["movie_id"] == mid]
    return movie


def related_counts(lab):
    return list(lab.sql("""
        SELECT (SELECT count(*) FROM movie_genres WHERE movie_id=%s),
               (SELECT count(*) FROM reviews WHERE movie_id=%s),
               (SELECT count(*) FROM review_likes JOIN reviews USING(review_id)
                WHERE movie_id=%s)""", (lab.mid,)*3)[0])


def snapshot(lab, a, guest, users, step, votes, expected, order):
    mid = lab.mid
    raw = lab.sql("SELECT user_id,stars::int FROM ratings WHERE movie_id=%s ORDER BY user_id", (mid,))
    actual_votes = {users[uid]: value for uid,value in raw}
    assert actual_votes == votes
    view = list(lab.sql("""SELECT average_rating::float8,rating_count,
                           star_1,star_2,star_3,star_4,star_5
                           FROM movie_rating_stats WHERE movie_id=%s""", (mid,))[0])
    assert expected == view and sum(view[2:]) == view[1]
    # 独立于视图，直接用评分原表计算高分榜。
    db_order = [r[0] for r in lab.sql("""SELECT movie_id FROM ratings
                GROUP BY movie_id ORDER BY avg(stars) DESC, count(*) DESC, movie_id""")]
    assert db_order == order
    board = read(guest, BOARD)
    assert [m["movie_id"] for m in board["items"]] == order
    assert [m["rank"] for m in board["items"]] == list(range(1,len(order)+1))
    assert board["total"] == len(order)
    personal = read(a, "/api/me/records")
    api = {
        "stats": read(guest, lab.path+"/rating-stats"),
        "detail": read(guest, lab.path),
        "list": one(read(guest,"/api/movies")["items"],mid),
        "status_record": one(personal["statuses"],mid),
        "review_record": one(personal["reviews"],mid),
    }
    if "A" in votes:
        api["rating_record"] = one(personal["ratings"],mid)
        assert api["rating_record"]["stars"] == votes["A"]
    else:
        assert not any(row["movie_id"]==mid for row in personal["ratings"])
    if votes:
        api["board"] = one(board["items"],mid)
    for key, movie in api.items():
        assert scores(movie) == expected, key
        if key != "stats":
            assert (movie["douban_rating"],movie["rating_scale"]) == (9.4,10)
    record = dict(step=step, raw=actual_votes, expected=expected, view=view,
                  api={k:scores(row) for k,row in api.items()}, source=api["detail"]["douban_rating"],
                  distribution_sum=sum(view[2:]), ranking=order, related=related_counts(lab))
    lab.report["rating_steps"].append(record)
    print(step, "raw", actual_votes, "view", view, "api", record["api"]["stats"], "order", order)


def test_five_steps_and_independent_relations(lab, pair):
    a,b,aid,bid = pair
    users = {aid:"A",bid:"B"}
    target = lab.mid
    other = lab.sql("SELECT movie_id FROM movie_sources WHERE douban_id='1292052'")[0][0]
    rating = lab.path+"/rating"
    control = f"/api/movies/{other}/rating"
    lab.report["rating_steps"] = []
    lab.report["movies"] = {"target":target, "control":other}
    assert read(a, BOARD)["items"] == []
    write(a,"PUT",lab.path+"/status",{"status":"want"},200)
    review = write(a,"POST",lab.path+"/reviews",{"body":"统计核验临时短评"},201)["review_id"]
    write(a,"POST",control,{"stars":4},201)
    write(b,"POST",control,{"stars":3},201)
    assert read(b,f"/api/movies/{other}")["average_rating"] == 3.5

    with lab.client() as guest, lab.client() as c:
        cid = lab.member(c,"临时丙")
        # 标签和点赞只作隔离夹具，不开放后续轮次的接口。
        with closing(lab.connect()) as conn, conn, conn.cursor() as cur:
            cur.execute("INSERT INTO review_likes(review_id,user_id) VALUES (%s,%s),(%s,%s)",
                        (review,bid,review,cid))
        assert related_counts(lab) == [3,4,2]
        def check(*args):
            snapshot(lab,a,guest,users,*args)

        zero = [None,0,0,0,0,0,0]
        check("初始",{},zero,[other])
        write(a,"POST",rating,{"stars":5},201)
        write(b,"POST",rating,{"stars":3},201)
        check("A5 B3",{"A":5,"B":3},[4,2,0,0,1,0,1],[target,other])
        write(a,"PATCH",rating,{"stars":3},200)
        expected = [3,2,0,0,2,0,0]
        check("A改3",{"A":3,"B":3},expected,[other,target])
        naive = lab.sql("""SELECT count(*), count(DISTINCT stars) FROM ratings
                           JOIN movie_genres USING(movie_id) JOIN reviews USING(movie_id)
                           WHERE movie_id=%s""",(target,))[0]
        assert naive == (24,1)
        lab.report["naive_join"] = {"rows":naive[0],"distinct_stars":naive[1],"people":2}

        changes = []
        def unchanged(label, counts):
            assert related_counts(lab) == counts
            api = scores(read(guest,lab.path))
            assert api == expected
            assert scores(one(read(a,BOARD)["items"],target)) == expected
            changes.append(dict(action=label, related=counts, scores=api))

        with closing(lab.fixture_connection()) as conn, conn, conn.cursor() as cur:
            cur.execute("""INSERT INTO movie_genres(movie_id,genre_id)
                           SELECT %s,genre_id FROM genres WHERE genre_id NOT IN
                           (SELECT genre_id FROM movie_genres WHERE movie_id=%s)
                           ORDER BY genre_id LIMIT 1 RETURNING genre_id""",(target,target))
            genre = cur.fetchone()[0]
        unchanged("新增类型",[4,4,2])
        extra = write(b,"POST",lab.path+"/reviews",{"body":"附加临时评"},201)["review_id"]
        unchanged("新增短评",[4,5,2])
        with closing(lab.connect()) as conn, conn, conn.cursor() as cur:
            cur.execute("DELETE FROM review_likes WHERE review_id=%s AND user_id=%s",(review,cid))
        unchanged("撤销一次点赞",[4,5,1])
        write(b,"DELETE",f"/api/reviews/{extra}",None,204)
        with closing(lab.fixture_connection()) as conn, conn, conn.cursor() as cur:
            cur.execute("DELETE FROM movie_genres WHERE movie_id=%s AND genre_id=%s",(target,genre))
            cur.execute("INSERT INTO review_likes(review_id,user_id) VALUES (%s,%s)",(review,cid))
        unchanged("还原夹具",[3,4,2])
        lab.report["unrelated_changes"] = changes
        write(b,"DELETE",rating,None,204)
        check("B撤分",{"A":3},[3,1,0,0,1,0,0],[other,target])
        write(a,"DELETE",rating,None,204)
        check("A撤分",{},zero,[other])
    write(a,"DELETE",control,None,204)
    write(b,"DELETE",control,None,204)
    write(a,"DELETE",f"/api/reviews/{review}",None,204)
    write(a,"DELETE",lab.path+"/status",None,204)
    assert read(a,BOARD) == dict(total=0,page=1,page_size=10,total_pages=0,items=[])


def test_precision_ties_all_levels_and_paging(lab):
    mids = [r[0] for r in lab.sql("SELECT movie_id FROM movies ORDER BY movie_id LIMIT 5")]
    more, higher, small, large, all_stars = mids
    # higher = 46/13，more = 56/16，均显示 3.5 时仍须 higher 在前。
    ballots = {more:[3,4]*8, higher:[3]*6+[4]*7, small:[3,4], large:[3,4], all_stars:[1,2,3,4,5]}
    with closing(lab.connect()) as conn, conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO users(username,nickname,password_hash)
                       SELECT %s||i,'临时统计夹具','unused' FROM generate_series(1,16) AS i
                       RETURNING user_id""", ("score_"+secrets.token_hex(4),))
        ids = [row[0] for row in cur.fetchall()]
        cur.executemany("INSERT INTO ratings(user_id,movie_id,stars) VALUES (%s,%s,%s)",
                        [(uid,mid,star) for mid,votes in ballots.items() for uid,star in zip(ids,votes)])
    try:
        with lab.client() as guest:
            pages = [read(guest,BOARD,page=p,page_size=2) for p in range(1,5)]
            assert all(p["total"]==5 and p["total_pages"]==3 for p in pages)
            assert [len(p["items"]) for p in pages] == [2,2,1,0]
            items = [m for p in pages for m in p["items"]]
            assert [m["rank"] for m in items] == [1,2,3,4,5]
            assert [m["movie_id"] for m in items] == [higher,more,small,large,all_stars]
            assert scores(items[-1]) == [3,5,1,1,1,1,1]
            for row in items:
                values = ballots[row["movie_id"]]
                assert row["average_rating"] == pytest.approx(sum(values)/len(values))
                assert row["rating_count"] == len(values)
                assert scores(row)[2:] == [values.count(i) for i in range(1,6)]
            lab.report["ties"] = [dict(rank=r["rank"],id=r["movie_id"],scores=scores(r)) for r in items]
    finally:
        with closing(lab.connect()) as conn, conn, conn.cursor() as cur:
            cur.execute("DELETE FROM ratings WHERE user_id=ANY(%s)",(ids,))


@pytest.mark.parametrize("params",[{"page":0},{"page_size":0},{"page_size":101},{"page":"a"}])
def test_ranking_invalid_paging(lab,params):
    with lab.client() as guest:
        assert guest.get(BOARD,params=params).status_code == 422
