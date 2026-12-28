"""点赞、关注和当前关注对象的动态。所有 SQL 参数均由驱动绑定。"""
from app.services.movies import _page, _rows


def like_state(cur, uid, rid):
    cur.execute("""SELECT s.review_id, s.like_count,
                          EXISTS (SELECT 1 FROM review_likes l
                                  WHERE l.review_id=s.review_id AND l.user_id=%s) AS liked
                   FROM review_like_stats s WHERE s.review_id=%s""", (uid, rid))
    return cur.fetchone()


def set_like(cur, uid, rid, liked):
    # 同一短评的写操作串行，避免计数查询与删评交错。外部行在更新策略下不可锁。
    cur.execute("""SELECT user_id FROM reviews
                   WHERE review_id=%s AND origin='local' FOR UPDATE""", (rid,))
    target = cur.fetchone()
    if target is None:
        cur.execute("SELECT 1 FROM reviews WHERE review_id=%s", (rid,))
        if cur.fetchone():
            raise LikeDenied("豆瓣示例短评仅供展示")
        return None
    if target["user_id"] == uid:
        raise LikeDenied("不能给自己的短评点赞")
    if liked:
        cur.execute("""INSERT INTO review_likes(review_id,user_id) VALUES (%s,%s)
                       ON CONFLICT (review_id,user_id) DO NOTHING""", (rid, uid))
    else:
        cur.execute("DELETE FROM review_likes WHERE review_id=%s AND user_id=%s", (rid, uid))
    return like_state(cur, uid, rid)


class LikeDenied(Exception):
    pass


def follow(cur, uid, target):
    cur.execute("""INSERT INTO follows(follower_id,followed_id) VALUES (%s,%s)
                   ON CONFLICT (follower_id,followed_id) DO NOTHING
                   RETURNING follower_id,followed_id,created_at""", (uid, target))
    return cur.fetchone()


def unfollow(cur, uid, target):
    cur.execute("DELETE FROM follows WHERE follower_id=%s AND followed_id=%s", (uid, target))
    return cur.rowcount == 1


def people(cur, uid, page, size, *, followers):
    # 两个固定方向，展示的始终是关系另一端的用户。
    relation = ("""FROM follows f JOIN users u ON u.user_id=f.follower_id
                   WHERE f.followed_id=%s""" if followers else
                """FROM follows f JOIN users u ON u.user_id=f.followed_id
                   WHERE f.follower_id=%s""")
    cur.execute("SELECT count(*) " + relation, (uid,))
    total = cur.fetchone()[0]
    cur.execute("SELECT u.user_id,u.nickname,f.created_at AS followed_at " + relation + """
                 ORDER BY f.created_at DESC,u.user_id LIMIT %s OFFSET %s""",
                (uid, size, (page-1)*size))
    return _page(_rows(cur), total, page, size)


# 当前关注关系决定可见性。修改保留首次发表时间，原行删除后活动自然消失。
EVENTS = """
    WITH watched AS (
        SELECT followed_id AS actor_id FROM follows WHERE follower_id=%s
    ), events AS (
        SELECT w.actor_id, a.movie_id, 'rating'::text AS kind, a.created_at AS published_at,
               a.stars, NULL::integer AS review_id, NULL::text AS body
        FROM watched w JOIN ratings a ON a.user_id=w.actor_id
        UNION ALL
        SELECT w.actor_id, r.movie_id, 'review', r.published_at,
               NULL::numeric, r.review_id, r.body
        FROM watched w JOIN reviews r ON r.user_id=w.actor_id WHERE r.origin='local'
    )
"""


def feed(cur, uid, page, size):
    cur.execute(EVENTS + "SELECT count(*) FROM events", (uid,))
    total = cur.fetchone()[0]
    cur.execute(EVENTS + """
        SELECT e.*, u.nickname, m.title, s.like_count
        FROM events e JOIN users u ON u.user_id=e.actor_id
        JOIN movies m ON m.movie_id=e.movie_id
        LEFT JOIN review_like_stats s ON s.review_id=e.review_id
        ORDER BY e.published_at DESC, e.kind, e.actor_id, e.movie_id, e.review_id
        LIMIT %s OFFSET %s""", (uid, size, (page-1)*size))
    return _page(_rows(cur), total, page, size)
