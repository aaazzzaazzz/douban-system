"""纯合成 HTML 与模拟 HTTP。所有产物只写 pytest 临时目录。"""
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from scripts import douban_source as ds
from scripts.collect import FIELDS, parse, run

IDS = ["900000001", "900000002"]
STAMP = "2026-01-01T10:00:00+08:00"
RULES = b"User-agent: *\nDisallow: /search\n"
HTML = """<html><head><title>合成测试页</title></head>
<body><div id="content"><h1><span property="v:itemreviewed">测试片</span>
<span class="year">(2000)</span></h1>
<div id="info"><a rel="v:directedBy">测试导演甲</a><a rel="v:directedBy">测试导演乙</a>
<span property="v:genre">分类甲</span><span property="v:genre">分类乙</span></div>
<span property="v:summary">测试简介</span><strong property="v:average">7.5</strong>
<div class="comment-item" data-cid="20"><a href="/people/test/">无关个人信息</a>
<span class="short">测试文本</span></div></div></body></html>"""


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args, **kw):
        pytest.fail("测试禁止真实网络")
    monkeypatch.setattr(requests.sessions.Session, "request", forbidden)
    monkeypatch.setattr(ds.time, "sleep", lambda seconds: None)


def simulate(monkeypatch, *replies):
    pending = iter(replies)
    calls = []

    def get(url, **kwargs):
        assert kwargs["allow_redirects"] is False
        assert kwargs["timeout"] == 15
        calls.append(url)
        reply = next(pending)
        if isinstance(reply, Exception):
            raise reply
        status, content = reply
        return SimpleNamespace(status_code=status, content=content)

    monkeypatch.setattr(ds.requests, "get", get)
    return calls


def make_offline(tmp_path, html=HTML, stamp=STAMP):
    meta = {"url": f"{ds.BASE}/subject/{IDS[0]}/", "captured_at": stamp}
    ds.save(tmp_path / "offline" / f"{IDS[0]}.json", meta)
    ds.save(tmp_path / "offline" / f"{IDS[0]}.html", html.encode())
    return ds.Source(tmp_path, "offline")


def test_offline_fields_privacy_and_coverage(tmp_path, capsys):
    src = make_offline(tmp_path)
    report = run(IDS[:1], src, tmp_path / "out")
    assert report["requests"] == [] and report["complete"] == 1
    assert report["missing"] == dict.fromkeys(FIELDS, 0)
    output = next((tmp_path / "out").rglob("movies.json")).read_text(encoding="utf-8")
    row = json.loads(output)[0]
    assert row["source_mode"] == "offline" and row["captured_at"] == STAMP
    assert row["douban_id"] == IDS[0] and row["source_url"].endswith(IDS[0] + "/")
    assert row["directors"] == ["测试导演甲", "测试导演乙"]
    assert row["genres"] == ["分类甲", "分类乙"]
    assert (row["title"], row["summary"], row["year_or_date"]) == ("测试片", "测试简介", "(2000)")
    assert (row["douban_rating"], row["rating_scale"]) == (7.5, 10)
    assert row["comments"] == [{"source_id": "20", "text": "测试文本"}]
    assert "无关个人信息" not in output and "/people/" not in output
    assert "测试文本" not in capsys.readouterr().out


def test_variations_and_limit():
    extra = "".join(f'<div id="comment-{i}" class="comment-item"><span class="short">测试</span></div>'
                    for i in range(4))
    html = HTML.replace('class="year"', 'property="v:initialReleaseDate"') + extra
    row = parse(ds.check_page(html, IDS[0]), IDS[0],
                {"url": "test", "sha256": "test", "captured_at": STAMP}, "offline")
    assert row["year_or_date"] == "(2000)"
    assert [c["source_id"] for c in row["comments"]] == ["20", "0", "1"]


@pytest.mark.parametrize("needle,field", [
    ("v:itemreviewed", "title"), ("year", "year_or_date"), ("v:directedBy", "directors"),
    ("v:genre", "genres"), ("v:summary", "summary"), ("7.5", "douban_rating"),
    ("data-cid", "comments"), ("测试文本", "comments")])
def test_incomplete_trial_stops_batch(tmp_path, monkeypatch, needle, field):
    page = HTML.replace(needle, "").encode()
    calls = simulate(monkeypatch, (200, RULES), (200, page))
    report = run(IDS, ds.Source(tmp_path, "online"), tmp_path / "out")
    assert len(calls) == 2 and report["remaining"] == IDS[1:]
    assert report["missing"][field] == 1 and report["complete"] == 0
    assert not list(tmp_path.rglob("movies.json"))
    assert list(tmp_path.rglob("partial.json"))


@pytest.mark.parametrize("status,body", [
    (302, b""), (401, b""), (403, b""), (429, b""), (503, b""),
    (200, "<title>安全验证</title>".encode()), (200, b'<form action="/captcha"></form>')])
def test_block_stops_without_retry_or_cache(tmp_path, monkeypatch, status, body):
    calls = simulate(monkeypatch, (200, RULES), (status, body))
    report = run(IDS, ds.Source(tmp_path, "online"), tmp_path / "out")
    assert len(calls) == 2 and report["remaining"] == IDS[1:]
    assert report["failures"] and report["parsed"] == 0
    assert all(value is None for value in report["missing"].values())
    assert not list(tmp_path.rglob("*.html"))


@pytest.mark.parametrize("rules", [b"User-agent: *\nDisallow: /subject/",
                                   b"User-agent: *\nDisallow: /subject/*", b"<html>"])
def test_robots_denial(tmp_path, monkeypatch, rules):
    calls = simulate(monkeypatch, (200, rules))
    report = run(IDS, ds.Source(tmp_path, "online"), tmp_path / "out")
    assert calls == [ds.ROBOTS] and report["failures"]


def test_retry_budget(tmp_path, monkeypatch):
    calls = simulate(monkeypatch, (200, RULES), requests.Timeout(), requests.Timeout())
    report = run(IDS, ds.Source(tmp_path, "online", retries=1), tmp_path / "out")
    assert len(calls) == 3 and calls[1] == calls[2]
    assert report["failures"][0]["reason"] == "Timeout"


def test_resume_and_delay(tmp_path, monkeypatch):
    sleeps = []
    monkeypatch.setattr(ds.time, "sleep", sleeps.append)
    calls = simulate(monkeypatch, (200, RULES), (200, HTML.encode()),
                     (200, RULES), (200, HTML.encode()))
    run(IDS[:1], ds.Source(tmp_path, "online"), tmp_path / "out")
    later = run(IDS, ds.Source(tmp_path, "online"), tmp_path / "out")
    assert [x["origin"] for x in later["coverage"]] == ["cache", "online"]
    assert later["complete"] == 2 and len(calls) == 4
    assert calls[1] != calls[3] and sleeps[1] > 7 and sleeps[3] > 7
    (tmp_path / "online" / (IDS[0] + ".html")).write_bytes(b"broken")
    with pytest.raises(ds.StopCollection, match="校验"):
        ds.Source(tmp_path, "online").load(IDS[0])


def test_offline_requires_provenance(tmp_path):
    src = make_offline(tmp_path, stamp="2026-01-01")
    with pytest.raises(ds.StopCollection, match="时区"):
        src.load(IDS[0])
    with pytest.raises(ds.StopCollection, match="缺少"):
        src.load(IDS[1])


def test_url_allowlist(tmp_path):
    urls = tmp_path / "urls.txt"
    url = ds.BASE + "/subject/" + IDS[0]
    urls.write_text(f"# test\n{url}/\n{url}\n", encoding="utf-8-sig")
    assert ds.read_ids(urls) == IDS[:1]
    for bad in ["http://localhost/", url + "?token=test", url + "/comments/"]:
        urls.write_text(bad)
        with pytest.raises(ValueError):
            ds.read_ids(urls)


@pytest.mark.parametrize("html", [
    '<div id="content"><h1>访问验证</h1><p>请输入验证码</p></div>',
    '<meta property="og:url" content="https://movie.douban.com/subject/888/">' + HTML,
])
def test_disguised_challenge_or_wrong_movie(html):
    with pytest.raises(ds.StopCollection):
        ds.check_page(html, IDS[0])


def test_blank_year_and_duplicate_comment(tmp_path):
    html = HTML.replace("(2000)", "待定").replace(
        "</body>", '<div class="comment-item" data-cid="20"><span class="short">测试文本</span></div></body>')
    report = run(IDS[:1], make_offline(tmp_path, html), tmp_path / "out")
    assert report["coverage"][0]["comment_count"] == 1
    assert report["missing"]["year_or_date"] == 1


def test_offline_command_in_isolated_project(tmp_path):
    # 以独立进程验证参数、来源记录和文件路径，不向真实项目写入合成数据。
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("collect.py", "douban_source.py"):
        shutil.copy(Path(__file__).parents[1] / "scripts" / name, scripts)
    (scripts / "urls.txt").write_text(f"{ds.BASE}/subject/{IDS[0]}/\n", encoding="utf-8")
    make_offline(tmp_path / "data/raw")
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "scripts.collect",
                             "--mode", "offline", "--limit", "1"],
                            cwd=tmp_path, capture_output=True, encoding="utf-8", timeout=15)
    assert result.returncode == 0, result.stderr
    assert "本次请求 0，解析 1，完整 1" in result.stdout and "测试文本" not in result.stdout
    out = next((tmp_path / "data/interim/offline").iterdir())
    assert json.loads((out / "failures.json").read_text(encoding="utf-8")) == []
    assert json.loads((out / "report.json").read_text(encoding="utf-8"))["requests"] == []
    assert json.loads((out / "movies.json").read_text(encoding="utf-8"))[0]["source_mode"] == "offline"
