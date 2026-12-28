"""第 02.1 轮。仅临时目录、模拟网络和结构测试标记，绝不写入实采目录。"""
import json
import os
from types import SimpleNamespace

import pytest

from scripts import douban_source as ds, offline
from scripts.collect import run

ID = "900000001"
URL = f"{ds.BASE}/subject/{ID}/"
STAMP = "2025-01-01T12:30:00+08:00"


def write_snapshot(path, markup):
    """仅给 tmp_path 下合成页设置确定的历史时间，避免 Windows 时钟精度差。"""
    path.write_text(markup, encoding="utf-8")
    stamp = offline.datetime.fromisoformat(STAMP).timestamp()
    os.utime(path, (stamp, stamp))


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("离线测试不得访问网络")
    monkeypatch.setattr(ds.requests.sessions.Session, "request", forbidden)
    monkeypatch.setattr(ds.time, "sleep", lambda _: None)


def html(url=URL, comment=True):
    ld = {"@type": "Movie", "name": "合成结构测试", "datePublished": "2000-01-01",
          "director": [{"name": "占位甲"}, {"name": "占位乙"}], "genre": ["甲", "乙"],
          "description": "测试标记", "aggregateRating": {"ratingValue": 6, "bestRating": 10}}
    return (f'<link rel="canonical" href="{url}"><meta property="og:title" content="测试标记">'
            f'<script type="application/ld+json">{json.dumps(ld)}</script>'
            + (comment_html() if comment else ""))


def comment_html():
    return '<div class="comment-item" data-cid="12"><span class="short">仅供测试</span></div>'


def simulate(monkeypatch, replies):
    stream = iter([(200, "", b"User-agent: *\nDisallow: /search\n"), *replies])
    calls = []

    def get(url, **kw):
        assert not kw["allow_redirects"]
        calls.append(url)
        status, location, body = next(stream)
        return SimpleNamespace(status_code=status, content=body, headers={
            "Location": location, "Set-Cookie": "DO_NOT_RECORD"})
    monkeypatch.setattr(ds.requests, "get", get)
    return calls


@pytest.mark.parametrize("location,kind", [
    ("https://sec.douban.com/c?token=DO_NOT_RECORD", "安全验证入口"),
    ("https://accounts.douban.com/passport/login?next=DO_NOT_RECORD", "登录或账号入口"),
    ("/captcha?token=DO_NOT_RECORD", "安全验证入口"),
    ("/misc/sorry", "访问限制"),
    ("/subject/900000002/", "其他或不符合详情地址规则"),
    ("https://movie.douban.com.example.org/subject/900000001/", "其他或不符合详情地址规则"),
    (URL + "?session=DO_NOT_RECORD", "其他或不符合详情地址规则"),
    (URL.replace("https", "http"), "其他或不符合详情地址规则"),
    ("https://DO_NOT_RECORD@movie.douban.com/subject/900000001", "其他或不符合详情地址规则"),
    ("", "缺少 Location"),
    ("https://[", "无效地址"),
])
def test_forbidden_redirect(tmp_path, monkeypatch, location, kind):
    calls = simulate(monkeypatch, [(302, location, b"")])
    report = run([ID, "900000002"], ds.Source(tmp_path, "online"), tmp_path)
    assert calls == [ds.ROBOTS, URL]
    event = report["requests"][-1]
    assert event["location"]["kind"] == kind and not event["followed"]
    assert report["complete"] == 0 and report["remaining"] == ["900000002"]
    for file in tmp_path.rglob("*.json"):
        assert "DO_NOT_RECORD" not in file.read_text(encoding="utf-8")


def test_safe_relative_redirect(tmp_path, monkeypatch):
    calls = simulate(monkeypatch, [(302, f"/subject/{ID}", b""), (200, "", html().encode())])
    src = ds.Source(tmp_path, "online")
    seen = []
    rules = src.check_rules

    def track(url):
        seen.append(url)
        return rules(url)
    monkeypatch.setattr(src, "check_rules", track)
    report = run([ID], src, tmp_path)
    assert report["complete"] == 1 and report["requests"][1]["followed"]
    assert calls == [ds.ROBOTS, URL, URL[:-1]] and seen == calls[1:]


def test_loop(tmp_path, monkeypatch):
    calls = simulate(monkeypatch, [(301, URL[:-1], b""), (302, URL, b"")])
    report = run([ID], ds.Source(tmp_path, "online"), tmp_path)
    assert len(calls) == 3 and not report["requests"][-1]["followed"]
    assert report["failures"]


def test_directory_empty(tmp_path):
    folder = tmp_path / "offline"
    source, errors = offline.scan(folder)
    assert folder.is_dir() and errors and source.requests == []


def test_inferred_file_and_time(tmp_path):
    path = tmp_path / "网页另存名称.htm"
    write_snapshot(path, html())
    with pytest.raises(ds.StopCollection, match="时间"):
        offline.prepare(path)
    assert not path.with_suffix(".json").exists()
    mid, comments, soup, meta, title = offline.prepare(path, confirm_mtime=True)
    assert mid == ID and not comments and title == "合成结构测试"
    assert meta["time_basis"] == "confirmed_file_mtime"
    assert abs(offline.datetime.fromisoformat(meta["captured_at"]).timestamp() - path.stat().st_mtime) < 0.001
    assert offline.prepare(path)[3] == meta
    path.write_text(html() + " ", encoding="utf-8")
    with pytest.raises(ds.StopCollection, match="摘要"):
        offline.prepare(path, confirm_mtime=True)


@pytest.mark.parametrize("stamp", ["2025-01-01", "2039-01-01T00:00:00Z", "unknown"])
def test_bad_timestamp(tmp_path, stamp):
    path = tmp_path / "xxx.html"
    path.write_text(html(), encoding="utf-8")
    with pytest.raises(ds.StopCollection):
        offline.prepare(path, saved_at=stamp)
    assert not path.with_suffix(".json").exists()


def test_source_cannot_be_guessed_or_overridden(tmp_path):
    path = tmp_path / f"{ID}.html"
    path.write_text(html().split(">", 1)[1], encoding="utf-8")
    with pytest.raises(ds.StopCollection, match="来源"):
        offline.prepare(path, saved_at=STAMP)
    path.write_text(html(), encoding="utf-8")
    with pytest.raises(ds.StopCollection, match="冲突"):
        offline.prepare(path, saved_at=STAMP, url=URL.replace(ID, "900000002"))
    with pytest.raises(ds.StopCollection):
        offline.prepare(path, saved_at=STAMP, url=URL + "?query=x")


def test_separate_comments_and_batch(tmp_path):
    folder = tmp_path / "offline"
    folder.mkdir()
    second = URL.replace(ID, "900000002")
    write_snapshot(folder / "a.html", html(second, False))
    write_snapshot(folder / "b.html", html(URL, False))
    write_snapshot(folder / "c.html", f'<!-- saved from url=(0050){URL}comments/ -->' + comment_html())
    src, errors = offline.scan(folder, confirm_mtime=True)
    assert errors == []
    report = run(["900000002", ID], src, tmp_path / "out", batch=True)
    assert report["missing"]["comments"] == 1 and report["complete"] == 1
    assert report["comments"] == 1 and report["parsed"] == 2
    record = json.loads(next((tmp_path / "out").rglob("movies.json")).read_text(encoding="utf-8"))[0]
    assert record["douban_id"] == ID and record["directors"] == ["占位甲", "占位乙"]
    assert record["source_mode"] == "offline" and record["comment_source"]["url"] == URL + "comments/"
    assert record["douban_rating"] == 6 and record["genres"] == ["甲", "乙"]
    assert record["year_or_date"] == "2000-01-01" and record["summary"] == "测试标记"
    assert report["requests"] == []


def test_command_and_source_without_embedded_url(tmp_path, monkeypatch):
    monkeypatch.setattr(offline, "ROOT", tmp_path)
    folder = tmp_path / "data/raw/offline"
    folder.mkdir(parents=True)
    path = folder / "a.html"
    path.write_text(html().split(">", 1)[1], encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["offline", "--file", path.name, "--url", URL,
                                     "--saved-at", STAMP, "--metadata-only"])
    assert offline.main() == 0
    assert json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))["captured_at"] == STAMP
    assert not (tmp_path / "data/interim").exists()
    monkeypatch.setattr("sys.argv", ["offline"])
    assert offline.main() == 0
    assert len(list(tmp_path.rglob("movies.json"))) == 1


def test_duplicate_and_orphan(tmp_path):
    for name in ("a.html", "b.html"):
        write_snapshot(tmp_path / name, html())
    write_snapshot(tmp_path / "c.html", f'<meta property="og:url" content="{URL}comments/">' + comment_html())
    src, errors = offline.scan(tmp_path, confirm_mtime=True)
    assert (ID, False) not in src.pages and len(errors) == 2


def test_preview_no_full_review(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(offline, "ROOT", tmp_path)
    folder = tmp_path / "data/raw/offline"
    folder.mkdir(parents=True)
    write_snapshot(folder / "a.html", html().replace("仅供测试", "测" * 60))
    monkeypatch.setattr("sys.argv", ["offline", "--confirm-mtime", "--preview"])
    assert offline.main() == 0
    stdout = capsys.readouterr().out
    assert "测" * 40 + "…" in stdout and "测" * 41 not in stdout
    report = json.loads(next(tmp_path.rglob("report.json")).read_text(encoding="utf-8"))
    row = report["coverage"][0]
    assert all(row["provenance"].values()) and row["layout"]["movie_json_ld"]
    assert row["layout"]["comment_items"] == 1


def test_no_preview_when_missing_fields(tmp_path, capsys):
    write_snapshot(tmp_path / "a.html", html(comment=False))
    src, errors = offline.scan(tmp_path, confirm_mtime=True)
    assert not errors
    run([ID], src, tmp_path / "out", preview=True, batch=True)
    assert "第一条完整记录" not in capsys.readouterr().out
    assert not list(tmp_path.rglob("movies.json"))
