"""公开片单浏览及创建者专属的片单维护接口。"""
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated
from unicodedata import category

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from psycopg2.errors import ForeignKeyViolation
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.auth import CurrentUser, get_current_user, require_csrf, user_write
from app.routes.movies import MovieID, Page, PageNumber, PageSize, catalogue_cursor
from app.schemas import ListHeader, ListItemRecord
from app.services import lists

router = APIRouter(prefix="/api", tags=["片单与推荐语"])
ListID = Annotated[int, Path(ge=1, le=2147483647)]
Writer = Annotated[CurrentUser, Depends(require_csrf)]


class TextInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("name", "description", "recommendation", check_fields=False)
    @classmethod
    def valid_text(cls, value, info):
        if value is None:
            return None
        if any(category(ch) == "Cc" and ch not in "\r\n\t" for ch in value):
            raise ValueError("文本含无效控制字符")
        if info.field_name != "description" and not any(
            not ch.isspace() and category(ch) not in {"Cf", "Cc"} for ch in value
        ):
            raise ValueError("片单名或推荐语不能全为空白")
        return value


class NewList(TextInput):
    name: str
    description: str = ""


class Recommendation(TextInput):
    recommendation: str | None = Field(description="传 null 清除推荐语")


class NewItem(TextInput):
    movie_id: int = Field(strict=True, ge=1, le=2147483647)
    recommendation: str | None = None


class ItemOut(BaseModel):
    list_id: int
    movie_id: int
    recommendation: str | None
    added_at: datetime


class Overview(ListHeader):
    owner_id: int
    owner_nickname: str
    item_count: int


class Detail(Overview):
    items: list[ListItemRecord]


@contextmanager
def owned(request, user, list_id):
    with user_write(request, user) as cur:
        owner = lists.lock_owner(cur, list_id)
        if owner is None:
            raise HTTPException(404, "片单不存在")
        if owner != user.user_id:
            raise HTTPException(403, "只能修改本人创建的片单")
        yield cur


@router.get("/lists", response_model=Page[Overview], summary="查看全部或指定用户的片单")
def browse(owner_id: int | None = Query(None, ge=1, le=2147483647),
           page: PageNumber = 1, page_size: PageSize = 10, cur=Depends(catalogue_cursor)):
    return lists.browse(cur, owner_id, page, page_size)


@router.get("/me/lists", response_model=Page[Overview], summary="我创建的片单")
def mine(user: CurrentUser = Depends(get_current_user), page: PageNumber = 1,
         page_size: PageSize = 10, cur=Depends(catalogue_cursor)):
    return lists.browse(cur, user.user_id, page, page_size)


@router.get("/lists/{list_id}", response_model=Detail, summary="片单详情及每部电影的推荐语")
def detail(list_id: ListID, cur=Depends(catalogue_cursor)):
    result = lists.detail(cur, list_id)
    if result is None:
        raise HTTPException(404, "片单不存在")
    return result


@router.post("/lists", response_model=Overview, status_code=201, summary="创建公开片单")
def create(request: Request, user: Writer, data: NewList):
    with user_write(request, user) as cur:
        return lists.create(cur, user.user_id, data.name, data.description)


@router.post("/lists/{list_id}/items", response_model=ItemOut, status_code=201,
             summary="加入一部电影，重复添加返回 409 并保留原推荐语")
def add(request: Request, user: Writer, list_id: ListID, data: NewItem):
    try:
        with owned(request, user, list_id) as cur:
            result = lists.add(cur, list_id, data.movie_id, data.recommendation)
            if result is None:
                raise HTTPException(409, "电影已在片单中，修改推荐语请使用 PATCH")
            return result
    except ForeignKeyViolation as exc:
        if exc.diag.constraint_name == "movie_list_items_movie_id_fkey":
            raise HTTPException(404, "电影不存在") from None
        raise


@router.patch("/lists/{list_id}/items/{movie_id}", response_model=ItemOut,
              summary="填写、修改或清除推荐语")
def recommend(request: Request, user: Writer, list_id: ListID, movie_id: MovieID,
              data: Recommendation):
    with owned(request, user, list_id) as cur:
        result = lists.recommend(cur, list_id, movie_id, data.recommendation)
        if result is None:
            raise HTTPException(404, "片单未收录该电影")
        return result


@router.delete("/lists/{list_id}/items/{movie_id}", status_code=204, summary="移除一部电影")
def remove(request: Request, user: Writer, list_id: ListID, movie_id: MovieID):
    with owned(request, user, list_id) as cur:
        if not lists.remove(cur, list_id, movie_id):
            raise HTTPException(404, "片单未收录该电影")
    return Response(status_code=204)


@router.delete("/lists/{list_id}", status_code=204, summary="删除片单及其全部明细")
def delete(request: Request, user: Writer, list_id: ListID):
    with owned(request, user, list_id) as cur:
        lists.delete(cur, list_id)
    return Response(status_code=204)
