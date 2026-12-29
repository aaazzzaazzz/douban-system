"""离线重跑电影详情片段的解析与清洗，逐文件对照已发布批次。"""
import json
from hashlib import sha256
from pathlib import Path
from tempfile import mkdtemp

from . import clean
from .collect import ROOT, parse
from .douban_source import StopCollection, check_page, read_ids


def extract(sample):
    manifest = json.loads((sample / "manifest.json").read_text(encoding="utf-8"))
    ids = sorted(read_ids(ROOT / "scripts/urls.txt"))
    if [item["douban_id"] for item in manifest] != ids:
        raise ValueError("片段清单与电影 URL 清单不一致")
    records = []
    for item in manifest:
        mid = item["douban_id"]
        raw = (sample / f"{mid}.html").read_bytes()
        if sha256(raw).hexdigest() != item["excerpt_sha256"]:
            raise ValueError(f"{mid} HTML 片段摘要不匹配")
        soup = check_page(raw.decode("utf-8"), mid)
        # 原件摘要用于追溯，不能用裁剪后的片段摘要代替。
        meta = dict(url=item["url"], captured_at=item["captured_at"],
                    time_basis=item["time_basis"], sha256=item["original_sha256"])
        record = parse(soup, mid, meta, "offline")
        records.append(record)
        print(mid, record["title"], "短评", len(record["comments"]))
    return records


def replay(sample=ROOT / "data/sample", output=ROOT / "data/interim/replay"):
    records = extract(sample)
    output.mkdir(parents=True, exist_ok=True)
    batch = Path(mkdtemp(dir=output, prefix="batch-"))
    print("离线片段解析，无网络请求。输出目录", batch)
    source = batch / "movies.json"
    # 首次采集 JSON 由 Windows 文本模式写出，复现其 CRLF 以核对输入摘要。
    source.write_bytes(clean.encode(records).replace(b"\n", b"\r\n"))
    reference = ROOT / "data/clean"
    expected = json.loads((reference / "quality_report.json").read_text(encoding="utf-8"))
    result = batch / "clean"
    report = clean.run(source, result, expected["input_sha256"])
    for name in clean.OUTPUTS:
        if (result / name).read_bytes() != (reference / name).read_bytes():
            raise ValueError(f"{name} 与仓库样例不一致")
    print("电影", report["after"]["movies"], "短评", report["after"]["comments"],
          "字段变更", report["modified_field_count"], "拒绝", report["rejected_records"])
    print("清洗结果、质量报告和拒绝清单均与仓库一致。电影 SHA-256", report["movies_sha256"])
    return result


if __name__ == "__main__":
    try:
        replay()
    except (OSError, KeyError, TypeError, ValueError, StopCollection) as exc:
        raise SystemExit(f"离线复验失败：{exc}") from exc
