"""账号、个人记录与共享电影统计模型。"""
from datetime import datetime
import unicodedata

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator


def _has_whitespace_or_control(value: str) -> bool:
    return any(
        ch.isspace() or unicodedata.category(ch).startswith("C")
        for ch in value
    )


def _has_control(value: str) -> bool:
    return any(unicodedata.category(ch).startswith("C") for ch in value)


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=128)
    nickname: str = Field(min_length=1, max_length=50)

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        if _has_whitespace_or_control(value):
            raise ValueError("用户名不能包含空白或控制字符")
        return value

    @field_validator("nickname")
    @classmethod
    def validate_nickname(cls, value: str) -> str:
        if not value.strip() or _has_control(value):
            raise ValueError("昵称不能为空白或包含控制字符")
        return value


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    user_id: int
    username: str
    nickname: str
    registered_at: datetime


class LoginResponse(BaseModel):
    user: UserOut
    csrf_token: str


class CsrfResponse(BaseModel):
    csrf_token: str


class RatingStats(BaseModel):
    movie_id: int
    average_rating: float | None = Field(description="站内 1–5 星，null 表示暂无评分")
    rating_count: int
    star_1: int
    star_2: int
    star_3: int
    star_4: int
    star_5: int


class MovieScores(RatingStats):
    douban_rating: float | None = Field(description="来源初始评分，不参与站内统计和排名")
    rating_scale: int | None


class StatusRecord(MovieScores):
    title: str
    release_year: int
    status: str
    updated_at: datetime


class RatingRecord(MovieScores):
    title: str
    release_year: int
    stars: int
    created_at: datetime
    updated_at: datetime


class ReviewRecord(MovieScores):
    review_id: int
    like_count: int
    title: str
    release_year: int
    body: str
    published_at: datetime
    updated_at: datetime


class ListItemRecord(MovieScores):
    title: str
    release_year: int
    recommendation: str | None
    added_at: datetime


class ListHeader(BaseModel):
    list_id: int
    name: str
    description: str
    created_at: datetime

    @computed_field
    @property
    def detail_url(self) -> str:
        return f"/api/lists/{self.list_id}"


class MovieListRecord(ListHeader):
    items: list[ListItemRecord]


class RecordsResponse(BaseModel):
    statuses: list[StatusRecord]
    ratings: list[RatingRecord]
    reviews: list[ReviewRecord]
    lists: list[MovieListRecord]
