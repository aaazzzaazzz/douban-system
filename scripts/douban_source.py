"""豆瓣电影详情页的只读获取与本地快照。只访问固定域名和数字条目路径。"""
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

BASE = "https://movie.douban.com"
ROBOTS = BASE + "/robots.txt"
AGENT = "NewDoubanCourse/1.0 (student project)"
SUBJECT = re.compile(r"https://movie\.douban\.com/subject/([1-9][0-9]{0,14})/?")


class StopCollection(Exception):
    """遇到访问限制、无法核验规则或快照错误时停止整批。"""


def redirect_info(url, location):
    """只返回可公开的诊断信息和可安全跟随的地址，不记录查询串或任意路径。"""
    if not location:
        return {"kind": "缺少 Location"}, None
    try:
        if re.search(r"[\x00-\x20\\]", location):
            raise ValueError
        target = urljoin(url, location)
        parts = urlsplit(target)
        host, path = parts.hostname or "", parts.path.lower()
    except ValueError:
        return {"kind": "无效地址"}, None
    known = {"movie.douban.com", "www.douban.com", "accounts.douban.com",
             "sec.douban.com", "douban.com", "m.douban.com"}
    info = {"host": host if host in known else "其他主机",
            "has_query": bool(parts.query), "scheme": "https" if parts.scheme == "https" else "其他"}
    if host in known and re.fullmatch(
            r"/(?:c|login|passport/login|accounts/login|captcha|verify|forbidden|sorry|challenge)/?", path):
        info["path"] = path
    old = SUBJECT.fullmatch(url)
    new = SUBJECT.fullmatch(target)
    if old and new and old[1] == new[1]:
        info.update(kind="同条目公开详情", path=parts.path)
        return info, target
    if host == "sec.douban.com" or re.search("captcha|verify|challenge|security", path):
        info["kind"] = "安全验证入口"
    elif host == "accounts.douban.com" or re.search("login|signin|passport", path):
        info["kind"] = "登录或账号入口"
    elif re.search("forbidden|blocked|deny|sorry|ratelimit|too_many", path):
        info["kind"] = "访问限制"
    else:
        info["kind"] = "其他或不符合详情地址规则"
    return info, None


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save(path: Path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    if isinstance(content, bytes):
        tmp.write_bytes(content)
    else:
        tmp.write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def read_ids(path):
    ids = []
    for i, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = SUBJECT.fullmatch(line)
        if not match:
            raise ValueError(f"第 {i} 行不是允许的豆瓣电影详情 URL")
        if match[1] not in ids:
            ids.append(match[1])
    if not ids:
        raise ValueError("URL 清单为空")
    return ids


def check_page(html, movie_id, *, comments=False):
    soup = BeautifulSoup(html, "html.parser")
    heading = " ".join(node.get_text(strip=True) for node in soup.select("title,h1"))
    if (soup.select_one('input[name*="captcha"], #captcha_image, form[action*="captcha"]')
            or re.search(r"验证码|安全验证|访问验证|异常请求|访问受限|请求过于频繁|登录豆瓣|禁止访问|access denied|captcha",
                         heading, re.I)
            or (not soup.select_one("#info") and re.search(
                r"请输入验证码|验证后继续|请求过于频繁|访问异常", soup.get_text(strip=True)))
            or (comments and not soup.select_one(".comment-item, #comments"))
            or (not comments and not soup.select_one(
                '#content h1, h1 [property="v:itemreviewed"], meta[property="og:title"], h1 .year'))):
        raise StopCollection("验证、拒绝或无法识别的详情页")
    expected = f"{BASE}/subject/{movie_id}" + ("/comments" if comments else "")
    for link in soup.select('link[rel="canonical"][href], meta[property="og:url"][content]'):
        declared = link.get("href") or link.get("content", "")
        if declared.split("?")[0].split("#")[0].rstrip("/") != expected:
            raise StopCollection("页面地址与条目 ID 不一致")
    return soup


class Source:
    def __init__(self, raw, mode, timeout=15, retries=1, delay=8):
        self.raw = raw / mode
        if mode == "offline":
            self.raw.mkdir(parents=True, exist_ok=True)
        self.mode = mode
        self.timeout = timeout
        self.retries = retries
        self.delay = max(5, delay)
        self.next_time = 0
        self.rules = None
        self.requests = []

    def get(self, url, redirected=False):
        response = self._request(url)
        event = self.requests[-1]
        status = response.status_code
        if status == 200:
            return response.content
        if status in (301, 302, 303, 307, 308):
            info, target = redirect_info(url, getattr(response, "headers", {}).get("Location"))
            event["location"] = info
            event["followed"] = False
            if target and target != url and not redirected:
                self.check_rules(target)
                event["followed"] = True
                return self.get(target, redirected=True)
            reason = "循环或超过一次跳转" if target else info["kind"]
            raise StopCollection(f"HTTP {status}，{reason}，停止")
        reason = {401: "需要认证", 403: "拒绝访问", 429: "限流"}.get(status, "异常响应")
        raise StopCollection(f"HTTP {status}，{reason}，停止")

    def _request(self, url):
        for attempt in range(self.retries + 1):
            time.sleep(max(0, self.next_time - time.monotonic()))
            event = {"url": url, "time": now(), "attempt": attempt + 1}
            self.requests.append(event)
            try:
                response = requests.get(url, headers={"User-Agent": AGENT},
                                        timeout=self.timeout, allow_redirects=False)
                event["status"] = response.status_code
                return response
            except requests.RequestException as exc:
                event["error"] = type(exc).__name__
                if not isinstance(exc, requests.Timeout) or attempt == self.retries:
                    raise StopCollection(event["error"]) from exc
            finally:
                self.next_time = time.monotonic() + self.delay

    def check_rules(self, url):
        if self.rules is None:
            raw = self.get(ROBOTS)
            text = raw.decode("utf-8-sig")
            if not re.search(r"(?im)^\s*user-agent:\s*\*", text) or "<html" in text.lower():
                raise StopCollection("无法核验 robots.txt")
            self.rules = RobotFileParser()
            self.rules.parse(text.splitlines())
            save(self.raw / "robots.txt", raw)
            self.delay = max(self.delay, self.rules.crawl_delay(AGENT) or 0)
            self.next_time = time.monotonic() + self.delay
            # 标准库不能完整识别通配路径，遇到可能作用于详情页的规则保守停止。
            for pattern in re.findall(r"(?im)^\s*disallow:[ \t]*([^#\s]+)", text):
                prefix = re.split(r"[*$]", pattern)[0]
                if prefix != pattern and ("/subject/".startswith(prefix) or prefix.startswith("/subject/")):
                    raise StopCollection("详情页存在特殊 robots 规则，暂停待核实")
        if not self.rules.can_fetch(AGENT, url):
            raise StopCollection("robots.txt 禁止访问")

    def load(self, movie_id):
        url = f"{BASE}/subject/{movie_id}/"
        page = self.raw / f"{movie_id}.html"
        sidecar = page.with_suffix(".json")
        if self.mode == "online" and not page.exists() and not sidecar.exists():
            self.check_rules(url)
            raw = self.get(url)
            captured = now()
            soup = check_page(raw.decode("utf-8-sig"), movie_id)
            meta = dict(url=url, captured_at=captured, sha256=hashlib.sha256(raw).hexdigest(),
                        fetched_url=self.requests[-1]["url"], time_basis="response_time")
            save(page, raw)
            save(sidecar, meta)
            return soup, meta, "online"
        if not page.exists() or not sidecar.exists():
            raise StopCollection(f"缺少 {movie_id}.html 或同名来源 JSON")
        raw = page.read_bytes()
        meta = json.loads(sidecar.read_text(encoding="utf-8-sig"))
        if not isinstance(meta, dict) or meta.get("url") != url:
            raise StopCollection("来源 URL 不匹配")
        stamp = meta.get("captured_at")
        if not isinstance(stamp, str) or datetime.fromisoformat(stamp).tzinfo is None:
            raise StopCollection("采集时间须含时区")
        digest = hashlib.sha256(raw).hexdigest()
        if (self.mode == "online" or "sha256" in meta) and meta.get("sha256") != digest:
            raise StopCollection("快照校验失败")
        soup = check_page(raw.decode("utf-8-sig"), movie_id)
        basis = meta.get("time_basis", "existing_sidecar")
        return soup, dict(url=url, captured_at=stamp, sha256=digest, time_basis=basis), (
            "offline" if self.mode == "offline" else "cache")
