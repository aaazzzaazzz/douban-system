"""当前用户的有用标记、关注关系和动态。"""
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from psycopg2.errors import ForeignKeyViolation
from psycopg2.extras import RealDictCursor
from pydantic import BaseModel

from app.auth import CurrentUser, get_current_user, require_csrf, user_write
from app.routes.interactions import ReviewID
from app.routes.movies import Page, PageNumber, PageSize, catalogue_cursor
from app.services import social

router = APIRouter(prefix="/api/me", tags=["短评有用、关注与动态"])
Member = Annotated[CurrentUser, Depends(get_current_user)]
Writer = Annotated[CurrentUser, Depends(require_csrf)]
TargetID = Annotated[int, Path(ge=1, le=2147483647, description="被关注用户的本地编号")]


class LikeState(BaseModel):
    review_id: int
    liked: bool
    like_count: int


class Follow(BaseModel):
    follower_id: int
    followed_id: int
    created_at: datetime


class Person(BaseModel):
    user_id: int
    nickname: str
    followed_at: datetime


class Event(BaseModel):
    actor_id: int
    nickname: str
    movie_id: int
    title: str
    kind: Literal["rating", "review"]
    published_at: datetime
    stars: int | None
    review_id: int | None
    body: str | None
    like_count: int | None


def found(result):
    if result is None:
        raise HTTPException(404, "短评不存在")
    return result


@router.get("/likes/{review_id}", response_model=LikeState, summary="查看我是否点赞及短评总赞数")
def like_state(review_id: ReviewID, user: Member, cur=Depends(catalogue_cursor)):
    with cur.connection.cursor(cursor_factory=RealDictCursor) as reader:
        return found(social.like_state(reader, user.user_id, review_id))


def change_like(request, user, review_id, liked):
    try:
        with user_write(request, user) as cur:
            return found(social.set_like(cur, user.user_id, review_id, liked))
    except social.LikeDenied as exc:
        raise HTTPException(403, str(exc)) from None


@router.put("/likes/{review_id}", response_model=LikeState, summary="标记他人本地短评有用，重复不累加")
def like(request: Request, review_id: ReviewID, user: Writer):
    return change_like(request, user, review_id, True)


@router.delete("/likes/{review_id}", response_model=LikeState, summary="取消我对短评的有用标记")
def unlike(request: Request, review_id: ReviewID, user: Writer):
    return change_like(request, user, review_id, False)


@router.post("/following/{target_id}", response_model=Follow, status_code=201,
             summary="关注其他用户，重复关注返回 409")
def follow(request: Request, target_id: TargetID, user: Writer):
    if target_id == user.user_id:
        raise HTTPException(422, "不能关注自己")
    try:
        with user_write(request, user) as cur:
            row = social.follow(cur, user.user_id, target_id)
            if row is None:
                raise HTTPException(409, "已关注该用户")
            return row
    except ForeignKeyViolation as exc:
        if exc.diag.constraint_name == "follows_followed_id_fkey":
            raise HTTPException(404, "用户不存在") from None
        raise


@router.delete("/following/{target_id}", status_code=204, summary="取消关注")
def unfollow(request: Request, target_id: TargetID, user: Writer):
    with user_write(request, user) as cur:
        if not social.unfollow(cur, user.user_id, target_id):
            raise HTTPException(404, "关注关系不存在")
    return Response(status_code=204)


@router.get("/following", response_model=Page[Person], summary="我关注的人")
def following(user: Member, page: PageNumber = 1, page_size: PageSize = 20,
              cur=Depends(catalogue_cursor)):
    return social.people(cur, user.user_id, page, page_size, followers=False)


@router.get("/followers", response_model=Page[Person], summary="关注我的人")
def followers(user: Member, page: PageNumber = 1, page_size: PageSize = 20,
              cur=Depends(catalogue_cursor)):
    return social.people(cur, user.user_id, page, page_size, followers=True)


@router.get("/feed", response_model=Page[Event], summary="当前关注用户最近发表的评分和短评")
def feed(user: Member, page: PageNumber = 1, page_size: PageSize = 20,
         cur=Depends(catalogue_cursor)):
    """以首次发表时间倒序，编辑不改变排序，撤分、删评和取关后刷新即消失。"""
    return social.feed(cur, user.user_id, page, page_size)
