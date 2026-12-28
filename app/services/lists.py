"""片单查询使用只读快照，写入由调用方提供本次用户事务的字典游标。"""
from app.services.movies import _page, _rows, attach_scores

HEAD = """
    SELECT l.list_id, l.name, l.description, l.owner_id, u.nickname AS owner_nickname,
           l.created_at, (SELECT count(*) FROM movie_list_items i
                          WHERE i.list_id=l.list_id) AS item_count
    FROM movie_lists l JOIN users u ON u.user_id=l.owner_id
"""
BY_OWNER = " WHERE (%(owner)s IS NULL OR l.owner_id=%(owner)s)"


def browse(cur, owner_id, page, size):
    params = {"owner": owner_id, "size": size, "offset": (page - 1) * size}
    cur.execute("SELECT count(*) FROM movie_lists l" + BY_OWNER, params)
    total = cur.fetchone()[0]
    cur.execute(HEAD + BY_OWNER + """
                ORDER BY l.created_at DESC, l.list_id DESC
                LIMIT %(size)s OFFSET %(offset)s""", params)
    return _page(_rows(cur), total, page, size)


def detail(cur, list_id):
    cur.execute(HEAD + " WHERE l.list_id=%s", (list_id,))
    headers = _rows(cur)
    if not headers:
        return None
    cur.execute("""SELECT i.movie_id, m.title, m.release_year, i.recommendation, i.added_at
                   FROM movie_list_items i JOIN movies m USING (movie_id)
                   WHERE i.list_id=%s ORDER BY i.added_at DESC, i.movie_id""", (list_id,))
    items = _rows(cur)
    attach_scores(cur, items)
    return dict(headers[0], items=items)


def create(cur, owner_id, name, description):
    cur.execute("""INSERT INTO movie_lists(owner_id,name,description) VALUES (%s,%s,%s)
                   RETURNING list_id""", (owner_id, name, description))
    cur.execute(HEAD + " WHERE l.list_id=%s", (cur.fetchone()["list_id"],))
    return cur.fetchone()


def lock_owner(cur, list_id):
    # 直到提交才释放锁，避免核对归属后片单被并发删除。
    cur.execute("SELECT owner_id FROM movie_lists WHERE list_id=%s FOR UPDATE", (list_id,))
    row = cur.fetchone()
    return row["owner_id"] if row else None


def add(cur, list_id, movie_id, recommendation):
    cur.execute("""INSERT INTO movie_list_items(list_id,movie_id,recommendation)
                   VALUES (%s,%s,%s) ON CONFLICT (list_id,movie_id) DO NOTHING
                   RETURNING list_id,movie_id,recommendation,added_at""",
                (list_id, movie_id, recommendation))
    return cur.fetchone()


def recommend(cur, list_id, movie_id, recommendation):
    cur.execute("""UPDATE movie_list_items SET recommendation=%s
                   WHERE list_id=%s AND movie_id=%s
                   RETURNING list_id,movie_id,recommendation,added_at""",
                (recommendation, list_id, movie_id))
    return cur.fetchone()


def remove(cur, list_id, movie_id):
    cur.execute("DELETE FROM movie_list_items WHERE list_id=%s AND movie_id=%s",
                (list_id, movie_id))
    return cur.rowcount == 1


def delete(cur, list_id):
    # 只删已锁定的父行，关联明细由外键级联清除。
    cur.execute("DELETE FROM movie_lists WHERE list_id=%s", (list_id,))
