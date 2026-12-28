"""合成样例只用于内存和 tmp_path。实采对照测试仅从指定批次读取。"""
import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest

from scripts.clean import clean, run, year_of


def fixture(mid="900000001", cid="800000001", **changes):
    row = dict(douban_id=mid, title="结构测试", year_or_date="(2001)", directors=["甲"],
               genres=["测试类"], summary="测试段落。", douban_rating=8.1, rating_scale=10,
               comments=[{"source_id": cid, "text": "测试用正文。"}],
               source_url=f"https://movie.douban.com/subject/{mid}/", source_mode="offline",
               sha256="1" * 64, captured_at="2025-06-10T11:12:13+08:00",
               time_basis="confirmed_file_mtime")
    return {**row, **changes}


def one(**changes):
    movies, report, rejected = clean([fixture(**changes)])
    assert not rejected
    assert report["per_movie"][0]["complete"]
    return movies[0]


def test_normal():
    m = one(mid=123, cid=456, title=" 结构  \n  测试 ", douban_rating="8.1", rating_scale="10")
    assert m["douban_id"] == "123" and m["comments"][0]["source_id"] == "456"
    assert m["title"] == "结构 测试" and m["raw_title"] == " 结构  \n  测试 "
    assert m["douban_rating"] == 8.1 and m["rating_scale"] == 10


def test_duplicate():
    m = fixture()
    movies, q, rejected = clean([m, deepcopy(m)])
    assert not rejected and len(movies) == len(q["duplicates_removed"]) == 1
    assert q["before"]["duplicate_movies"] == 1 and q["after"]["duplicate_movies"] == 0


def test_movie_conflict():
    movies, _, errors = clean([fixture(), fixture(title="不同标题")])
    assert len(movies) == 1 and "title" in errors[0]["conflicting_fields"]


def test_same_name_different_ids_and_person_names():
    rows = [fixture(), fixture("900000002", "800000002")]
    movies, q, errors = clean(rows)
    assert not errors and len(movies) == 2
    assert q["after"]["director_links"] == 2 and q["after"]["unique_director_names"] == 1


def test_director_order():
    assert one(directors=[" 甲", "乙\u200b", "甲", " Anne  B "])["directors"] == ["甲", "乙", "Anne B"]


def test_genres_and_counts():
    movies, q, errors = clean([fixture(genres=[" 剧情 ", "动画", "", "剧情", None])])
    assert not errors and movies[0]["genres"] == ["剧情", "动画"]
    assert q["before"]["empty_genres"] == 2
    assert q["after"]["genre_counts"] == {"剧情": 1, "动画": 1}


@pytest.mark.parametrize("v,expected", [("(1994)", 1994), (1995, 1995), ("2000-02-29", 2000),
                                        (["2018-01-01(重映)", "1997-10-20"], 1997)])
def test_year(v, expected):
    assert one(year_or_date=v)["release_year"] == expected


@pytest.mark.parametrize("v", ["1999-02-29", "0000", 9999, True, "未知", "1994/95", []])
def test_year_invalid(v):
    with pytest.raises(ValueError):
        year_of(v)
    movies, q, errors = clean([fixture(year_or_date=v)])
    assert not movies and q["before"]["invalid_years"] == 1 and "year_or_date" in errors[0]["reason"]


@pytest.mark.parametrize("v", [-1, 0, 10.01, True, "NaN", float("inf"), None])
def test_rating_invalid(v):
    movies, q, errors = clean([fixture(douban_rating=v)])
    assert not movies and errors and q["before"]["invalid_ratings"] == 1


def test_rating_scale():
    assert one(douban_rating=10)["douban_rating"] == 10
    assert clean([fixture(rating_scale=5)])[2]


@pytest.mark.parametrize("field", ["title", "genres", "directors", "comments", "summary",
                                   "time_basis", "captured_at", "source_mode", "source_url", "sha256"])
def test_missing(field):
    row = fixture()
    del row[field]
    movies, q, errors = clean([row])
    assert not movies and errors and q["before"]["missing_by_field"][field] == 1


@pytest.mark.parametrize("mid", [0, "012", "-1", 1.1, False, "１２３"])
def test_invalid_id(mid):
    assert clean([fixture(mid=mid)])[2]


def test_comments_distinct_sources():
    c = fixture()["comments"][0]
    movies, q, errors = clean([fixture(comments=[c, c, dict(c, source_id="2")])])
    assert not errors and len(movies[0]["comments"]) == 2
    assert q["before"]["duplicate_comments"] == 1 and q["after"]["duplicate_comments"] == 0


def test_comment_has_different_owner_or_text():
    c = fixture()["comments"][0]
    rows = [fixture(comments=[c, dict(c, text="冲突")]),
            fixture("900000002", comments=[c, dict(c, source_id="2"), dict(c, movie_id="3")])]
    movies, q, errors = clean(rows)
    assert q["rejected_comments"] == len(errors) == 3
    assert [m["comments"][0]["source_id"] for m in movies] == [c["source_id"], "2"]


def test_unusable_comment_and_privacy():
    c = fixture()["comments"][0]
    good = dict(c, author="作者", avatar="头像", user_id=9, text="<p>甲</p><p>乙</p>")
    movies, _, errors = clean([fixture(comments=[{}, dict(c, text="a@example.org"), good])])
    assert movies[0]["comments"] == [{"source_id": c["source_id"], "text": "甲\n\n乙"}]
    assert len(errors) == 2 and "example" not in str(errors)


@pytest.mark.parametrize("title", ["测试 A Title With Spaces", "A Title With Spaces", "甲 乙", "片名 日本語"])
def test_no_guessing(title):
    m = one(title=title)
    assert m["title"] == title and m["original_title"] is None and m["title_status"] == "unsplit"


def test_explicit_title():
    m = one(title="甲 乙 A B", original_title="A B")
    assert m["title"] == "甲 乙" and m["original_title"] == "A B"


def test_full_paragraphs_and_long_comment():
    body = "长文本。" * 200 + "\n末段……"
    c = fixture()["comments"][0]
    m = one(summary="<p> 开头&nbsp; <b>强调</b>。</p><p>结尾……</p><script>bad()</script>",
            comments=[dict(c, text=body)])
    assert m["summary"] == "开头 强调。\n\n结尾……"
    assert m["comments"][0]["text"] == body


def test_time_and_source():
    m = one()
    assert m["captured_at"] == "2025-06-10T03:12:13+00:00"
    for key in ("source_mode", "source_url", "time_basis", "sha256"):
        assert m[key] == fixture()[key]
    assert clean([fixture(captured_at="2025-01-01T12:00:00")])[2]
    assert clean([fixture(source_url="https://movie.douban.com/subject/2/")])[2]


def test_escaped_break_and_empty_genre():
    m = one(summary="开头&lt;br&gt;结尾……", genres=["\u200b", "剧情"])
    assert m["summary"] == "开头\n结尾……" and m["genres"] == ["剧情"]


def test_bad_row_does_not_claim_comment_id():
    movies, q, errors = clean([None, fixture(genres=[]), fixture()])
    assert len(movies) == 1 and q["rejected_movies"] == 2
    assert [e["row"] for e in errors] == [1, 2]


def test_rejected_file_is_actionable(tmp_path):
    p = tmp_path / "raw.json"
    p.write_text(json.dumps([fixture(title=None), fixture(douban_rating=12)]), encoding="utf-8")
    q = run(p, tmp_path)
    rows = json.loads((tmp_path / "rejected_records.json").read_bytes())
    assert q["rejected_records"] == len(rows) == 2
    assert "title" in rows[0]["reason"] and "评分" in rows[1]["reason"]
    assert json.loads((tmp_path / "movies.json").read_bytes()) == []


def test_invalid_document_does_not_replace_outputs(tmp_path):
    p = tmp_path / "raw.json"
    dst = tmp_path / "movies.json"
    dst.write_bytes(b"[]")
    for raw in (b"bad", b"{}", b"[]"):
        p.write_bytes(raw)
        with pytest.raises(ValueError):
            run(p, tmp_path)
        assert p.read_bytes() == raw and dst.read_bytes() == b"[]"


def test_output_and_safety(tmp_path):
    p = tmp_path / "movies.json"
    p.write_text(json.dumps([fixture()]), encoding="utf-8")
    original = p.read_bytes()
    with pytest.raises(ValueError, match="覆盖"):
        run(p, tmp_path)
    with pytest.raises(ValueError, match="SHA-256"):
        run(p, tmp_path / "wrong", "0" * 64)
    assert not (tmp_path / "wrong").exists()
    a, b = tmp_path / "a", tmp_path / "b"
    run(p, a)
    run(p, b)
    assert p.read_bytes() == original
    for name in ("movies.json", "quality_report.json", "rejected_records.json"):
        assert (a / name).read_bytes() == (b / name).read_bytes()


def test_real_relationships_and_text(tmp_path):
    p = Path(__file__).resolve().parents[1] / "data/interim/offline/20261223T064131675797Z/movies.json"
    if not p.is_file():
        pytest.skip("本机无指定原批次")
    raw = p.read_bytes()
    report = run(p, tmp_path, "6fcd5c7c3cc78b6edff8694b40ab3bb9f791f97927117e96b446da567ee9e8ad")
    assert not report["rejected_records"] and p.read_bytes() == raw
    data = (tmp_path / "movies.json").read_bytes()
    assert hashlib.sha256(data).hexdigest() == report["movies_sha256"]
    old = json.loads(raw)
    new = json.loads(data)
    for a, b in zip(old, new, strict=True):
        for key in ("douban_id", "directors", "genres", "summary", "comments", "source_url",
                    "captured_at", "source_mode", "time_basis", "sha256", "douban_rating", "rating_scale"):
            assert a[key] == b[key]
        assert a["title"] == b["raw_title"] and int(a["year_or_date"].strip("()")) == b["release_year"]
    assert [(m["douban_id"], len(c["text"])) for m in new for c in m["comments"]
            if c["source_id"] == "565268377"] == [("1292001", 348)]
