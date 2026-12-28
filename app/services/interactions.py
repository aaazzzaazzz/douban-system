"""单条互动的参数化 SQL。所有访问都限定到服务端识别的当前用户。"""


class RatingExists(Exception):
    """已投票，再次提交新增请求不能覆盖原评分。"""


class NotOwned(Exception):
    """短评存在但不允许当前用户修改。"""


def set_status(cur, uid, mid, status):
    cur.execute("""
        INSERT INTO movie_statuses AS current_status (user_id, movie_id, status)
        VALUES (%s, %s, %s)
        ON CONFLICT (user_id, movie_id) DO UPDATE SET
          status = excluded.status,
          updated_at = CASE WHEN current_status.status = excluded.status
                            THEN current_status.updated_at ELSE clock_timestamp() END
        RETURNING movie_id, status, updated_at""", (uid, mid, status))
    return cur.fetchone()


def clear_status(cur, uid, mid):
    cur.execute("""DELETE FROM movie_statuses WHERE user_id=%s AND movie_id=%s
                   RETURNING movie_id""", (uid, mid))
    return cur.fetchone()


def add_rating(cur, uid, mid, stars):
    cur.execute("""INSERT INTO ratings (user_id, movie_id, stars) VALUES (%s, %s, %s)
                   ON CONFLICT (user_id, movie_id) DO NOTHING
                   RETURNING movie_id, stars, created_at, updated_at""", (uid, mid, stars))
    row = cur.fetchone()
    if row is None:
        raise RatingExists()
    return row


def change_rating(cur, uid, mid, stars):
    cur.execute("""UPDATE ratings SET stars=%s, updated_at=clock_timestamp()
                   WHERE user_id=%s AND movie_id=%s
                   RETURNING movie_id, stars, created_at, updated_at""", (stars, uid, mid))
    return cur.fetchone()


def remove_rating(cur, uid, mid):
    cur.execute("""DELETE FROM ratings WHERE user_id=%s AND movie_id=%s
                   RETURNING movie_id""", (uid, mid))
    return cur.fetchone()


def add_review(cur, uid, mid, body):
    cur.execute("""INSERT INTO reviews (user_id,movie_id,origin,body,published_at,updated_at)
                   VALUES (%s,%s,'local',%s,now(),now())
                   RETURNING review_id, movie_id, body, published_at, updated_at""",
                (uid, mid, body))
    return cur.fetchone()


def _review_result(cur, rid):
    row = cur.fetchone()
    if row is None:
        # 只区分 403 和 404。实际修改的资格已在同一条写语句中检查。
        cur.execute("SELECT 1 FROM reviews WHERE review_id=%s", (rid,))
        if cur.fetchone():
            raise NotOwned()
    return row


def change_review(cur, uid, rid, body):
    cur.execute("""UPDATE reviews SET body=%s, updated_at=clock_timestamp()
                   WHERE review_id=%s AND user_id=%s AND origin='local'
                   RETURNING review_id, movie_id, body, published_at, updated_at""",
                (body, rid, uid))
    return _review_result(cur, rid)


def remove_review(cur, uid, rid):
    cur.execute("""DELETE FROM reviews
                   WHERE review_id=%s AND user_id=%s AND origin='local'
                   RETURNING review_id""", (rid, uid))
    return _review_result(cur, rid)


def my_movie(cur, uid, mid):
    cur.execute("""SELECT m.movie_id, s.status, r.stars,
                          ARRAY(SELECT review_id FROM reviews
                                WHERE movie_id=m.movie_id AND user_id=%s AND origin='local'
                                ORDER BY published_at DESC, review_id DESC) AS review_ids
                   FROM movies m
                   LEFT JOIN movie_statuses s ON s.movie_id=m.movie_id AND s.user_id=%s
                   LEFT JOIN ratings r ON r.movie_id=m.movie_id AND r.user_id=%s
                   WHERE m.movie_id=%s""", (uid, uid, uid, mid))
    return cur.fetchone()
