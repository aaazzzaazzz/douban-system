"""公开的电影目录和短评。所有身份获得相同的只读数据。"""
from datetime import datetime
from typing import Annotated, Generic, Literal, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel

from app.db import connection
from app.schemas import MovieScores, RatingStats
from app.services import movies
from scripts.db_config import read_snapshot

router = APIRouter(prefix="/api", tags=["电影浏览与检索"])
MovieID = Annotated[int, Path(ge=1, le=2147483647, description="本地电影 ID，来自列表 movie_id")]
PageNumber = Annotated[int, Query(ge=1, le=2147483647, description="从 1 开始")]
PageSize = Annotated[int, Query(ge=1, le=100, description="每页条数，最多 100")]
T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int
    page_size: int
    total_pages: int


class Genre(BaseModel):
    genre_id: int
    name: str
    movie_count: int


class Movie(MovieScores):
    douban_id: str | None
    title: str
    original_title: str | None
    release_year: int
    directors: list[str]
    genres: list[str]


class RankedMovie(Movie):
    rank: int


class Detail(Movie):
    raw_title: str
    summary: str
    source_url: str | None
    review_count: int
    reviews_url: str


class Review(BaseModel):
    review_id: int
    author_id: int | None
    movie_id: int
    origin: Literal["local", "douban"]
    source_id: str | None
    body: str
    nickname: str | None
    published_at: datetime | None
    like_count: int


def catalogue_cursor(request: Request):
    with connection(request.app.state.connection_factory) as conn, read_snapshot(conn) as cur:
        yield cur


def found(value):
    if value is None:
        raise HTTPException(status_code=404, detail="电影不存在")
    return value


@router.get("/movies", response_model=Page[Movie], summary="浏览、搜索和按类型筛选电影")
def browse(
    q: str | None = Query(None, max_length=200, pattern=r"^[^\x00]*$",
                          description="片名片段，忽略英文大小写。示例：星际"),
    genre: str | None = Query(None, max_length=100, pattern=r"^[^\x00]*$",
                              description="完整类型名，例如科幻。与 q 同时使用时两个条件都要满足"),
    page: PageNumber = 1, page_size: PageSize = 10, cur=Depends(catalogue_cursor),
):
    return movies.list_movies(cur, q, genre, page, page_size)


@router.get("/genres", response_model=list[Genre], summary="全部电影类型与各类电影数")
def genres(cur=Depends(catalogue_cursor)):
    return movies.list_genres(cur)


@router.get("/movies/top-rated", response_model=Page[RankedMovie], summary="站内高分榜")
def top_rated(page: PageNumber = 1, page_size: PageSize = 10, cur=Depends(catalogue_cursor)):
    """仅收录有站内投票的电影。按未舍入均分降序、人数降序、电影 ID 升序排列。"""
    return movies.top_rated(cur, page, page_size)


@router.get("/movies/{movie_id}", response_model=Detail, summary="电影详情及全部短评入口")
def detail(movie_id: MovieID, cur=Depends(catalogue_cursor)):
    return found(movies.get_movie(cur, movie_id))


@router.get("/movies/{movie_id}/reviews", response_model=Page[Review], summary="分页查看全部短评")
def reviews(movie_id: MovieID, page: PageNumber = 1, page_size: PageSize = 10,
            cur=Depends(catalogue_cursor)):
    return found(movies.list_reviews(cur, movie_id, page, page_size))


@router.get("/movies/{movie_id}/rating-stats", response_model=RatingStats,
            summary="站内平均分、投票人数与各星级人数")
def rating_stats(movie_id: MovieID, cur=Depends(catalogue_cursor)):
    return found(movies.get_rating_stats(cur, movie_id))
