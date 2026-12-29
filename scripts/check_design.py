"""核验发布的设计 PDF 和实测证据。本地有 Markdown 原稿时额外核对逐字段说明。"""
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]

# 发布版不包含 Markdown 原稿。以已核对的文件摘要识别版本，不将其当作 PDF 文本解析。
RELEASE_HASHES = {
    "docs/数据库设计.pdf": "fcd3dd3b52b18b177293620c5308d4098c6b58a41536f56fae800f6b6eb11e6f",
    "docs/ER.mmd": "42a3d6bf929182d3aad91a78c6f00b7b8f0552ca451d9f4ffe1f8cbcfc13530b",
    "docs/第06轮实测.json": "347072f76a6db088bacf6014b2d78a9e05d5eac506d49a8b4f9dc18d74341912",
}

# 第 08 轮经本人明确批准的最小权限变更：
# - sql/roles.sql 收紧 new_douban_app 的 users 表权限；
# - scripts/db_cases.py 同步权限断言，并把删除用户的级联测试改由所有者执行。
# 旧第 05/06 轮 JSON 保留为历史证据，不改写；这里只更新当前授权文件的精确哈希。
# 第 05 轮验收正文只更新了索引说明的链接，仍按完整文件摘要校验。
PUBLISHED_INPUT_HASHES = {
    "docs/第05轮验收.md": "d5b2c3de382d90c2c94b1e992cfc280e98d0386cc7cae6a0f085f2162a968546",
    "sql/roles.sql": "14915c9353b0c3b0b373e343723d010127acdbecfc52a162544fad17c08a958f",
    "scripts/db_cases.py": "c62d2e09d776f1a2291c25f6d571169a16c97acfb5d8efe9ecd8df4bf2ddb7b1",
}


def read(name):
    return (ROOT / name).read_text(encoding="utf8")


def verify(value, subject):
    if not value:
        raise ValueError(subject)


def norm(s):
    return " ".join(s.split())


def rows(text):
    return [line[2:-2].replace(chr(96), "").split(" | ") for line in text.splitlines()
            if line.startswith("| ") and not line.startswith("| ---")]


def inspect_tables(doc, ddl, cat, graph):
    blocks = dict(re.findall(r"CREATE TABLE (\w+) \(\n(.*?)\n\);", ddl, re.S))
    er = dict(re.findall(r"^    (\w+) \{\n(.*?)\n    \}", graph, re.M | re.S))
    dictionary = dict(re.findall(r"^#### (\w+)\n(.*?)(?=^###|\Z)", doc, re.M | re.S))
    verify(sorted(er) == sorted(blocks) == sorted(dictionary) == cat["tables"], "tables")
    relations = []
    foreign = []
    keys = cat["keys"]
    checks = [k for k in keys if k["kind"] == "c"]
    check_rows = [r for r in rows(doc) if re.fullmatch("K[0-9]{2}", r[0])]
    verify(len(check_rows) == len(checks), "number of checks")
    for i,(k,r) in enumerate(zip(checks, check_rows),1):
        verify(r[:3] == [f"K{i:02}",k["tab"],k["key"]], r)
        expr = r[3].replace("&#124;", "|") if k["key"] != "reviews_origin_valid" else re.search(
            r"~~~text\n(.*?)\n~~~", doc.replace(chr(96)*3,"~~~"),re.S).group(1)
        verify("CONSTRAINT "+k["key"]+" CHECK ("+norm(expr)+")" in
               norm(blocks[k["tab"]]).replace("public.",""), k["key"])
    for tab in cat["tables"]:
        columns = [a for a in cat["columns"] if a["tab"]==tab]
        definitions = re.findall(r"^    (\w+) (integer|smallint|numeric|text|timestamptz)\b(.*)$",
                                 blocks[tab],re.M)
        fields = rows(dictionary[tab])[1:]
        verify(len(columns)==len(fields)==len(definitions),tab)
        pk = next(k["definition"] for k in keys if k["tab"]==tab and k["kind"]=="p")
        pks = pk.split("(")[1][:-1].split(", ")
        uq = next((k["definition"] for k in keys if k["tab"]==tab and k["kind"]=="u"),None)
        unique = uq.split("(")[1][:-1].split(", ") if uq else []
        diagram_keys = []
        for a,r,(name,typ,rest) in zip(columns,fields,definitions):
            verify(name==a["col"]==r[0] and typ==r[2]==a["typ"].replace(
                   "timestamp with time zone","timestamptz"), (tab,r))
            verify(a["required"] == (r[3]=="否") == ("NOT NULL" in rest or name in pks),r)
            default = a["expression"] or "无"
            if a["identity_kind"]:
                verify("GENERATED ALWAYS AS IDENTITY" in rest,r)
                default = "IDENTITY"
            elif a["generated"]:
                expr = "GENERATED ALWAYS AS (CASE WHEN origin = 'douban' THEN movie_id ELSE NULL END) STORED"
                verify(expr in doc and expr in norm(blocks[tab]) and a["generated"]=="s"
                       and norm(a["expression"])=="CASE WHEN (origin = 'douban'::text) THEN movie_id ELSE NULL::integer END",r)
                default = "STORED，见下"
            elif a["expression"]:
                default = default.replace("::text","")
                verify("DEFAULT "+default in rest,r)
            else:
                verify("DEFAULT " not in rest,r)
            verify(default==r[4],r)
            cks = [f"K{i:02}" for i,k in enumerate(checks,1) if k["tab"]==tab and
                   re.search(r"\b"+name+r"\b", k["definition"])]
            verify(("、".join(cks) or "—")==r[7],r)
            marks = []
            if name in pks:
                marks.append("PK"+(str(pks.index(name)+1) if len(pks)>1 else ""))
                verify(pk in blocks[tab] or "PRIMARY KEY" in rest,r)
            if name in unique:
                marks.append("U"+(str(unique.index(name)+1) if len(unique)>1 else ""))
                verify(uq in blocks[tab] or "UNIQUE" in rest,r)
            if (tab,name)==("reviews","source_id"):
                marks.append("外评唯一")
            verify(("、".join(marks) or "—")==r[5],r)
            fk = next((k for k in keys if k["tab"]==tab and k["kind"]=="f" and
                       k["definition"].startswith(f"FOREIGN KEY ({name})")), None)
            if fk:
                parent, dest, action = re.search(r"REFERENCES (\w+)\((\w+)\) ON DELETE (\w+)",
                                                  fk["definition"]).groups()
                verify(r[6]==parent+"."+dest and fk["upd"]=="a" and
                       "REFERENCES "+parent+" ON DELETE "+action+" ON UPDATE NO ACTION" in
                       (norm(blocks[tab].split("    "+name+" integer",1)[1].split(",",1)[0])), r)
                foreign.append([tab+"."+name,r[6],"NO ACTION",action])
                card = ("||" if a["required"] else "|o")+("--" if name in pks else "..")
                card += "o|" if pks==[name] else "o{"
                label = {"follower_id":"关注者","followed_id":"被关注者"}.get(name)
                relations.append((parent,card,tab,label))
            else:
                verify(r[6]=="—",r)
            if fk or name in pks:
                diagram_keys.append("int "+name+" "+(", ".join(
                    (["PK"] if name in pks else [])+(["FK"] if fk else []))))
        verify( diagram_keys == [s.strip() for s in er[tab].splitlines()],tab+" ER")
        print(tab,len(columns),"columns",len([f for f in foreign if f[0].startswith(tab+".")]),"FK OK")
    actual = re.findall(r'^    (\w+) (\S+) (\w+) : "([^"]+)"',graph,re.M)
    for a,b,c,d in relations:
        edge = next((x for x in actual if x[:3]==(a,b,c) and (not d or d==x[3])),None)
        verify(edge,(a,b,c,d))
        actual.remove(edge)
    verify(not actual,"extra ER edges")
    verify(sorted(foreign)==sorted(r[:4] for r in rows(doc) if len(r)==5 and r[2]=="NO ACTION"),"FK actions")


def inspect_manuscript(doc, graph, ddl, live):
    cat = live["catalog"]
    verify(graph.strip() in doc,"embedded diagram")
    inspect_tables(doc,ddl,cat,graph)
    lines = rows(doc)
    idx = {r[0]:r for r in lines if r[2] in ("自动 PK","自动 UNIQUE","手工部分唯一","手工查询")}
    verify(len(idx)==len(cat["indexes"]),"indexes")
    for i in cat["indexes"]:
        r = idx[i["name"]]
        verify(r[1]==i["tab"] and r[3]==i["definition"].split(" USING btree ")[1].replace("::text",""),r)
        verify(r[2]==("自动 PK" if i["pk"] else "自动 UNIQUE" if i["uq"] and "WHERE" not in r[3]
                     else "手工部分唯一" if i["uq"] else "手工查询"),r)
    for tr in cat["triggers"]:
        r = next(row for row in lines if row[0]==tr["name"])
        verify(r[1].split("，")[0]==tr["tab"] and r[1].split("，")[1] in tr["definition"]
               and r[2].split()[0] in tr["definition"] and tr["name"] in ddl,tr)
    verify(live["view_columns"]==[r[:3] for r in lines if r[0] in cat["views"]],"views")
    verify(all(p["policyname"] in doc for p in cat["policies"]),"policies")
    queries = live["queries"]
    for key,q in queries.items():
        if key!="titles":
            verify(q["sql"]+";" in doc,key)
        if "plan" in q:
            verify(q["plan"][-1].split(": ")[1] in doc,key)
    mapping = {r[0] for r in rows(doc.split("## 8. ")[1].split("## 9. ")[0])[1:] if len(r)==3}
    return mapping - {"comments[].source_id", "comments[].text"}


def main():
    for name, expected in RELEASE_HASHES.items():
        verify(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == expected,
               f"{name} 与已核对的版本不同，请重新核对设计和验收依据")
    graph, ddl = read("docs/ER.mmd"), read("schema.sql")
    manuscript = "docs/数据库设计.md"
    link_sources = ["README.md"]
    if (ROOT / "docs/第06轮核对.md").is_file():
        link_sources.append("docs/第06轮核对.md")
    old = json.loads(read("docs/第05轮验收.json"))
    live = json.loads(read("docs/第06轮实测.json"))
    cat = live["catalog"]
    verify(old["catalog"]==cat and not live["changed_inputs"] and not live["case_deltas"],"prior run")
    for f,h in live["files05_before"].items():
        # 仅本地过程文档可缺省，仍强制核对正式 PDF、SQL、图表和实测记录。
        if f in {"docs/AI日志.md", "docs/进度.md", "docs/需求对照.md", "docs/设计决策.md",
                 "docs/第05轮验收.md"} and not (ROOT / f).exists():
            continue
        data = (ROOT / f).read_bytes()
        verify(data,f)
        if f not in ("docs/AI日志.md","docs/进度.md","docs/需求对照.md"):
            expected = PUBLISHED_INPUT_HASHES.get(f, h)
            verify(hashlib.sha256(data).hexdigest()==expected,f)
    if (ROOT / manuscript).is_file():
        mapping = inspect_manuscript(read(manuscript), graph, ddl, live)
        link_sources.append(manuscript)
        print("Local Markdown: dictionary, constraints, queries and plans OK")
    else:
        # PDF 第 18 页的输入字段。保留标准库独立运行，不要求安装数据库驱动。
        mapping = {
            "douban_id", "title", "raw_title", "original_title", "title_status",
            "release_year", "directors", "genres", "summary", "douban_rating",
            "rating_scale", "comments", "source_url", "source_mode", "time_basis",
            "sha256", "captured_at",
        }
        print("PDF release: verified file digests; local Markdown checks not run")
    verify([row[2:] for row in live["schema_access"]] == [
        ["lab_app", True, False, True, False],
        ["lab_import", True, False, True, False],
        ["lab_owner", True, True, True, False]], "public schema access")
    verify(len(live["privileges"]) == 48, "role matrix")
    for role,table,rights,updates in live["privileges"]:
        if role=="lab_owner":
            continue
        metadata = {"movies","movie_sources","genres","movie_genres","directors","movie_directors"}
        if role=="lab_import":
            expected = "SI" if table in metadata | {"reviews"} else ""
        elif table in metadata or table in cat["views"]:
            expected = "S"
        elif table in {"reviews","review_likes","follows"}:
            expected = "SID"
        else:
            expected = "SIUD"
        verify("".join(x[0] for x in rights)==expected, (role,table,rights))
        if "U" not in expected:
            verify(updates == (["body","updated_at"] if (role,table)==("lab_app","reviews")
                               else []), (role,table,updates))
    verify({x[0] for x in live["dependencies"]}=={"movie_id","origin"},"generated column")
    verify(len(live["cases"])==len(old["cases"])==217 and live["rejections"]==98,"cases")
    for run in (old,live):
        cases = {x["id"]:x for x in run["cases"]}
        verify(len(cases)==217 and all(x["result"]=="PASS" for x in cases.values()),"cases")
        verify(Counter(x[:3] for x in cases)==old["summary"]["groups"],"groups")
        for i in [5,8,11,14,18,21]:
            result = cases[f"D06-{i:02}"]["actual"][0]
            verify(sum(result[3:])==result[2]==len(cases[f"D06-{i-1:02}"]["actual"]),"distribution")
    data = json.loads(read("data/clean/movies.json"))
    comments = [c for m in data for c in m["comments"]]
    verify(all(set(m)==mapping for m in data),"mapping")
    verify(all(set(c)=={"source_id","text"} for c in comments),"comment keys")
    verify(len({m["douban_id"] for m in data})==len(data)==10 and
           len({c["source_id"] for c in comments})==len(comments)==30,"source IDs")
    verify(all(m["source_mode"]=="offline" and m["time_basis"]=="confirmed_file_mtime" and
               m["title_status"]=="unsplit" and m["original_title"] is None for m in data),"source")
    verify([len(c["text"]) for m in data for c in m["comments"]
            if c["source_id"]=="565268377" and m["douban_id"]=="1292001"]==[348],"sample")
    for field in ("directors","genres"):
        items = [x for m in data for x in m[field]]
        print(field,len(set(items)),len(items))
    for f,nt,ne in [("ER",14,19),("catalog",6,5),("interaction",7,9),("community",5,5)]:
        root = ET.fromstring(read("docs/"+f+".svg"))
        for tag,n in (("node",nt),("relationshipLine",ne)):
            verify(sum(tag in a.get("class","").split() for a in root.iter())==n,(f,tag))
    for f in link_sources:
        s = read(f)
        if f.startswith("docs/"):
            verify(not re.search(r"[A-Za-z]:[\\/](?!/)|postgres(?:ql)?://|PGPASSWORD",s),f)
        for link in re.findall(r"\]\(([^)]+)\)",s):
            if f == "README.md" and link.startswith(("https://", "http://", "#")):
                continue
            p = ((ROOT / f).parent / link.split("#", 1)[0]).resolve()
            verify(p.is_relative_to(ROOT) and (p.is_dir() if link.endswith("/") else p.is_file()),link)
    print("PDF, DDL and ER digests, permissions, recorded cases, sources, links OK")


if __name__ == "__main__":
    main()
