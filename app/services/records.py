"""个人记录的只读查询。"""
from decimal import Decimal

from app.services.movies import attach_scores
from scripts.db_config import read_snapshot


def get_personal_records(conn, user_id: int) -> dict:
    with read_snapshot(conn) as cur:
        cur.execute(
            """SELECT ms.movie_id, m.title, m.release_year, ms.status, ms.updated_at
               FROM movie_statuses AS ms JOIN movies AS m USING (movie_id)
               WHERE ms.user_id = %s
               ORDER BY ms.updated_at DESC, ms.movie_id""",
            (user_id,),
        )
        statuses = [
            {"movie_id": row[0], "title": row[1], "release_year": row[2],
             "status": row[3], "updated_at": row[4]}
            for row in cur.fetchall()
        ]

        cur.execute(
            """SELECT r.movie_id, m.title, m.release_year, r.stars,
                      r.created_at, r.updated_at
               FROM ratings AS r JOIN movies AS m USING (movie_id)
               WHERE r.user_id = %s
               ORDER BY r.updated_at DESC, r.movie_id""",
            (user_id,),
        )
        ratings = [
            {"movie_id": row[0], "title": row[1], "release_year": row[2],
             "stars": int(row[3]) if isinstance(row[3], Decimal) else row[3],
             "created_at": row[4], "updated_at": row[5]}
            for row in cur.fetchall()
        ]

        cur.execute(
            """SELECT r.review_id, r.movie_id, m.title, m.release_year, r.body,
                      r.published_at, r.updated_at, s.like_count
               FROM reviews AS r JOIN movies AS m USING (movie_id)
               JOIN review_like_stats AS s USING (review_id)
               WHERE r.user_id = %s AND r.origin = 'local'
               ORDER BY r.published_at DESC, r.review_id DESC""",
            (user_id,),
        )
        reviews = [
            {"review_id": row[0], "movie_id": row[1], "title": row[2],
             "release_year": row[3], "body": row[4],
             "published_at": row[5], "updated_at": row[6], "like_count": row[7]}
            for row in cur.fetchall()
        ]

        cur.execute(
            """SELECT list_id, name, description, created_at
               FROM movie_lists WHERE owner_id = %s
               ORDER BY created_at DESC, list_id DESC""",
            (user_id,),
        )
        lists = [
            {"list_id": row[0], "name": row[1], "description": row[2],
             "created_at": row[3], "items": []}
            for row in cur.fetchall()
        ]
        by_id = {item["list_id"]: item for item in lists}

        if lists:
            cur.execute(
                """SELECT li.list_id, li.movie_id, m.title, m.release_year,
                          li.recommendation, li.added_at
                   FROM movie_list_items AS li
                   JOIN movie_lists AS l ON l.list_id = li.list_id
                   JOIN movies AS m ON m.movie_id = li.movie_id
                   WHERE l.owner_id = %s
                   ORDER BY li.list_id, li.added_at DESC, li.movie_id""",
                (user_id,),
            )
            for row in cur.fetchall():
                by_id[row[0]]["items"].append(
                    {"movie_id": row[1], "title": row[2], "release_year": row[3],
                     "recommendation": row[4], "added_at": row[5]}
                )

        items = [item for group in lists for item in group["items"]]
        attach_scores(cur, statuses + ratings + reviews + items)

    return {"statuses": statuses, "ratings": ratings, "reviews": reviews, "lists": lists}
