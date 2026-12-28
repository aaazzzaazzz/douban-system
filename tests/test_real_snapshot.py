"""对有来源记录的本地实页做只读回归。仓库未附原始 HTML 时显示跳过。"""
import hashlib
import json
import re

import pytest
from bs4 import BeautifulSoup

from scripts.collect import ROOT, parse
from scripts.douban_source import check_page


def local_pages():
    for page in sorted((ROOT / "data/raw/offline").glob("*")):
        if page.suffix.lower() not in (".html", ".htm") or not page.is_file():
            continue
        sidecar = page.with_suffix(".json")
        if not sidecar.is_file():
            continue
        meta = json.loads(sidecar.read_text(encoding="utf-8-sig"))
        if meta.get("kind") == "detail" and meta.get("sha256"):
            yield pytest.param((page, meta), id=meta["douban_id"])


@pytest.fixture(params=list(local_pages()))
def snapshot(request):
    page, meta = request.param
    raw = page.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == meta["sha256"]
    html = raw.decode("utf-8-sig")
    mid = meta["douban_id"]
    original = BeautifulSoup(html, "html.parser")
    record = parse(check_page(html, mid), mid, meta, "offline")
    return original, record


def test_real_title_year_and_source(snapshot):
    soup, record = snapshot
    assert record["source_url"].rstrip("/").endswith("/subject/" + record["douban_id"])
    og = soup.find("meta", property="og:url")
    if og:
        assert og["content"].split("?")[0].rstrip("/") == record["source_url"].rstrip("/")
    heading = soup.find("h1")
    if heading and heading.find(class_="year"):
        assert record["year_or_date"] == heading.find(class_="year").get_text(strip=True)
    if heading and heading.find(property="v:itemreviewed"):
        assert record["title"] == heading.find(property="v:itemreviewed").get_text(" ", strip=True)
    assert record["title"] and re.search(r"\d{4}", record["year_or_date"])


def test_real_summary_and_encoding(snapshot):
    soup, record = snapshot
    assert record["summary"]
    for node in soup.find_all(id=["link-report", "link-report-intra"]):
        expanded = node.select_one(".all.hidden")
        if expanded:
            assert record["summary"] == " ".join(expanded.stripped_strings)
    payload = json.dumps(record, ensure_ascii=False)
    assert not any(marker in payload for marker in ("\ufffd", "锟斤拷", "\\u0000"))


def test_real_comment_ids_and_full_text(snapshot):
    soup, record = snapshot
    by_id = {}
    for item in soup.find_all(class_="comment-item"):
        cid = item.get("data-cid", "") or item.get("id", "").removeprefix("comment-")
        full = item.select_one(".comment-content .full")
        body = (full if full and full.get_text(strip=True) else
                item.find(class_="short") or item.find(class_="comment-content"))
        if cid.isascii() and cid.isdigit() and body and body.get_text(strip=True):
            by_id.setdefault(cid, " ".join(body.stripped_strings))
    assert [c["source_id"] for c in record["comments"]] == list(by_id)[:3]
    for comment in record["comments"]:
        assert comment["text"] == by_id[comment["source_id"]]
