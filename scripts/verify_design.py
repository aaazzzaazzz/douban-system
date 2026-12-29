"""第 06 轮。复用第 05 轮一次性集群，不接受现有数据库地址。"""
import argparse
import json
import platform
import re
import time
from collections import Counter
from contextlib import closing
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from verify_db import ROOT, disposable, execute
from db_cases import require

# 固定对象和测试编号，全部是只读语句。101 的最后一票已撤，103 有外评。
QUERIES = {
    "by_genre": """SELECT m.movie_id, m.title
FROM movie_genres g JOIN movies m USING (movie_id)
WHERE g.genre_id = 101 ORDER BY m.movie_id""",
    "by_movie": """SELECT review_id, published_at
FROM reviews WHERE movie_id = 101
ORDER BY published_at DESC NULLS LAST, review_id DESC""",
    "fans": """SELECT follower_id FROM follows
WHERE followed_id = 101 ORDER BY follower_id""",
    "votes": """SELECT movie_id, average_rating, rating_count,
       star_1, star_2, star_3, star_4, star_5
FROM movie_rating_stats WHERE movie_id = 101""",
    "likes": """SELECT r.review_id, r.origin, s.like_count
FROM reviews r JOIN review_like_stats s USING (review_id)
WHERE r.movie_id = 103 ORDER BY r.review_id""",
    "ranking": (ROOT / "sql/ranking.sql").read_text(encoding="utf8").strip().rstrip(";"),
    "titles": (ROOT / "sql/title_status.sql").read_text(encoding="utf8").strip().rstrip(";"),
}

EXTRA = {
    "schema_access": """SELECT n.nspname, pg_get_userbyid(n.nspowner), r.rolname,
        has_schema_privilege(r.oid,n.oid,'USAGE'),has_schema_privilege(r.oid,n.oid,'CREATE'),
        EXISTS (SELECT 1 FROM aclexplode(n.nspacl) a WHERE a.grantee=0 AND a.privilege_type='USAGE'),
        EXISTS (SELECT 1 FROM aclexplode(n.nspacl) a WHERE a.grantee=r.oid
                AND a.privilege_type='USAGE' AND a.is_grantable)
        FROM pg_namespace n CROSS JOIN pg_roles r WHERE n.nspname='public'
        AND r.rolname IN ('lab_owner','lab_import','lab_app') ORDER BY r.rolname""",
    "view_columns": """SELECT table_name,column_name,data_type FROM information_schema.columns
        WHERE table_schema='public' AND table_name IN ('movie_rating_stats','review_like_stats')
        ORDER BY table_name,ordinal_position""",
    "functions": """SELECT proname,pg_get_functiondef(oid),pg_get_userbyid(proowner),prosecdef
        FROM pg_proc WHERE pronamespace='public'::regnamespace ORDER BY 1""",
    "dependencies": """SELECT DISTINCT a.attname, p.classid::regclass::text, p.deptype
        FROM pg_attrdef d JOIN pg_depend p
        ON (p.classid='pg_attrdef'::regclass AND p.objid=d.oid)
        OR (p.classid='pg_class'::regclass AND p.objid=d.adrelid AND p.objsubid=d.adnum)
        JOIN pg_attribute a ON a.attrelid=p.refobjid AND a.attnum=p.refobjsubid
        WHERE d.adrelid='public.reviews'::regclass AND p.refobjid=d.adrelid
        AND p.refclassid='pg_class'::regclass AND p.refobjsubid <> d.adnum
        AND d.adnum = (SELECT attnum FROM pg_attribute WHERE attrelid=d.adrelid
                      AND attname='source_movie_id') ORDER BY 1""",
    "privileges": """SELECT rolname,relname,ARRAY(
        SELECT priv FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) priv
        WHERE has_table_privilege(r.oid,c.oid,priv)) AS table_rights,
        ARRAY(SELECT attname FROM pg_attribute a WHERE a.attrelid=c.oid AND attnum>0 AND NOT attisdropped
        AND has_column_privilege(r.oid,c.oid,attnum,'UPDATE') ORDER BY attnum) AS update_columns
        FROM pg_roles r CROSS JOIN pg_class c WHERE relnamespace='public'::regnamespace
        AND relkind IN ('r','v') AND rolname IN ('lab_owner','lab_import','lab_app') ORDER BY 1,2""",
    "independent_counts": """WITH t AS (SELECT oid FROM pg_class
        WHERE relnamespace='public'::regnamespace AND relkind='r')
        SELECT 'tables',count(*) FROM t UNION ALL
        SELECT 'columns',count(*) FROM pg_attribute JOIN t ON t.oid=attrelid
        WHERE attnum>0 AND NOT attisdropped UNION ALL
        SELECT 'nullable',count(*) FROM pg_attribute JOIN t ON t.oid=attrelid
        WHERE attnum>0 AND NOT attisdropped AND NOT attnotnull UNION ALL
        SELECT 'constraint_'||contype::text,count(*) FROM pg_constraint JOIN t ON t.oid=conrelid
        GROUP BY contype UNION ALL
        SELECT 'delete_'||confdeltype::text,count(*) FROM pg_constraint JOIN t ON t.oid=conrelid
        WHERE contype='f' GROUP BY confdeltype UNION ALL
        SELECT 'indexes',count(*) FROM pg_index JOIN t ON t.oid=indrelid UNION ALL
        SELECT 'triggers',count(*) FROM pg_trigger JOIN t ON t.oid=tgrelid WHERE NOT tgisinternal UNION ALL
        SELECT 'views',count(*) FROM pg_views WHERE schemaname='public'""",
}


def digest(rel):
    return sha256((ROOT / rel).read_bytes()).hexdigest()


def inspect_live(pg, result):
    db = "xdb_check_a"
    with closing(pg.connect(db,"lab_owner")) as con, con.cursor() as cur:
        for key, query in EXTRA.items():
            cur.execute(query)
            result[key] = cur.fetchall()
        sizes = {}
        for table in result["catalog"]["tables"]:
            # execute() has checked every name against the fixed business table set.
            cur.execute("SELECT count(*) FROM public." + table)
            sizes[table] = cur.fetchone()[0]
            cur.execute("ANALYZE public." + table)
        con.commit()
        result["fixture_rows"] = sizes
    with closing(pg.connect(db,"lab_app")) as con, con.cursor() as cur:
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute("SELECT current_database(),current_user,current_schema(),current_setting('enable_seqscan')")
        result["plan_session"] = cur.fetchone()
        result["queries"] = records = {}
        for key, query in QUERIES.items():
            cur.execute(query)
            records[key] = {"sql": query, "rows": cur.fetchall()}
            if key in ("by_genre","by_movie","fans"):
                cur.execute("EXPLAIN (ANALYZE, BUFFERS) " + query)
                records[key]["plan"] = [r[0] for r in cur.fetchall()]
        require(records["votes"]["rows"] == [(101,None,0,0,0,0,0,0)], "zero votes")
        require([x[1:] for x in records["likes"]["rows"]] == [("local",1),("douban",0)], "likes")
        require(records["fans"]["rows"] == [(102,)], "fan")
        require(len(records["by_movie"]["rows"]) == 4, "reviews")
        require(records["by_genre"]["rows"] == [(101,"同名测试片")], "genre")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--output", type=Path, help="新 JSON 文件，省略则仅打印")
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error("refusing to overwrite existing evidence")
    start = time.perf_counter()
    previous = "docs/第05轮验收.json"
    old = json.loads((ROOT / previous).read_text(encoding="utf8"))
    files = [*old["inputs"], "requirements-db.txt", "docs/第05轮验收.md", previous,
             "docs/需求对照.md", "docs/数据库设计.pdf"]
    for record in ("docs/AI日志.md", "docs/进度.md", "docs/设计决策.md"):
        if (ROOT / record).is_file():
            files.append(record)
    hashes = {f: digest(f) for f in files}
    out = dict(start=datetime.now().astimezone().isoformat(), platform=platform.platform(),
               files05_before=hashes, builds=[], cases=[], inspection_sql=EXTRA,
               runner_sha256=digest("scripts/verify_design.py"))
    out["changed_inputs"] = [f for f,h in old["inputs"].items() if hashes[f]!=h]
    with disposable(args.pg_bin.resolve(), out) as pg:
        execute(pg, out, False)
        inspect_live(pg, out)
    # psql 的诊断前缀可能含机器路径和本地代码页字符，只保留相对文件名、行号与消息。
    for build in out["builds"]:
        for file, record in build["psql"].items():
            record["output"] = re.sub(r"(?m)^psql:.*?:(\d+):",
                                      lambda m: f"psql:{file}:{m[1]}:", record["output"])
    out["catalog_deltas"] = [k for k in old["catalog"].keys() | out["catalog"].keys()
                             if old["catalog"].get(k) != out["catalog"].get(k)]
    out["groups"] = dict(Counter(x["id"][:3] for x in out["cases"]))
    out["rejections"] = sum(isinstance(x["actual"],(tuple,list)) and "14表行不变" in x["actual"]
                            for x in out["cases"])
    out["case_deltas"] = [k for k in {c["id"] for c in old["cases"]+out["cases"]}
                          if [c["actual"] for c in old["cases"] if c["id"]==k] !=
                             [tuple_json(c["actual"]) for c in out["cases"] if c["id"]==k]]
    out["seconds"] = round(time.perf_counter()-start,3)
    require(digest(previous)==hashes[previous], "old evidence changed")
    if args.output:
        with args.output.open("x",encoding="utf8") as f:
            json.dump(out,f,ensure_ascii=False,indent=2,default=str)
            f.write("\n")
    for key in ("platform","independent_counts","schema_access","fixture_rows","dependencies","groups",
                "rejections","changed_inputs","catalog_deltas","case_deltas","seconds",
                "temporary_cluster_removed"):
        print(key, out[key])
    for key, q in out["queries"].items():
        if "plan" in q:
            print(key,*q["plan"],sep="\n")


def tuple_json(value):
    return json.loads(json.dumps(value,default=str))


if __name__ == "__main__":
    main()
