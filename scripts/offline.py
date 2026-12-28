"""第 02.1 轮 · 批量核对本地 HTML 的来源，生成同名 JSON 或直接离线解析。"""
import argparse
import hashlib
import json
import re
from datetime import datetime, timezone

from bs4 import BeautifulSoup

from .collect import ROOT, movie_schema, parse, parse_comments, run
from .douban_source import BASE, StopCollection, check_page, save

PAGE = re.compile(r"https://movie\.douban\.com/subject/([1-9][0-9]{0,14})(/comments)?/?")
SAVED = re.compile(r"<!--\s*saved from url=\(\d+\)(https://[^\s>]+?)\s*-->", re.I)


def identify(html, explicit=None):
    """仅信任页面自身的来源声明及用户提供的地址，不能从推荐链接或文件名推测。"""
    soup = BeautifulSoup(html, "html.parser")
    refs = []
    if explicit:
        if not PAGE.fullmatch(explicit):
            raise StopCollection("显式地址必须是无参数的 HTTPS 电影详情或短评首页")
        refs.append(("provided_url", explicit))
    refs.extend(("browser", url) for url in SAVED.findall(html[:4096]))
    for tag in soup.select('link[rel="canonical"][href], meta[property="og:url"][content]'):
        refs.append(("canonical" if tag.name == "link" else "og:url", tag.get("href") or tag.get("content")))
    url = movie_schema(soup).get("url")
    if isinstance(url, str) and url.startswith("https://"):
        refs.append(("Movie.url", url))
    if not refs:
        raise StopCollection("未发现绝对来源地址，核实原地址后使用 --file 和 --url")
    candidates = set()
    for _, url in refs:
        safe = re.split(r"[?#]", url or "", 1)[0]
        match = PAGE.fullmatch(safe)
        if not match:
            raise StopCollection("页面来源不属于允许的电影详情或短评首页")
        candidates.add((match[1], bool(match[2])))
    if len(candidates) != 1:
        raise StopCollection("来源声明相互冲突")
    mid, is_comments = candidates.pop()
    # 结构化数据常用站内相对路径，不能单独证明域名，但能发现 ID 冲突。
    relative = movie_schema(soup).get("url")
    if isinstance(relative, str) and relative.startswith("/subject/"):
        if relative.rstrip("/") != f"/subject/{mid}":
            raise StopCollection("Movie.url 与电影 ID 冲突")
    return mid, is_comments, [name for name, _ in refs]


def validate_stamp(stamp):
    try:
        dt = datetime.fromisoformat(stamp)
    except (ValueError, TypeError):
        raise StopCollection("保存时间格式无效") from None
    if dt.tzinfo is None or dt > datetime.now(timezone.utc):
        raise StopCollection("保存时间须带时区且不能在未来")
    return stamp


def prepare(path, *, confirm_mtime=False, saved_at=None, url=None):
    if path.is_symlink() or not path.is_file():
        raise StopCollection("仅接受本地普通 HTML 文件")
    raw = path.read_bytes()
    html = raw.decode("utf-8-sig")
    digest = hashlib.sha256(raw).hexdigest()
    sidecar = path.with_suffix(".json")
    previous = None
    if sidecar.is_symlink():
        raise StopCollection("不读取链接指向的元数据")
    if sidecar.exists():
        previous = json.loads(sidecar.read_text(encoding="utf-8-sig"))
        if not isinstance(previous, dict) or not previous.get("url"):
            raise StopCollection("已有元数据无有效来源，未覆盖")
        if previous.get("sha256", digest) != digest:
            raise StopCollection("原文件与元数据摘要不符，未覆盖")
    mid, is_comments, evidence = identify(html, url or (previous and previous["url"]))
    source = f"{BASE}/subject/{mid}/" + ("comments/" if is_comments else "")
    if path.stem.isdecimal() and path.stem != mid:
        raise StopCollection("数字文件名与页面 ID 冲突")
    soup = check_page(html, mid, comments=is_comments)
    if previous:
        if previous.get("douban_id", mid) != mid:
            raise StopCollection("已有元数据条目 ID 冲突，未覆盖")
        if previous["url"] != source or (saved_at and saved_at != previous.get("captured_at")):
            raise StopCollection("来源或时间与既有元数据冲突，未覆盖")
        stamp = validate_stamp(previous.get("captured_at"))
        basis = previous.get("time_basis", "existing_sidecar")
        if basis not in ("confirmed_file_mtime", "user_provided", "existing_sidecar"):
            raise StopCollection("不支持的时间来源")
    elif saved_at:
        stamp = validate_stamp(saved_at)
        basis = "user_provided"
    elif confirm_mtime:
        stamp = validate_stamp(datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat())
        basis = "confirmed_file_mtime"
    else:
        raise StopCollection("已识别条目 " + mid + "，未确认保存时间，未写入 JSON")
    meta = dict(url=source, captured_at=stamp, sha256=digest, time_basis=basis)
    title = None if is_comments else parse(soup, mid, meta, "offline")["title"]
    if not previous:
        save(sidecar, {**meta, "douban_id": mid, "title": title,
                       "kind": "comments" if is_comments else "detail", "url_evidence": evidence})
    return mid, is_comments, soup, meta, title


class DirectorySource:
    """只读内存中的已校验页面，无 HTTP 请求方法。"""
    mode = "offline"

    def __init__(self):
        self.requests = []
        self.pages = {}

    def load(self, mid):
        soup, meta = self.pages[mid, False]
        if (mid, True) in self.pages:
            comments, provenance = self.pages[mid, True]
            meta = {**meta, "comment_page": (parse_comments(comments), provenance)}
        return soup, meta, "offline"


def scan(folder, *, filename=None, **options):
    folder.mkdir(parents=True, exist_ok=True)
    files = sorted((p for p in folder.iterdir() if p.suffix.lower() in {".html", ".htm"}
                    and (not filename or p.name == filename)), key=lambda p: p.name)
    src = DirectorySource()
    errors = []
    duplicates = set()
    if not files:
        errors.append({"reason": "没有匹配的 HTML 文件"})
    for i, path in enumerate(files, 1):
        try:
            mid, comments, soup, meta, title = prepare(path, **options)
            key = (mid, comments)
            if key in src.pages or key in duplicates:
                src.pages.pop(key, None)
                duplicates.add(key)
                raise StopCollection(f"{mid} 同类页面重复，请只保留一份可核实快照")
            src.pages[key] = soup, meta
            print(f"文件 {i}  {mid}  {'短评页' if comments else title or '缺少片名'}  {meta['time_basis']}")
        except (StopCollection, OSError, ValueError) as exc:
            errors.append({"file_number": i, "reason": str(exc) if isinstance(exc, StopCollection)
                           else type(exc).__name__})
    for mid, comments in src.pages:
        if comments and (mid, False) not in src.pages:
            errors.append({"douban_id": mid, "reason": "短评页缺少同一条目的电影详情页"})
    return src, errors


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--file", help="只处理 offline 目录下指定的单个 HTML 文件名")
    cli.add_argument("--url", help="已核实的无参数来源，须与 --file 配合使用")
    cli.add_argument("--metadata-only", action="store_true", help="只生成或核验同名元数据")
    cli.add_argument("--preview", action="store_true", help="在本机显示首条完整记录的 JSON，短评截断")
    times = cli.add_mutually_exclusive_group()
    times.add_argument("--confirm-mtime", action="store_true", help="本人确认文件修改时间就是原始保存时间")
    times.add_argument("--saved-at", help="已核实的 ISO 8601 保存时间，含时区，仅用于单文件")
    args = cli.parse_args()
    if (args.url or args.saved_at) and not args.file:
        cli.error("--url 或 --saved-at 只能用于 --file 指定的单个文件")
    folder = ROOT / "data/raw/offline"
    print("离线目录", folder)
    source, errors = scan(folder, filename=args.file, confirm_mtime=args.confirm_mtime,
                          saved_at=args.saved_at, url=args.url)
    for error in errors:
        print("输入问题", error.get("file_number", ""), error["reason"])
    if args.metadata_only:
        return int(bool(errors))
    ids = [mid for mid, comments in source.pages if not comments]
    report = run(ids, source, ROOT / "data/interim", batch=True, input_errors=errors, preview=args.preview)
    return int(bool(errors or report["failures"] or not ids))


if __name__ == "__main__":
    raise SystemExit(main())
