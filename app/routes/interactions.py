"""登录用户的电影状态、评分和短评。每个写请求只操作一种资源。"""
from datetime import datetime
from typing import Annotated, Literal
from unicodedata import category

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from psycopg2.errors import ForeignKeyViolation
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.auth import CurrentUser, get_current_user, require_csrf, user_write
from app.db import connection
from app.routes.movies import MovieID
from app.services import interactions as actions
from scripts.db_config import read_snapshot

router = APIRouter(prefix="/api", tags=["我的观看状态、评分与短评"])
Writer = Annotated[CurrentUser, Depends(require_csrf)]
ReviewID = Annotated[int, Path(ge=1, le=2147483647, description="本地 review_id")]
Status = Literal["want", "watching", "watched"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StatusInput(Input):
    status: Status = Field(description="want 想看，watching 在看，watched 看过")


class RatingInput(Input):
    stars: int = Field(strict=True, ge=1, le=5, description="仅接受 1 至 5 的 JSON 整数")


class ReviewInput(Input):
    body: str

    @field_validator("body")
    @classmethod
    def visible_text(cls, body):
        if not any(not c.isspace() and category(c) not in {"Cf", "Cc"} for c in body):
            raise ValueError("短评需要可见正文")
        if any(category(c) == "Cc" and c not in "\r\n\t" for c in body):
            raise ValueError("短评含无效控制字符")
        return body


class StatusOut(StatusInput):
    movie_id: int
    updated_at: datetime


class RatingOut(BaseModel):
    movie_id: int
    stars: int
    created_at: datetime
    updated_at: datetime


class ReviewOut(BaseModel):
    movie_id: int
    review_id: int
    body: str
    published_at: datetime
    updated_at: datetime


class MyMovie(BaseModel):
    movie_id: int
    status: Status | None
    stars: int | None
    review_ids: list[int]


def write(request, user, operation, *args):
    """提交先于成功响应。校验会话版本并持有行共享锁，避免跟退出登录交错。"""
    try:
        with user_write(request, user) as cur:
            result = operation(cur, user.user_id, *args)
            if result is None:
                raise HTTPException(404, "未找到对应的个人记录")
            return result
    except actions.RatingExists:
        raise HTTPException(409, "已评过分，请使用 PATCH 修改原评分") from None
    except actions.NotOwned:
        raise HTTPException(403, "只能操作本人发表的本地短评") from None
    except ForeignKeyViolation as exc:
        if exc.diag.constraint_name in {"movie_statuses_movie_id_fkey", "ratings_movie_id_fkey",
                                        "reviews_movie_id_fkey"}:
            raise HTTPException(404, "电影不存在") from None
        raise


@router.get("/me/movies/{movie_id}", response_model=MyMovie, summary="查看我在该电影下的互动")
def mine(request: Request, movie_id: MovieID, user: CurrentUser = Depends(get_current_user)):
    with connection(request.app.state.connection_factory) as conn, read_snapshot(conn):
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            row = actions.my_movie(cur, user.user_id, movie_id)
            if row is None:
                raise HTTPException(404, "电影不存在")
            return row


@router.put("/movies/{movie_id}/status", response_model=StatusOut, summary="设置或切换观看状态")
def set_status(request: Request, movie_id: MovieID, payload: StatusInput, user: Writer):
    return write(request, user, actions.set_status, movie_id, payload.status)


@router.delete("/movies/{movie_id}/status", status_code=204, summary="清除自己的观看状态")
def clear_status(request: Request, movie_id: MovieID, user: Writer):
    write(request, user, actions.clear_status, movie_id)
    return Response(status_code=204)


@router.post("/movies/{movie_id}/rating", response_model=RatingOut, status_code=201,
             summary="首次评分，重复提交返回 409")
def add_rating(request: Request, movie_id: MovieID, payload: RatingInput, user: Writer):
    return write(request, user, actions.add_rating, movie_id, payload.stars)


@router.patch("/movies/{movie_id}/rating", response_model=RatingOut, summary="修改自己的已有评分")
def change_rating(request: Request, movie_id: MovieID, payload: RatingInput, user: Writer):
    return write(request, user, actions.change_rating, movie_id, payload.stars)


@router.delete("/movies/{movie_id}/rating", status_code=204, summary="撤销自己的评分")
def remove_rating(request: Request, movie_id: MovieID, user: Writer):
    write(request, user, actions.remove_rating, movie_id)
    return Response(status_code=204)


@router.post("/movies/{movie_id}/reviews", response_model=ReviewOut, status_code=201,
             summary="发表独立短评，允许对同一部电影多次发表")
def add_review(request: Request, movie_id: MovieID, payload: ReviewInput, user: Writer):
    return write(request, user, actions.add_review, movie_id, payload.body)


@router.patch("/reviews/{review_id}", response_model=ReviewOut, summary="修改自己的短评正文")
def change_review(request: Request, review_id: ReviewID, payload: ReviewInput, user: Writer):
    return write(request, user, actions.change_review, review_id, payload.body)


@router.delete("/reviews/{review_id}", status_code=204, summary="删除自己的短评")
def remove_review(request: Request, review_id: ReviewID, user: Writer):
    write(request, user, actions.remove_review, review_id)
    return Response(status_code=204)
