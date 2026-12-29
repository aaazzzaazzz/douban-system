import json
import shutil

import pytest
import requests

from scripts import clean, douban_source, replay_sample
from scripts.collect import ROOT


def test_replay_without_network(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("离线复验不应发出请求")

    monkeypatch.setattr(requests.sessions.Session, "request", forbidden)
    result = replay_sample.replay(output=tmp_path)
    for name in clean.OUTPUTS:
        assert (result / name).read_bytes() == (ROOT / "data/clean" / name).read_bytes()
    movies = json.loads((result / "movies.json").read_text(encoding="utf-8"))
    assert len(movies) == 10 and sum(len(m["comments"]) for m in movies) == 30
    assert all(m["source_mode"] == "offline" for m in movies)


def test_changed_excerpt_stops_before_cleaning(tmp_path):
    sample = shutil.copytree(ROOT / "data/sample", tmp_path / "sample")
    next(sample.glob("*.html")).write_bytes(b"changed")
    with pytest.raises(ValueError, match="片段摘要不匹配"):
        replay_sample.replay(sample, tmp_path / "output")
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize("mode", ["offline", "online"])
def test_source_keeps_time_basis_for_cleaning(tmp_path, monkeypatch, mode):
    from scripts.collect import parse

    mid = "1292052"
    source = douban_source.Source(tmp_path, mode)
    raw = (ROOT / "data/sample" / f"{mid}.html").read_bytes()
    if mode == "offline":
        douban_source.save(source.raw / f"{mid}.html", raw)
        douban_source.save(source.raw / f"{mid}.json", {
            "url": f"{douban_source.BASE}/subject/{mid}/",
            "captured_at": "2026-01-01T00:00:00+00:00", "time_basis": "user_provided",
        })
    else:
        def fake_get(url):
            source.requests.append({"url": url})
            return raw

        monkeypatch.setattr(source, "check_rules", lambda url: None)
        monkeypatch.setattr(source, "get", fake_get)
    for _ in range(2):
        soup, meta, origin = source.load(mid)
        movies, _, rejected = clean.clean([parse(soup, mid, meta, origin)])
        assert not rejected
        assert movies[0]["source_mode"] == mode
        assert movies[0]["time_basis"] == ("response_time" if mode == "online" else "user_provided")
