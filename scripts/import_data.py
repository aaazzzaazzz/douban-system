"""第 07 轮正式导入入口：只读取 data/clean，事务内幂等导入并核对。

设计依据见 docs/数据库设计.pdf 第 13、18 页 与 docs/设计决策.md。
本程序不抓取网页、不改写清洗文件、不删除或清空任何数据。
"""
import argparse
import json
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path

import psycopg2
from psycopg2.extensions import TRANSACTION_STATUS_IDLE

try:
    from db_config import connect, read_snapshot
except ModuleNotFoundError:  # 以 scripts.import_data 方式载入时
    from scripts.db_config import connect, read_snapshot

ROOT = Path(__file__).resolve().parents[1]
CLEAN_DIR = ROOT / "data" / "clean"
FORMAL_MOVIES_SHA256 = "5c3f312b55500f6c6d798e681687f1523e84d3b03d101e692867d9b99af1b373"
LOCK_CLASS, LOCK_KEY = 20260707, 1

TOP_KEYS = frozenset({
    "douban_id", "title", "raw_title", "original_title", "title_status",
    "release_year", "directors", "genres", "summary", "douban_rating",
    "rating_scale", "comments", "source_url", "source_mode", "time_basis",
    "sha256", "captured_at",
})
COMMENT_KEYS = frozenset({"source_id", "text"})
QUALITY_FIELDS = frozenset({
    "movies", "unique_movie_ids", "duplicate_movies", "comments",
    "unique_comment_ids", "duplicate_comments", "unique_director_names",
    "director_links", "unique_genres", "genre_links", "genre_counts",
    "missing_fields", "missing_by_field", "invalid_ratings", "invalid_years",
    "empty_genres", "no_directors", "no_comments",
})
MISSING_FIELDS = (
    "douban_id", "title", "release_year", "directors", "genres", "summary",
    "douban_rating", "rating_scale", "comments", "source_url", "source_mode",
    "captured_at", "time_basis", "sha256", "comments.source_id", "comments.text",
)
TABLES = (
    "movies", "movie_sources", "directors", "movie_directors", "genres",
    "movie_genres", "reviews",
)
ALL_TABLES = (
    "movies", "movie_sources", "directors", "movie_directors", "genres",
    "movie_genres", "reviews", "users", "movie_statuses", "ratings",
    "review_likes", "movie_lists", "movie_list_items", "follows",
)


class ImportFailure(Exception):
    """可预期失败，命令行据此给出退出码和可读说明。"""


class SourceError(ImportFailure):
    """清洗文件、质量报告或字段不符合导入契约。"""


class ConflictError(ImportFailure):
    """相同来源键对应的数据库内容与输入不一致。"""


class VerificationError(ImportFailure):
    """写入后的逐字段核验没有通过，必须回滚。"""


class DatabaseFailure(ImportFailure):
    """连接、权限或数据库执行失败。"""


@dataclass(frozen=True)
class ReviewInput:
    source_id: str
    body: str


@dataclass(frozen=True)
class MovieInput:
    douban_id: str
    title: str
    raw_title: str
    original_title: str | None
    title_status: str
    release_year: int
    directors: tuple[str, ...]
    genres: tuple[str, ...]
    summary: str
    douban_rating: Decimal
    rating_scale: int
    comments: tuple[ReviewInput, ...]
    source_url: str
    source_mode: str
    time_basis: str
    source_sha256: str
    captured_at: datetime


@dataclass(frozen=True)
class Batch:
    movies: tuple[MovieInput, ...]
    movies_sha256: str
    quality_after: dict
    rejected_count: int


def text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise SourceError(f"{label}必须是非空字符串")
    return value


def _positive_id(value, label):
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]*", value):
        raise SourceError(f"{label}必须是正整数的十进制字符串（不含前导零）")
    return value


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise SourceError(f"{label}必须是精确数值")
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError) as exc:
        raise SourceError(f"{label}不是有效十进制数") from exc
    if not number.is_finite():
        raise SourceError(f"{label}必须是有限数值")
    return number


def _timestamp(value, label):
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise SourceError(f"{label}必须是 ISO 8601 时间") from exc
    else:
        raise SourceError(f"{label}必须是带时区的 ISO 8601 时间")
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise SourceError(f"{label}必须包含时区")
    moment = moment.astimezone(timezone.utc)
    # 允许处理过程中出现极小误差；正式数据是历史采集时刻。
    if moment > datetime.now(timezone.utc) + timedelta(minutes=1):
        raise SourceError(f"{label}不能是未来时间")
    return moment


def _derived_title_status(original_title):
    return "unsplit" if original_title is None else "explicit"


def validate_movie(raw, position, current_year):
    """逐字段校验一条原始电影对象；不修改任何输入值。"""
    where = f"第 {position} 部电影"
    if not isinstance(raw, dict):
        raise SourceError(f"{where}必须是 JSON 对象")
    if set(raw) != TOP_KEYS:
        missing = sorted(TOP_KEYS - set(raw))
        extra = sorted(set(raw) - TOP_KEYS)
        raise SourceError(f"{where}顶层字段不符，缺少 {missing}，多出 {extra}")

    douban_id = _positive_id(raw["douban_id"], where + " douban_id")
    title = text(raw["title"], where + " title")
    raw_title = text(raw["raw_title"], where + " raw_title")
    original = raw["original_title"]
    if original is not None:
        original = text(original, where + " original_title")
    status = raw["title_status"]
    if status not in ("unsplit", "explicit"):
        raise SourceError(f"{where} title_status 只能是 unsplit 或 explicit")
    if status != _derived_title_status(original):
        raise SourceError(
            f"{where} title_status={status} 与原标题规则冲突，应为 "
            f"{_derived_title_status(original)}"
        )

    year = raw["release_year"]
    if isinstance(year, bool) or not isinstance(year, int):
        raise SourceError(f"{where} release_year 必须是整数")
    if not 1888 <= year <= current_year:
        raise SourceError(f"{where} release_year={year} 不在 1888 至 {current_year}")

    def string_list(value, label):
        if not isinstance(value, list) or not value:
            raise SourceError(f"{where} {label}必须是非空数组")
        items = []
        for index, item in enumerate(value, 1):
            items.append(text(item, f"{where} {label}[{index}]"))
        if label == "genres" and len(set(items)) != len(items):
            raise SourceError(f"{where} genres 含重复类型名")
        return tuple(items)

    directors = string_list(raw["directors"], "directors")
    genres = string_list(raw["genres"], "genres")
    summary = text(raw["summary"], where + " summary")

    rating = _number(raw["douban_rating"], where + " douban_rating")
    scale = raw["rating_scale"]
    if isinstance(scale, bool) or not isinstance(scale, int):
        raise SourceError(f"{where} rating_scale 必须是整数")
    if scale != 10:
        raise SourceError(f"{where} rating_scale 必须为 10")
    if not (rating > 0 and rating <= scale):
        raise SourceError(f"{where} douban_rating={rating} 必须大于 0 且不超过 {scale}")

    source_url = text(raw["source_url"], where + " source_url")
    expected_url = f"https://movie.douban.com/subject/{douban_id}/"
    if source_url != expected_url:
        raise SourceError(f"{where} source_url 与 douban_id 不匹配")
    source_mode = raw["source_mode"]
    if source_mode != "offline":
        raise SourceError(f"{where} source_mode 必须为本批已确认的 offline")
    time_basis = raw["time_basis"]
    if time_basis != "confirmed_file_mtime":
        raise SourceError(f"{where} time_basis 必须为 confirmed_file_mtime")
    digest = text(raw["sha256"], where + " sha256")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        raise SourceError(f"{where} sha256 必须是 64 位十六进制")
    captured_at = _timestamp(raw["captured_at"], where + " captured_at")

    comments_raw = raw["comments"]
    if not isinstance(comments_raw, list) or not comments_raw:
        raise SourceError(f"{where} comments 必须是非空数组")
    comments = []
    for index, comment in enumerate(comments_raw, 1):
        label = f"{where} comments[{index}]"
        if not isinstance(comment, dict) or set(comment) != COMMENT_KEYS:
            raise SourceError(f"{label}必须只含 source_id 与 text")
        source_id = _positive_id(comment["source_id"], label + " source_id")
        body = text(comment["text"], label + " text")
        comments.append(ReviewInput(source_id, body))
    if len({c.source_id for c in comments}) != len(comments):
        raise SourceError(f"{where} 内存在重复外部短评 ID")

    return MovieInput(
        douban_id, title, raw_title, original, status, year, directors, genres,
        summary, rating, scale, tuple(comments), source_url, source_mode,
        time_basis, digest, captured_at,
    )


def validate_movies(raw_movies, current_year=None):
    """校验整个数组，返回不可变的已验证批对象和完整统计。"""
    if not isinstance(raw_movies, list) or not raw_movies:
        raise SourceError("movies.json 顶层必须是非空 JSON 数组")
    current_year = current_year or datetime.now(timezone.utc).year
    movies = tuple(
        validate_movie(item, index, current_year)
        for index, item in enumerate(raw_movies, 1)
    )
    movie_ids = [m.douban_id for m in movies]
    if len(set(movie_ids)) != len(movie_ids):
        raise SourceError("movies.json 中存在重复 douban_id")
    seen_reviews = set()
    for movie in movies:
        for review in movie.comments:
            if review.source_id in seen_reviews:
                raise SourceError(f"外部短评 ID {review.source_id} 在不同电影间重复")
            seen_reviews.add(review.source_id)

    comments = [c for m in movies for c in m.comments]
    director_names = [name for m in movies for name in m.directors]
    genre_names = [name for m in movies for name in m.genres]
    genre_counts = Counter(genre_names)
    summary = {
        "movies": len(movies),
        "unique_movie_ids": len(set(movie_ids)),
        "duplicate_movies": len(movie_ids) - len(set(movie_ids)),
        "comments": len(comments),
        "unique_comment_ids": len({c.source_id for c in comments}),
        "duplicate_comments": len(comments) - len({c.source_id for c in comments}),
        "unique_director_names": len(set(director_names)),
        "director_links": len(director_names),
        "unique_genres": len(set(genre_names)),
        "genre_links": len(genre_names),
        "genre_counts": dict(sorted(genre_counts.items())),
        "missing_fields": 0,
        "missing_by_field": {name: 0 for name in MISSING_FIELDS},
        "invalid_ratings": 0,
        "invalid_years": 0,
        "empty_genres": 0,
        "no_directors": 0,
        "no_comments": 0,
    }
    return movies, summary


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf8"), parse_float=Decimal)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SourceError(f"无法读取或解析 {path.name}：{exc}") from exc


def load_source(data_dir=CLEAN_DIR, expected_sha256=None):
    """读取正式清洗文件和质量报告，验证来源摘要与质量报告一致性。"""
    data_dir = Path(data_dir)
    movies_path = data_dir / "movies.json"
    report_path = data_dir / "quality_report.json"
    rejected_path = data_dir / "rejected_records.json"
    try:
        raw_bytes = movies_path.read_bytes()
    except OSError as exc:
        raise SourceError(f"无法读取正式清洗文件：{exc}") from exc
    actual_sha = sha256(raw_bytes).hexdigest()
    expected = expected_sha256
    if expected is not None and actual_sha.lower() != expected.lower():
        raise SourceError(
            f"movies.json SHA-256 不符：实际 {actual_sha}，预期 {expected}"
        )

    report = _read_json(report_path)
    rejected = _read_json(rejected_path)
    if not isinstance(report, dict) or not isinstance(rejected, list):
        raise SourceError("质量报告必须是对象，拒绝清单必须是数组")
    report_sha = report.get("movies_sha256")
    if not isinstance(report_sha, str) or report_sha.lower() != actual_sha:
        raise SourceError("质量报告的 movies_sha256 与 movies.json 实际摘要不一致")
    if rejected:
        raise SourceError(f"拒绝清单仍有 {len(rejected)} 条，不得导入")
    if report.get("rejected_records") != 0 or report.get("rejected_movies") != 0 \
            or report.get("rejected_comments") != 0:
        raise SourceError("质量报告仍记录拒绝项，不得导入")
    if report.get("duplicates_removed") != []:
        raise SourceError("质量报告仍记录被删除的重复项")
    after = report.get("after")
    if not isinstance(after, dict) or set(after) != QUALITY_FIELDS:
        raise SourceError("质量报告 after 字段集合与本轮质量核对规则不符")

    raw_movies = _read_json(movies_path)
    movies, computed = validate_movies(raw_movies)
    for key in QUALITY_FIELDS:
        if after.get(key) != computed[key]:
            raise SourceError(
                f"质量报告 after.{key} 与实际清洗文件不一致："
                f"报告 {after.get(key)!r}，计算 {computed[key]!r}"
            )
    if not expected_sha256:
        # 未指定固定摘要时仍以质量报告自身的 64 位摘要作一次基本校验。
        if not re.fullmatch(r"[0-9a-fA-F]{64}", report_sha):
            raise SourceError("质量报告的 movies_sha256 不是 64 位十六进制")
    return Batch(movies, actual_sha, computed, len(rejected))


def _movie_row(cur, douban_id):
    cur.execute(
        """SELECT m.movie_id, m.title, m.raw_title, m.original_title,
                  m.release_year, m.summary,
                  s.douban_id, s.source_url, s.source_mode, s.captured_at,
                  s.time_basis, s.sha256, s.douban_rating, s.rating_scale
           FROM movie_sources AS s JOIN movies AS m USING (movie_id)
           WHERE s.douban_id = %s""",
        (douban_id,),
    )
    return cur.fetchone()


def _differences(expected, actual, labels):
    return [
        f"{label}: 输入={want!r} 数据库={got!r}"
        for label, want, got in zip(labels, expected, actual)
        if want != got
    ]


def _verify_movie_fields(movie, row):
    labels = (
        "movie_id", "title", "raw_title", "original_title", "release_year",
        "summary", "douban_id", "source_url", "source_mode", "captured_at",
        "time_basis", "sha256", "douban_rating", "rating_scale",
    )
    expected = (
        row[0], movie.title, movie.raw_title, movie.original_title,
        movie.release_year, movie.summary, movie.douban_id, movie.source_url,
        movie.source_mode, movie.captured_at, movie.time_basis,
        movie.source_sha256, movie.douban_rating, movie.rating_scale,
    )
    actual = tuple(row)
    # movie_id 只用于返回，不参与和输入字段的比较。
    return _differences(expected[1:], actual[1:], labels[1:])


def _director_rows(cur, movie_id):
    cur.execute(
        """SELECT md.billing_order, d.director_id, d.name
           FROM movie_directors AS md JOIN directors AS d USING (director_id)
           WHERE md.movie_id = %s ORDER BY md.billing_order""",
        (movie_id,),
    )
    return cur.fetchall()


def _check_directors(cur, movie_id, movie):
    rows = _director_rows(cur, movie_id)
    expected = [(index, name) for index, name in enumerate(movie.directors, 1)]
    actual = [(row[0], row[2]) for row in rows]
    if expected != actual:
        raise ConflictError(
            f"电影 {movie.douban_id} 的导演署名与数据库冲突："
            f"输入 {expected!r}，数据库 {actual!r}"
        )
    return [row[1] for row in rows]


def _genre_names(cur, movie_id):
    cur.execute(
        """SELECT g.name FROM movie_genres AS mg JOIN genres AS g USING (genre_id)
           WHERE mg.movie_id = %s ORDER BY g.name""",
        (movie_id,),
    )
    return [row[0] for row in cur.fetchall()]


def _review_row(cur, source_id):
    cur.execute(
        """SELECT review_id, movie_id, origin, user_id, source_id, body,
                  published_at, updated_at, source_movie_id
           FROM reviews WHERE origin = 'douban' AND source_id = %s""",
        (source_id,),
    )
    return cur.fetchone()


def _check_existing_review(row, movie_id, review):
    if row is None:
        raise ConflictError(f"电影 {movie_id} 缺少外部短评 {review.source_id}")
    review_id, actual_movie, origin, user_id, source_id, body, published, updated, source_movie = row
    problems = []
    if actual_movie != movie_id:
        problems.append(f"movie_id: 输入={movie_id} 数据库={actual_movie}")
    if origin != "douban":
        problems.append(f"origin: 期望 douban 数据库={origin}")
    if user_id is not None:
        problems.append("user_id 应为 NULL")
    if source_id != review.source_id:
        problems.append("source_id 不一致")
    if body != review.body:
        problems.append("短评正文不一致")
    if published is not None or updated is not None:
        problems.append("外部短评的发表/编辑时间应为 NULL")
    if source_movie != movie_id:
        problems.append("source_movie_id 与电影不一致")
    if problems:
        raise ConflictError(
            f"外部短评 {review.source_id} 与数据库冲突：" + "；".join(problems)
        )
    return review_id


def _check_genre_set(cur, movie_id, movie):
    actual = _genre_names(cur, movie_id)
    expected = sorted(movie.genres)
    if actual != expected:
        raise ConflictError(
            f"电影 {movie.douban_id} 的类型集合与数据库冲突："
            f"输入 {expected!r}，数据库 {actual!r}"
        )
    return actual


def _insert_movie(cur, movie):
    cur.execute(
        """INSERT INTO movies
               (title, raw_title, original_title, release_year, summary)
           VALUES (%s, %s, %s, %s, %s) RETURNING movie_id""",
        (movie.title, movie.raw_title, movie.original_title, movie.release_year, movie.summary),
    )
    return cur.fetchone()[0]


def _insert_source(cur, movie_id, movie):
    cur.execute(
        """INSERT INTO movie_sources
               (movie_id, douban_id, source_url, source_mode, captured_at,
                time_basis, sha256, douban_rating, rating_scale)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (movie_id, movie.douban_id, movie.source_url, movie.source_mode,
         movie.captured_at, movie.time_basis, movie.source_sha256,
         movie.douban_rating, movie.rating_scale),
    )


def _insert_review(cur, movie_id, review):
    cur.execute(
        """INSERT INTO reviews
               (movie_id, origin, user_id, source_id, body, published_at, updated_at)
           VALUES (%s, 'douban', NULL, %s, %s, NULL, NULL)
           RETURNING review_id""",
        (movie_id, review.source_id, review.body),
    )
    return cur.fetchone()[0]


def _ensure_genre(cur, name, cache, inserted, reused):
    if name in cache:
        return cache[name]
    cur.execute("SELECT genre_id FROM genres WHERE name = %s", (name,))
    row = cur.fetchone()
    if row:
        genre_id = row[0]
        reused.add(name)
    else:
        cur.execute("INSERT INTO genres (name) VALUES (%s) RETURNING genre_id", (name,))
        genre_id = cur.fetchone()[0]
        inserted.add(name)
    cache[name] = genre_id
    return genre_id


def _insert_directors(cur, movie_id, movie):
    for order, name in enumerate(movie.directors, 1):
        cur.execute("INSERT INTO directors (name) VALUES (%s) RETURNING director_id", (name,))
        director_id = cur.fetchone()[0]
        cur.execute(
            """INSERT INTO movie_directors (movie_id, director_id, billing_order)
               VALUES (%s, %s, %s)""",
            (movie_id, director_id, order),
        )


def _insert_genres(cur, movie_id, movie, cache, inserted, reused):
    for name in movie.genres:
        genre_id = _ensure_genre(cur, name, cache, inserted, reused)
        cur.execute(
            "INSERT INTO movie_genres (movie_id, genre_id) VALUES (%s, %s)",
            (movie_id, genre_id),
        )


def _new_movie(cur, movie, counts, genre_cache, inserted_genres, reused_genres):
    movie_id = _insert_movie(cur, movie)
    counts["inserted"]["movies"] += 1
    _insert_source(cur, movie_id, movie)
    counts["inserted"]["movie_sources"] += 1
    _insert_directors(cur, movie_id, movie)
    counts["inserted"]["directors"] += len(movie.directors)
    counts["inserted"]["movie_directors"] += len(movie.directors)
    _insert_genres(cur, movie_id, movie, genre_cache, inserted_genres, reused_genres)
    counts["inserted"]["movie_genres"] += len(movie.genres)
    for review in movie.comments:
        existing = _review_row(cur, review.source_id)
        if existing is not None:
            raise ConflictError(
                f"新电影 {movie.douban_id} 的外部短评 {review.source_id} "
                "已存在于数据库，不能重复建立"
            )
        _insert_review(cur, movie_id, review)
        counts["inserted"]["reviews"] += 1
    return movie_id


def _reuse_movie(cur, movie, row, counts, reused_genres):
    movie_id = row[0]
    differences = _verify_movie_fields(movie, row)
    if differences:
        raise ConflictError(
            f"电影来源 {movie.douban_id} 与数据库已有记录冲突：" + "；".join(differences)
        )
    counts["reused"]["movies"] += 1
    counts["reused"]["movie_sources"] += 1
    _check_directors(cur, movie_id, movie)
    counts["reused"]["directors"] += len(movie.directors)
    counts["reused"]["movie_directors"] += len(movie.directors)
    names = _check_genre_set(cur, movie_id, movie)
    counts["reused"]["movie_genres"] += len(names)
    # 记录本批中复用的唯一类型名；同一名字被多部电影使用时只计一次。
    reused_genres.update(names)
    for review in movie.comments:
        _check_existing_review(_review_row(cur, review.source_id), movie_id, review)
        counts["reused"]["reviews"] += 1
    return movie_id


def verify_batch(cur, batch):
    """在当前连接中逐片、逐字段、逐条短评核对；任何不一致都抛错。"""
    for movie in batch.movies:
        row = _movie_row(cur, movie.douban_id)
        if row is None:
            raise VerificationError(f"缺少电影来源 {movie.douban_id}")
        differences = _verify_movie_fields(movie, row)
        if differences:
            raise VerificationError(
                f"电影 {movie.douban_id} 字段核验失败：" + "；".join(differences)
            )
        movie_id = row[0]
        _check_directors(cur, movie_id, movie)
        actual_genres = _genre_names(cur, movie_id)
        if actual_genres != sorted(movie.genres):
            raise VerificationError(f"电影 {movie.douban_id} 类型集合核验失败")
        for review in movie.comments:
            _check_existing_review(_review_row(cur, review.source_id), movie_id, review)
    return {
        "movies": len(batch.movies),
        "sources": len(batch.movies),
        "directors": sum(len(m.directors) for m in batch.movies),
        "genres": len({g for m in batch.movies for g in m.genres}),
        "movie_genres": sum(len(m.genres) for m in batch.movies),
        "reviews": sum(len(m.comments) for m in batch.movies),
    }


def table_counts(cur, tables):
    result = {}
    for table in tables:
        if table not in ALL_TABLES:
            raise VerificationError(f"不允许统计表 {table}")
        cur.execute("SELECT count(*) FROM " + table)
        result[table] = cur.fetchone()[0]
    return result


def import_batch(conn, batch):
    """在单一事务中串行导入；任何一步失败都回滚。连接必须空闲。"""
    if conn.autocommit:
        raise DatabaseFailure("导入连接必须关闭 autocommit")
    if conn.get_transaction_status() != TRANSACTION_STATUS_IDLE:
        raise DatabaseFailure("导入连接必须处于空闲事务状态，不能带入未提交事务")

    counts = {
        "inserted": {table: 0 for table in TABLES},
        "reused": {table: 0 for table in TABLES},
    }
    started = time.perf_counter()
    with conn:
        with conn.cursor() as cur:
            # 同一事务级锁让并发导入排队；后到的连接在获得锁后看到已提交数据。
            cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", (LOCK_CLASS, LOCK_KEY))
            genre_cache = {}
            inserted_genres, reused_genres = set(), set()
            for movie in batch.movies:
                row = _movie_row(cur, movie.douban_id)
                if row is None:
                    _new_movie(cur, movie, counts, genre_cache,
                               inserted_genres, reused_genres)
                else:
                    _reuse_movie(cur, movie, row, counts, reused_genres)
            counts["inserted"]["genres"] = len(inserted_genres)
            counts["reused"]["genres"] = len(reused_genres)

            verified = verify_batch(cur, batch)
            counts["table_counts"] = table_counts(cur, TABLES)
            cur.execute("SELECT pg_backend_pid(), current_database(), current_user")
            pid, database, user = cur.fetchone()
    counts.update(
        {
            "batch": verified,
            "source_sha256": batch.movies_sha256,
            "rejected_records": batch.rejected_count,
            "database": database,
            "user": user,
            "pid": pid,
            "seconds": round(time.perf_counter() - started, 3),
        }
    )
    return counts


def verify_only(batch, conn=None):
    """只读核对正式库中的所有 14 张表与导入字段，不执行写入。"""
    own = conn is None
    if own:
        conn = connect("app")
    try:
        if conn.autocommit or conn.get_transaction_status() != TRANSACTION_STATUS_IDLE:
            raise DatabaseFailure("核对连接必须空闲且关闭 autocommit")
        with read_snapshot(conn) as cur:
            verified = verify_batch(cur, batch)
            counts = table_counts(cur, ALL_TABLES)
            cur.execute("SELECT current_database(), current_user, pg_backend_pid()")
            database, user, pid = cur.fetchone()
        return {
            "batch": verified,
            "source_sha256": batch.movies_sha256,
            "tables": counts,
            "read_only": True,
            "database": database,
            "user": user,
            "pid": pid,
        }
    finally:
        if own:
            conn.close()


def _print_result(result, as_json):
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return
    print(f"数据库：{result.get('database')}　身份：{result.get('user')}")
    print(f"正式清洗文件 SHA-256：{result['source_sha256']}")
    if "inserted" in result:
        print("本批输入：", result["batch"])
        print("本次写入：", {k: v for k, v in result["inserted"].items()})
        print("本次复用：", {k: v for k, v in result["reused"].items()})
        print("当前表计数：", result["table_counts"])
        print(f"导入与核验通过，用时 {result['seconds']} 秒。")
    else:
        print("批次逐字段核验通过：", result["batch"])
        print("全部 14 张表计数：", result["tables"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verify-only", action="store_true",
        help="不写入，仅用业务角色核对正式库数据和 14 张表计数",
    )
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    try:
        batch = load_source(expected_sha256=FORMAL_MOVIES_SHA256)
        if args.verify_only:
            result = verify_only(batch)
        else:
            conn = connect("import")
            try:
                result = import_batch(conn, batch)
            finally:
                conn.close()
    except SourceError as exc:
        print(f"导入已拒绝（清洗文件或质量报告有问题）：{exc}", file=sys.stderr)
        return 2
    except ConflictError as exc:
        print(f"导入已回滚（已有数据与输入冲突）：{exc}", file=sys.stderr)
        return 3
    except (VerificationError, DatabaseFailure) as exc:
        print(f"导入或核验失败，事务未提交：{exc}", file=sys.stderr)
        return 4
    except psycopg2.Error as exc:
        detail = getattr(exc, "diag", None)
        primary = getattr(detail, "message_primary", None) if detail else None
        code = getattr(exc, "pgcode", None)
        print(f"数据库操作失败，事务已回滚：{code} {primary or exc}", file=sys.stderr)
        return 4
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"运行环境或配置失败：{exc}", file=sys.stderr)
        return 4

    _print_result(result, args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
