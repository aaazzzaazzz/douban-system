"""PostgreSQL 14 integration checks. All data below are disposable fixtures."""
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from decimal import Decimal

import psycopg2


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


TABLES = {
    "users": "user_id username password_hash nickname registered_at session_version",
    "movies": "movie_id title raw_title original_title release_year summary",
    "directors": "director_id name",
    "genres": "genre_id name",
    "movie_directors": "movie_id director_id billing_order",
    "movie_genres": "movie_id genre_id",
    "movie_sources": "movie_id douban_id source_url source_mode captured_at time_basis sha256 douban_rating rating_scale",
    "movie_statuses": "user_id movie_id status updated_at",
    "ratings": "user_id movie_id stars created_at updated_at",
    "reviews": "review_id movie_id origin user_id source_id body published_at updated_at source_movie_id",
    "review_likes": "review_id user_id created_at",
    "movie_lists": "list_id owner_id name description created_at",
    "movie_list_items": "list_id movie_id recommendation added_at",
    "follows": "follower_id followed_id created_at",
}
REFERENCES = {
    "movie_directors": "movie_id:movies:c director_id:directors:r",
    "movie_genres": "movie_id:movies:c genre_id:genres:r",
    "movie_sources": "movie_id:movies:c",
    "movie_statuses": "user_id:users:c movie_id:movies:r",
    "ratings": "user_id:users:c movie_id:movies:r",
    "reviews": "movie_id:movies:r user_id:users:c source_movie_id:movie_sources:r",
    "review_likes": "review_id:reviews:c user_id:users:c",
    "movie_lists": "owner_id:users:c",
    "movie_list_items": "list_id:movie_lists:c movie_id:movies:r",
    "follows": "follower_id:users:c followed_id:users:c",
}
INDEXES = {
    "reviews_external_uidx": "reviews USING btree (source_id) WHERE (origin = 'douban'::text)",
    "movies_title_idx": "movies USING btree (title)",
    "genres_movies_idx": "movie_genres USING btree (genre_id, movie_id)",
    "followers_idx": "follows USING btree (followed_id, follower_id)",
    "ratings_movie_idx": "ratings USING btree (movie_id, stars)",
    "lists_owner_idx": "movie_lists USING btree (owner_id, created_at DESC, list_id DESC)",
    "reviews_movie_idx": "reviews USING btree (movie_id, published_at DESC NULLS LAST, review_id DESC)",
    "reviews_author_idx": "reviews USING btree (user_id, published_at DESC, review_id DESC) WHERE (origin = 'local'::text)",
}


def check_catalog(cat):
    cols, keys, indexes = cat["columns"], cat["keys"], cat["indexes"]
    require(cat["tables"] == sorted(TABLES), cat["tables"])
    pk = {k["tab"]: k["definition"] for k in keys if k["kind"] == "p"}
    for t, fields in TABLES.items():
        require([a["col"] for a in cols if a["tab"] == t] == fields.split(), t)
        n = 2 if t in ("movie_genres","movie_directors","movie_statuses","ratings",
                       "review_likes","movie_list_items","follows") else 1
        require(pk[t] == "PRIMARY KEY (" + ", ".join(fields.split()[:n]) + ")", pk[t])
    nullable = {a["tab"]+"."+a["col"] for a in cols if not a["required"]}
    require(nullable == {"movies.original_title","movie_list_items.recommendation","reviews.user_id",
                         "reviews.source_id","reviews.updated_at","reviews.published_at","reviews.source_movie_id"}, nullable)
    require([a["col"] for a in cols if a["generated"] == "s"] == ["source_movie_id"], "generated")
    require({a["col"] for a in cols if a["typ"] == "numeric"} == {"stars","douban_rating"}, "numeric")
    identities = {"users", "movies", "directors", "genres", "reviews", "movie_lists"}
    for a in cols:
        col, tab = a["col"], a["tab"]
        if col in ("stars", "douban_rating"):
            expected_type = "numeric"
        elif col in ("release_year", "rating_scale", "billing_order"):
            expected_type = "smallint"
        elif col.endswith("_at"):
            expected_type = "timestamp with time zone"
            default = None if tab in ("reviews", "movie_sources") else "now()"
            require(a["expression"] == default, a)
        elif col == "session_version" or (col.endswith("_id") and col not in ("source_id", "douban_id")):
            expected_type = "integer"
        else:
            expected_type = "text"
        require(a["typ"] == expected_type, a)
        require(a["identity_kind"] == ("a" if tab in identities and a["pos"] == 1 else ""), a)
    require(all(x["valid"] for x in keys+indexes), "invalid objects")
    fk = [k for k in keys if k["kind"] == "f"]
    for t, links in REFERENCES.items():
        for link in links.split():
            col, parent, action = link.split(":")
            rule = "CASCADE" if action == "c" else "RESTRICT"
            parent_key = TABLES[parent].split()[0]
            expected = f"FOREIGN KEY ({col}) REFERENCES {parent}({parent_key}) ON DELETE {rule}"
            require(any(k["tab"] == t and k["upd"] == "a" and k["del"] == action and
                        k["definition"] == expected for k in fk), (t, expected, [k for k in fk if k["tab"] == t]))
    unique = {(k["tab"], k["definition"]) for k in keys if k["kind"] == "u"}
    require(unique == {("users","UNIQUE (username)"),("genres","UNIQUE (name)"),
                       ("movie_directors","UNIQUE (movie_id, billing_order)"),
                       ("movie_sources","UNIQUE (douban_id)")}, unique)
    for name, suffix in INDEXES.items():
        i = next(i for i in indexes if i["name"] == name)
        require(i["definition"].endswith(suffix) and i["uq"] == (name == "reviews_external_uidx"), i)
    require({t["name"] for t in cat["triggers"] if t["enabled"] == "O"} ==
            {"reviews_identity_guard","review_likes_guard"}, cat["triggers"])
    guard = next(t for t in cat["triggers"] if t["name"] == "review_likes_guard")
    require(guard["definer"] and guard["owner"] == "lab_owner" and
            guard["settings"] == ["search_path=pg_catalog, pg_temp"], guard)
    require(set(cat["views"]) == {"movie_rating_stats","review_like_stats"}, cat["views"])
    require(cat["rls"] == ["reviews"] and len(cat["policies"]) == 5, "reviews policies")
    counts = dict(tables=len(cat["tables"]), columns=len(cols), nullable=len(nullable),
                  pk=len(pk), unique=len(unique), fk=len(fk), cascade=sum(k["del"]=="c" for k in fk),
                  restrict=sum(k["del"]=="r" for k in fk), indexes=len(indexes),
                  pk_indexes=sum(i["pk"] for i in indexes), unique_indexes=sum(i["uq"] for i in indexes),
                  views=len(cat["views"]), triggers=len(cat["triggers"]))
    require(list(counts.values()) == [14,63,7,14,4,19,12,7,26,14,19,2,2], counts)
    return counts


OWNER, APP, IMPORT = "lab_owner", "lab_app", "lab_import"


class Checks:
    def __init__(self, connections, out):
        self.sessions = connections
        self.records = out["cases"]
        self.snapshot_sql = "SELECT " + ",".join(
            f"(SELECT jsonb_agg(to_jsonb(x) ORDER BY to_jsonb(x)) FROM {t} x)" for t in TABLES)

    def group(self, name, pre):
        self.name, self.pre, self.num = name, pre, 0

    def record(self, role, statement, expected, actual):
        self.num += 1
        code = f"{self.name}-{self.num:02d}"
        require(expected == actual, (code, role, statement, expected, actual))
        self.records.append(dict(id=code, role=role, pre=self.pre + "，接续前序已提交步骤",
                                 input=statement, expected=expected, actual=actual, result="PASS",
                                 evidence=f"cases/{code}"))

    def snapshot(self):
        with self.sessions[OWNER] as conn, conn.cursor() as cur:
            cur.execute(self.snapshot_sql)
            return cur.fetchone()

    def ok(self, query, expected=1, role=APP, args=None):
        with self.sessions[role] as conn, conn.cursor() as cur:
            cur.execute(query, args)
            actual = cur.fetchall() if cur.description else cur.rowcount
            self.record(role, cur.query.decode(), expected, actual)
            return actual

    def bad(self, query, state, label=None, role=APP, args=None):
        before = self.snapshot()
        with self.sessions[role] as conn, conn.cursor() as cur:
            statement = cur.mogrify(query,args).decode()
            cur.execute("SAVEPOINT negative_case")
            try:
                cur.execute(query, args)
            except psycopg2.Error as error:
                diagnostic = error.diag.constraint_name or error.diag.column_name
                # PG14 的 428C9 只在主消息中给出生成列名。
                if error.pgcode == "428C9" and diagnostic is None:
                    if '"source_movie_id"' in error.diag.message_primary:
                        diagnostic = "source_movie_id"
                actual = (error.pgcode, diagnostic)
                cur.execute("ROLLBACK TO SAVEPOINT negative_case")
                cur.execute("RELEASE SAVEPOINT negative_case")
            else:
                raise AssertionError(("unexpected acceptance", role, statement))
        require(before == self.snapshot(), ("changed after rollback", statement))
        self.record(role, statement, (state, label, "14表行不变"), (*actual, "14表行不变"))


def basic(t, root):
    t.group("D02", "fixtures.sql，101 已有第一导演和类型")
    ok, bad = t.ok, t.bad
    ok("SELECT count(*),count(DISTINCT name) FROM directors", [(2,1)])
    ok("SELECT count(*),count(DISTINCT title) FROM movies", [(12,1)])
    titles = (root/"sql/title_status.sql").read_text(encoding="utf8").strip().rstrip(";")
    ok("SELECT movie_id,title_status FROM ("+titles+") q WHERE movie_id<=102 ORDER BY 1",
       [(101,"unsplit"),(102,"explicit")])
    add = "INSERT INTO users(username,password_hash,nickname) VALUES (%s,%s,'样例')"
    ok(add, args=("new_test","fixture-only"))
    bad(add,"23505","users_username_key",args=("new_test","fixture-only"))
    bad(add,"23502","password_hash",args=("other",None))
    bad(add,"23514","users_hash_present",args=("other",""))
    bad(add,"23514","users_username_clean",args=(" other","fixture-only"))
    bad("UPDATE users SET session_version=-1 WHERE user_id=101","23514","users_version_valid")
    ok("INSERT INTO movie_lists(owner_id,name) VALUES (101,'非空对照') RETURNING description",[("",)])
    ok("DELETE FROM movie_lists WHERE owner_id=101 AND name='非空对照'")
    ok("INSERT INTO reviews(movie_id,origin,user_id,body,published_at,updated_at) "
       "VALUES (101,'local',101,'非空对照',now(),now())")
    ok("DELETE FROM reviews WHERE movie_id=101 AND body='非空对照'")
    for blank in ("\t","\u3000","\u200b"," \n\ufeff"):
        bad("INSERT INTO movie_lists(owner_id,name) VALUES (101,%s)","23514","lists_name_present",args=(blank,))
        bad("INSERT INTO reviews(movie_id,origin,user_id,body,published_at,updated_at) "
            "VALUES (101,'local',101,%s,now(),now())","23514","reviews_body_present",args=(blank,))
    bad("UPDATE movies SET original_title=' ' WHERE movie_id=101","23514","movies_original_valid",OWNER)
    bad("UPDATE movies SET release_year=1887 WHERE movie_id=101","23514","movies_year_valid",OWNER)
    ok("INSERT INTO movie_statuses VALUES (101,101,'want')")
    ok("UPDATE movie_statuses SET status='watching' WHERE user_id=101")
    ok("UPDATE movie_statuses SET status='watched' WHERE user_id=101")
    bad("UPDATE movie_statuses SET status='unknown' WHERE user_id=101","23514","status_valid")
    bad("INSERT INTO movie_statuses VALUES (101,101,'want')","23505","movie_statuses_pkey")
    ok("INSERT INTO ratings VALUES (101,101,4)")
    bad("INSERT INTO ratings VALUES (999,101,4)","23503","ratings_user_id_fkey")
    bad("INSERT INTO ratings VALUES (101,999,4)","23503","ratings_movie_id_fkey")
    ok("DELETE FROM ratings WHERE user_id=101 AND movie_id=101")
    bad("INSERT INTO movie_directors VALUES (101,102,1)","23505","billing_position_unique",IMPORT)
    bad("INSERT INTO movie_directors VALUES (101,101,2)","23505","movie_directors_pkey",IMPORT)
    bad("INSERT INTO movie_directors VALUES (101,102,0)","23514","billing_positive",IMPORT)
    ok("INSERT INTO movie_directors VALUES (101,102,2)",role=IMPORT)
    bad("INSERT INTO genres(name) VALUES ('类型甲')","23505","genres_name_key",IMPORT)
    bad("INSERT INTO movie_genres VALUES (101,101)","23505","movie_genres_pkey",IMPORT)


SOURCE = """INSERT INTO movie_sources VALUES
(%s,%s,'https://movie.douban.com/subject/'||%s||'/','offline','2020-01-01 00:00+00',
'user_provided',repeat('a',64),%s,%s)"""


def scores(t):
    t.group("D03", "101 号片无票，全部电影无来源")
    ok, bad = t.ok, t.bad
    vote = "INSERT INTO ratings(user_id,movie_id,stars) VALUES (101,101,%s) RETURNING stars"
    for value in (1, Decimal("3.0"),5):
        ok(vote, [(value,)], args=(value,))
        bad("INSERT INTO ratings VALUES (101,101,2)","23505","ratings_pkey")
        ok("UPDATE ratings SET stars=4,updated_at=now() WHERE user_id=101 RETURNING stars",[(4,)])
        bad("UPDATE ratings SET updated_at=created_at - interval '1 second' WHERE user_id=101",
            "23514","ratings_time_valid")
        ok("DELETE FROM ratings WHERE movie_id=101 AND user_id=101")
    for v in ("0","3.5","5.1","6"):
        bad(vote,"23514","ratings_stars_valid",args=(Decimal(v),))
    # psycopg2 2.9.11 会把 Decimal 正负无穷都绑定成 NaN。
    # 用相同的绑定和显式类型先读回，再验证写入，避免三个用例实为同一个值。
    for v in ("NaN","Infinity","-Infinity"):
        ok("SELECT %s::numeric::text",[(v,)],args=(v,))
        bad(vote.replace("%s","%s::numeric"),"23514","ratings_stars_valid",args=(v,))
    bad(vote,"23502","stars",args=(None,))
    for mid,score in ((101,Decimal("9.7")),(102,10)):
        ok(SOURCE+" RETURNING douban_rating",[(score,)],IMPORT,(mid,str(mid),str(mid),score,10))
    for score,scale,reason in ((Decimal("10.04"),10,"source_rating_valid"),(0,10,"source_rating_valid"),
                               (4,5,"source_scale_valid")):
        bad(SOURCE,"23514",reason,IMPORT,(103,"103","103",score,scale))
    bad(SOURCE,"23505","movie_sources_douban_id_key",IMPORT,(103,"101","101",9,10))
    bad(SOURCE,"23505","movie_sources_pkey",IMPORT,(101,"103","103",9,10))
    bad(SOURCE,"23514","source_url_valid",IMPORT,(103,"103","102",9,10))
    bad(SOURCE,"23514","source_id_valid",IMPORT,(103,"0","0",9,10))
    for column,value,rule in (("sha256","bad","source_digest_valid"),("source_mode","x","source_mode_valid"),
                              ("time_basis","x","source_time_valid")):
        bad(f"UPDATE movie_sources SET {column}=%s WHERE movie_id=101","23514",rule,OWNER,(value,))
    bad("UPDATE movie_sources SET captured_at=NULL WHERE movie_id=101","23502","captured_at",OWNER)


LOCAL = """INSERT INTO reviews(movie_id,origin,user_id,body,published_at,updated_at)
VALUES (103,'local',101,'测试本地评',now(),now()) RETURNING review_id,source_movie_id"""
EXTERNAL = """INSERT INTO reviews(movie_id,origin,source_id,body)
VALUES (103,'douban','8001','测试外评') RETURNING review_id,source_movie_id"""


def sources(t):
    t.group("D04", "103 片无来源，A 发布两条评，序列由数据库分配")
    ok, bad = t.ok, t.bad
    # 不依赖失败写入占用多少序列值。
    def publish(query, role, source):
        with t.sessions[role] as conn, conn.cursor() as cur:
            cur.execute(query)
            rid, ref = cur.fetchone()
            require(isinstance(rid,int) and rid>0, "id")
            t.record(role,query,("正整数",source),("正整数",ref))
            t.records[-1]["review_id"] = rid
            return rid

    a = publish(LOCAL,APP,None)
    b = publish(LOCAL,APP,None)
    require(a != b, "distinct reviews")
    bad(EXTERNAL,"23503","reviews_source_movie_id_fkey",IMPORT)
    ok(SOURCE,role=IMPORT,args=(103,"103","103",8,10))
    ext = publish(EXTERNAL,IMPORT,103)
    bad(EXTERNAL,"23505","reviews_external_uidx",IMPORT)
    bad("DELETE FROM movie_sources WHERE movie_id=103","23503","reviews_source_movie_id_fkey",OWNER)
    bad("INSERT INTO reviews(movie_id,origin,source_id,body,source_movie_id) "
        "VALUES(103,'douban','8002','测试',101)","428C9","source_movie_id",OWNER)
    insert = """INSERT INTO reviews(movie_id,body,origin,user_id,source_id,published_at,updated_at)
                VALUES (103,'正文',"""
    for combo in (
        "'local',NULL,NULL,now(),now()", "'local',101,'8002',now(),now()",
        "'local',101,NULL,NULL,now()", "'local',101,NULL,now(),NULL",
        "'local',101,NULL,now(),now()-interval '1 minute'",
        "'douban',101,'8002',NULL,NULL", "'douban',NULL,NULL,NULL,NULL",
        "'douban',NULL,'0',NULL,NULL", "'douban',NULL,'x',NULL,NULL",
        "'douban',NULL,'8002',now(),NULL", "'douban',NULL,'8002',NULL,now()",
        "'unknown',101,NULL,now(),now()"):
        bad(insert+combo+")","23514","reviews_origin_valid",OWNER)
    bad(f"UPDATE reviews SET source_id='8002' WHERE review_id={ext}","P5101","review_identity_fixed",OWNER)
    bad(f"UPDATE reviews SET source_id=NULL WHERE review_id={ext}","P5101","review_identity_fixed",OWNER)
    return a,b,ext


def likes(t,a,b,ext):
    t.group("D05", f"A 的两评 {a},{b} 及外评 {ext}，B=102")
    ok,bad = t.ok,t.bad
    view = f"SELECT review_id,like_count FROM review_like_stats WHERE review_id IN ({a},{b},{ext}) ORDER BY 1"
    first = f"INSERT INTO review_likes VALUES ({a},102)"
    second = f"INSERT INTO review_likes VALUES ({b},102)"
    ok(view,[(a,0),(b,0),(ext,0)])
    ok(first)
    ok(second)
    ok(view,[(a,1),(b,1),(ext,0)])
    bad(first,"23505","review_likes_pkey")
    bad(f"INSERT INTO review_likes VALUES ({a},101)","P5104","like_not_self")
    bad(f"INSERT INTO review_likes VALUES ({ext},102)","P5103","like_local_only")
    bad("INSERT INTO review_likes VALUES (9999,102)","23503","review_likes_review_id_fkey")
    change = f"UPDATE review_likes SET review_id={ext} WHERE review_id={a}"
    bad(change,"42501")
    bad(change,"P5102","like_identity_fixed",OWNER)
    bad(f"UPDATE review_likes SET user_id=101 WHERE review_id={a}","P5102","like_identity_fixed",OWNER)
    for field in ("user_id=102","movie_id=101","origin='douban',user_id=NULL,source_id='8002',"
                  "published_at=NULL,updated_at=NULL","source_id='8002'","published_at=NULL"):
        bad(f"UPDATE reviews SET {field} WHERE review_id={a}","P5101","review_identity_fixed",OWNER)
    ok(f"UPDATE reviews SET body='修订',updated_at=now() WHERE review_id={a}")
    ok(f"DELETE FROM review_likes WHERE review_id={a} AND user_id=102")
    ok(view,[(a,0),(b,1),(ext,0)])
    ok(first)
    ok(f"DELETE FROM reviews WHERE review_id={a}")
    ok(view,[(b,1),(ext,0)])
    ok("SELECT review_id,user_id FROM review_likes",[(b,102)])


def stats(t, root):
    t.group("D06","101 片仅来源分 9.7，起始无票，添加两个类型后共三类四评")
    ok = t.ok
    ok("INSERT INTO movie_genres VALUES (101,102),(101,103)",2,IMPORT)
    ok("""INSERT INTO reviews(movie_id,origin,user_id,body,published_at,updated_at)
          SELECT 101,'local',101,'样例评'||n,now(),now() FROM generate_series(1,4) n""",4)
    ok("INSERT INTO review_likes SELECT min(review_id),102 FROM reviews WHERE movie_id=101")
    for change,raw,avg,dist in (
        (None,[],None,[0,0,0,0,0]),
        ("INSERT INTO ratings VALUES(101,101,5)",[(101,5)],5,[0,0,0,0,1]),
        ("INSERT INTO ratings VALUES(102,101,3)",[(101,5),(102,3)],4,[0,0,1,0,1]),
        ("UPDATE ratings SET stars=3,updated_at=now() WHERE user_id=101 AND movie_id=101",
         [(101,3),(102,3)],3,[0,0,2,0,0]),
        ("DELETE FROM ratings WHERE user_id=102 AND movie_id=101",[(101,3)],3,[0,0,1,0,0]),
        ("DELETE FROM ratings WHERE user_id=101 AND movie_id=101",[],None,[0,0,0,0,0]),
    ):
        if change:
            ok(change)
        rows = ok("SELECT user_id,stars FROM ratings WHERE movie_id=101 ORDER BY 1",raw)
        s = ok("SELECT * FROM movie_rating_stats WHERE movie_id=101",[(101,avg,len(raw),*dist)])[0]
        require(len(rows) == s[2] == sum(s[3:]),"histogram")
        if len(rows)==2 and avg==3:
            ok("""SELECT count(*),min(s.rating_count),max(s.rating_count),min(s.average_rating),
                         max(l.like_count),count(DISTINCT r.review_id)
                  FROM ratings v JOIN movie_genres g USING(movie_id) JOIN reviews r USING(movie_id)
                  JOIN movie_rating_stats s USING(movie_id) JOIN review_like_stats l USING(review_id)
                  WHERE v.movie_id=101""",[(24,2,2,3,1,4)])
    # 46/13 展示到一位小数也是 3.5，但应领先 16 人均分 3.5 的影片。
    ok("""INSERT INTO ratings(user_id,movie_id,stars)
          SELECT n,104,CASE WHEN n<=107 THEN 4 ELSE 3 END FROM generate_series(101,113) n""",13)
    for mid,n in ((105,16),(106,2),(107,2)):
        ok(f"INSERT INTO ratings(user_id,movie_id,stars) SELECT i,{mid},3+i%2 FROM generate_series(101,{100+n}) i",n)
    rank = (root/"sql/ranking.sql").read_text(encoding="utf8").strip().rstrip(";")
    ok(rank,[(104,Decimal("3.5384615384615385"),13),(105,3.5,16),(106,3.5,2),(107,3.5,2)])
    ok("SELECT count(DISTINCT round(average_rating,1)) FROM ("+rank+") x",[(1,)])


def lists(t):
    t.group("D07","A 的片单和关注为空，102 片存在")
    ok,bad = t.ok,t.bad
    for i in (701,702):
        ok(f"INSERT INTO movie_lists(list_id,owner_id,name) OVERRIDING SYSTEM VALUE VALUES({i},101,'同名单')")
    ok("INSERT INTO movie_list_items VALUES(701,102,'甲'),(702,102,'乙')",2)
    read = "SELECT list_id,movie_id,recommendation FROM movie_list_items ORDER BY 1"
    ok(read,[(701,102,"甲"),(702,102,"乙")])
    bad("INSERT INTO movie_list_items VALUES(701,102,NULL)","23505","movie_list_items_pkey")
    bad("UPDATE movie_list_items SET recommendation=' ' WHERE list_id=701","23514","recommendation_valid")
    ok("DELETE FROM movie_list_items WHERE list_id=701 AND movie_id=102")
    ok(read,[(702,102,"乙")])
    ok("INSERT INTO movie_list_items VALUES (701,102,NULL)")
    ok("DELETE FROM movie_lists WHERE list_id=701")
    ok(read,[(702,102,"乙")])
    ok("SELECT movie_id FROM movies WHERE movie_id=102",[(102,)])
    ok("INSERT INTO follows VALUES(101,102),(102,101)",2)
    bad("INSERT INTO follows VALUES(101,102)","23505","follows_pkey")
    bad("INSERT INTO follows VALUES(101,101)","23514","follows_not_self")
    ok("DELETE FROM follows WHERE follower_id=101 AND followed_id=102")
    ok("SELECT follower_id,followed_id FROM follows",[(102,101)])


def deletion(t):
    t.group("D08","101 片有状态、四评和署名，102 在单中，103 有外评，C=103")
    ok,bad=t.ok,t.bad
    ok("INSERT INTO ratings VALUES(101,101,5)")
    ok("DELETE FROM ratings WHERE user_id=101 AND movie_id=101")
    ok("""SELECT status,count(*) FROM movie_statuses JOIN reviews USING(user_id,movie_id)
          WHERE user_id=101 AND movie_id=101 GROUP BY status""",[("watched",4)])
    for table,col,n,key in (
        ("directors","director_id",101,"movie_directors_director_id_fkey"),
        ("genres","genre_id",101,"movie_genres_genre_id_fkey"),
        ("movies","movie_id",102,"movie_list_items_movie_id_fkey"),
        ("movie_sources","movie_id",103,"reviews_source_movie_id_fkey"),
        ("movies","movie_id",104,"ratings_movie_id_fkey")):
        bad(f"DELETE FROM {table} WHERE {col}={n}","23503",key,OWNER)
    ok("INSERT INTO movie_statuses VALUES(103,108,'want')")
    bad("DELETE FROM movies WHERE movie_id=108","23503","movie_statuses_movie_id_fkey",OWNER)
    ok("""INSERT INTO reviews(movie_id,origin,user_id,body,published_at,updated_at)
          VALUES(108,'local',103,'C',now(),now()),(108,'local',102,'B',now(),now())""",2)
    ok("""INSERT INTO review_likes SELECT review_id,CASE user_id WHEN 103 THEN 102 ELSE 103 END
          FROM reviews WHERE movie_id=108""",2)
    ok("INSERT INTO movie_lists(list_id,owner_id,name) OVERRIDING SYSTEM VALUE VALUES(703,103,'C单')")
    ok("INSERT INTO movie_list_items VALUES(703,108,NULL)")
    ok("INSERT INTO follows VALUES(103,102),(102,103)",2)
    # 第 08 轮收紧后业务角色不能删除用户；删除级联仍由对象所有者测试。
    ok("DELETE FROM users WHERE user_id=103", role=OWNER)
    ok("SELECT user_id,body,like_count FROM reviews JOIN review_like_stats USING(review_id) WHERE movie_id=108",
       [(102,"B",0)])
    ok("SELECT movie_id FROM movies WHERE movie_id=108",[(108,)])
    ok("SELECT user_id FROM ratings WHERE movie_id=104 ORDER BY 1",[(i,) for i in range(101,114) if i!=103])
    ok("SELECT list_id,movie_id FROM movie_list_items",[(702,102)])
    ok("SELECT follower_id,followed_id FROM follows",[(102,101)])
    ok("SELECT count(*) FROM movie_statuses WHERE user_id=103",[(0,)])
    ok("SELECT count(*) FROM review_likes WHERE user_id=103",[(0,)])
    bad("DELETE FROM movies WHERE movie_id=108","23503","reviews_movie_id_fkey",OWNER)
    ok("INSERT INTO movie_directors VALUES(112,101,1)",role=IMPORT)
    ok("INSERT INTO movie_genres VALUES(112,101)",role=IMPORT)
    ok(SOURCE,role=IMPORT,args=(112,"112","112",7,10))
    ok("DELETE FROM movies WHERE movie_id=112",role=OWNER)
    ok("""SELECT (SELECT count(*) FROM movie_genres WHERE movie_id=112),
                 (SELECT count(*) FROM movie_directors WHERE movie_id=112),
                 (SELECT count(*) FROM movie_sources WHERE movie_id=112)""",[(0,0,0)])


def permissions(t, ext):
    t.group("D09", f"103 片含外评 {ext} 和本地评，108 片只剩 B 的本地评")
    ok,bad = t.ok,t.bad
    for role in (OWNER,APP,IMPORT):
        ok("""SELECT session_user,current_user,rolsuper,rolbypassrls,
                     has_schema_privilege(current_user,'public','CREATE'),
                     row_security_active('reviews')
              FROM pg_roles WHERE rolname=current_user""",
           [(role,role,False,False,role==OWNER,role!=OWNER)],role)
    ok("SELECT origin,count(*) FROM reviews WHERE movie_id=103 GROUP BY origin ORDER BY 1",
       [("douban",1),("local",1)])
    ok("""SELECT has_table_privilege('reviews','UPDATE'),
                 has_column_privilege('reviews','body','UPDATE'),
                 has_table_privilege('review_likes','UPDATE'),
                 has_table_privilege('users','SELECT'),
                 has_table_privilege('users','INSERT'),
                 has_table_privilege('users','UPDATE'),
                 has_table_privilege('users','DELETE'),
                 has_column_privilege('users','session_version','UPDATE'),
                 has_column_privilege('users','password_hash','UPDATE')""",
       [(False,True,False,True,True,False,False,True,False)])
    bad(EXTERNAL.replace("8001","9001"),"42501")
    ok(f"UPDATE reviews SET body='篡改' WHERE review_id={ext}",0)
    ok(f"DELETE FROM reviews WHERE review_id={ext}",0)
    ok(f"SELECT body,source_id FROM reviews WHERE review_id={ext}",[("测试外评","8001")],OWNER)
    bad(SOURCE,"42501",args=(109,"109","109",8,10))
    bad("UPDATE movie_sources SET douban_rating=8 WHERE movie_id=101","42501")
    bad("DELETE FROM movie_sources WHERE movie_id=101","42501")
    bad("UPDATE reviews SET user_id=101 WHERE movie_id=108","42501")
    bad(LOCAL,"42501",role=IMPORT)
    bad("UPDATE movie_sources SET douban_rating=8 WHERE movie_id=101","42501",role=IMPORT)
    bad("DELETE FROM users WHERE user_id=101","42501",role=IMPORT)
    ok("SELECT count(*) FROM review_likes JOIN reviews USING(review_id) WHERE movie_id=108",[(0,)])


def race(t, pg, db):
    statement = "INSERT INTO review_likes SELECT review_id,101 FROM reviews WHERE movie_id=108 RETURNING review_id"
    def compete(conn):
        with conn.cursor() as cur:
            try:
                cur.execute(statement)
            except psycopg2.Error as e:
                conn.rollback()
                return (e.pgcode,e.diag.constraint_name)
            conn.commit()
            return ("unexpected success",None)

    with closing(pg.connect(db,APP)) as one, closing(pg.connect(db,APP)) as two, \
         closing(pg.connect(db,OWNER)) as monitor, ThreadPoolExecutor(max_workers=1) as pool:
        monitor.autocommit = True
        first,second = one.get_backend_pid(),two.get_backend_pid()
        require(first != second, "expected distinct backends")
        with one.cursor() as c, monitor.cursor() as obs:
            c.execute(statement)
            ids = c.fetchall()
            require(len(ids)==1,ids)
            future = pool.submit(compete,two)
            deadline = time.monotonic()+7
            try:
                while time.monotonic() < deadline:
                    obs.execute("SELECT pg_blocking_pids(%s)",(second,))
                    blockers = obs.fetchone()[0]
                    if first in blockers:
                        break
                    time.sleep(0.02)
                require(first in blockers, "no observed lock wait")
                one.commit()
            finally:
                one.rollback()
            result = future.result(timeout=16)
            require(one.status == psycopg2.extensions.STATUS_READY and
                    two.status == psycopg2.extensions.STATUS_READY, "open transaction")
            t.record(APP+" × 2", statement, ("COMMIT",True,("23505","review_likes_pkey")),
                     ("COMMIT",first in blockers,result))
            t.records[-1].update(first_pid=first,second_pid=second,pg_blocking_pids=blockers,
                                 review_id=ids[0][0],second_transaction="ROLLBACK")
    t.ok(f"SELECT count(*) FROM review_likes WHERE review_id={ids[0][0]} AND user_id=101",[(1,)])
    t.ok(f"SELECT like_count FROM review_like_stats WHERE review_id={ids[0][0]}",[(1,)])


def run_cases(pg, db, out, root):
    out["fixtures"] = pg.psql(db,"tests/db/fixtures.sql")
    with ExitStack() as stack:
        sessions = {r:stack.enter_context(closing(pg.connect(db,r))) for r in (OWNER,APP,IMPORT)}
        checks = Checks(sessions,out)
        basic(checks, root)
        scores(checks)
        a,b,ext = sources(checks)
        likes(checks,a,b,ext)
        stats(checks,root)
        lists(checks)
        deletion(checks)
        permissions(checks,ext)
        race(checks, pg, db)
