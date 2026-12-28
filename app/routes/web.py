"""中文网页。读请求复用服务层，写请求见 web_forms。"""
from functools import lru_cache
from pathlib import Path
import re
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from psycopg2.extras import RealDictCursor

from app.auth import get_current_user
from app.db import connection
from app.routes.movies import MovieID, PageNumber, catalogue_cursor
from app.routes.lists import ListID
from app.routes.social import TargetID
from app.routes.web_forms import router as forms
from app.security import derive_csrf_token
from app.services import interactions, lists, movies, records, social

APP = Path(__file__).resolve().parents[1]
STATIC = APP / "static"
OFFLINE = APP.parent / "data/raw/offline"
router = APIRouter(include_in_schema=False, default_response_class=HTMLResponse)
router.include_router(forms)
templates = Jinja2Templates(directory=str(APP / "templates"))


@lru_cache(maxsize=128)
def poster_file(douban_id):
    """仅允许已保存页面主图的数字文件名，绝不挂载原始目录。"""
    if not re.fullmatch(r"[0-9]{1,18}", str(douban_id)):
        return None
    page = OFFLINE / f"{douban_id}.html"
    if not page.is_file() or page.resolve().parent != OFFLINE.resolve():
        return None
    doc = page.read_text(encoding="utf8", errors="ignore")
    match = re.search(r'<img\b(?=[^>]*\brel="v:image")[^>]*\bsrc="\./' +
                      str(douban_id) + r'_files/(p[0-9]+\.webp)"', doc)
    if match:
        file = OFFLINE / f"{douban_id}_files" / match[1]
        if file.is_file() and file.resolve().is_relative_to(OFFLINE.resolve()):
            return file
    return None


@router.get("/posters/{douban_id}")
def cover(douban_id: str):
    path = poster_file(douban_id)
    if path is None:
        raise HTTPException(404, "没有本地海报")
    return FileResponse(path, media_type="image/webp")


templates.env.globals.update(poster_file=poster_file, urlencode=urlencode,
                             statuses={"want":"想看", "watching":"在看", "watched":"看过"})
templates.env.filters["localtime"] = lambda d: d.astimezone().strftime("%Y-%m-%d %H:%M")
# 仅给紧凑海报卡选取中文展示名，详情和查询保留完整标题。
templates.env.filters["compact"] = lambda t: re.sub(
    r"(?<=[\u3400-\u9fff])\s+(?=[A-Za-z]|[^\s]*[\u3040-\u30ff]).*$", "", t)


def visitor(request: Request):
    if request.session.get("user_id") is not None:
        try:
            return get_current_user(request)
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
    return None


def render(request, user, template, title, *, status=200, **context):
    token = (derive_csrf_token(request.app.state.settings.session_secret, user.user_id,
                               user.session_version) if user else "")
    here = request.url.path + (("?" + request.url.query) if request.url.query else "")
    return templates.TemplateResponse(template + ".html", dict(
        request=request, user=user, title=title, csrf=token, here=here,
        flash=request.session.pop("notice", None), demo="临时演示" in request.app.title,
        **context), status_code=status, headers={"Cache-Control":"no-store",
        "Content-Security-Policy":"default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"})


def missing(request, user, message):
    return render(request, user, "message", message, status=404)


def signin(request):
    return RedirectResponse("/login?" + urlencode({"next": request.url.path}), 303)


@router.get("/")
def home(request: Request, q: str = "", genre: str = "", page: PageNumber = 1,
         user=Depends(visitor), cur=Depends(catalogue_cursor)):
    if len(q)>200 or len(genre)>100 or "\x00" in q+genre:
        return render(request, user, "message", "搜索条件过长或含无效字符", status=422)
    result = movies.list_movies(cur, q, genre, page, 10)
    return render(request, user, "catalog", "发现电影", result=result, genres=movies.list_genres(cur),
                  q=q, genre=genre, params={"q":q,"genre":genre})


@router.get("/ranking")
def ranking(request: Request, page: PageNumber = 1, user=Depends(visitor), cur=Depends(catalogue_cursor)):
    return render(request, user, "catalog", "高分榜", result=movies.top_rated(cur,page,10), ranked=True)


@router.get("/movies/{movie_id}")
def detail(request: Request, movie_id: MovieID, page: PageNumber = 1,
           user=Depends(visitor), cur=Depends(catalogue_cursor)):
    movie = movies.get_movie(cur, movie_id)
    if not movie:
        return missing(request,user,"电影不存在")
    reviews = movies.list_reviews(cur,movie_id,page,20)
    mine, choices, liked = None, [], set()
    if user:
        with cur.connection.cursor(cursor_factory=RealDictCursor) as reader:
            mine = interactions.my_movie(reader,user.user_id,movie_id)
        cur.execute("""SELECT list_id,name FROM movie_lists WHERE owner_id=%s
                       ORDER BY created_at DESC,list_id DESC""",(user.user_id,))
        choices = cur.fetchall()
        cur.execute("""SELECT review_id FROM review_likes
                       WHERE user_id=%s AND review_id=ANY(%s)""",
                    (user.user_id,[r["review_id"] for r in reviews["items"]]))
        liked = {r[0] for r in cur.fetchall()}
    return render(request,user,"movie",movie["title"],m=movie,mine=mine,
                  choices=choices,liked=liked,result=reviews)


@router.get("/register")
@router.get("/login")
def account(request: Request, user=Depends(visitor)):
    if user:
        return RedirectResponse("/me",303)
    register = request.url.path == "/register"
    return render(request,user,"account","注册" if register else "登录",register=register,
                  destination=request.query_params.get("next","/"))


@router.get("/me")
def personal(request: Request, user=Depends(visitor)):
    if not user:
        return signin(request)
    with connection(request.app.state.connection_factory) as conn:
        data = records.get_personal_records(conn,user.user_id)
    return render(request,user,"personal","我的记录",data=data)


@router.get("/lists")
def all_lists(request: Request, page: PageNumber = 1, user=Depends(visitor), cur=Depends(catalogue_cursor)):
    return render(request,user,"lists","公开片单",result=lists.browse(cur,None,page,16))


@router.get("/lists/{list_id}")
def list_detail(request: Request, list_id: ListID, user=Depends(visitor), cur=Depends(catalogue_cursor)):
    item = lists.detail(cur,list_id)
    if not item:
        return missing(request,user,"片单不存在或已删除")
    owner = user and user.user_id == item["owner_id"]
    choices = []
    if owner:
        cur.execute("""SELECT movie_id,title FROM movies ORDER BY movie_id""")
        choices = cur.fetchall()
    return render(request,user,"list",item["name"],item=item,owner=owner,choices=choices)


@router.get("/people/{target_id}")
def profile(request: Request, target_id: TargetID, page: PageNumber = 1,
            user=Depends(visitor), cur=Depends(catalogue_cursor)):
    cur.execute("""SELECT nickname, EXISTS(SELECT 1 FROM follows WHERE follower_id=%s
                   AND followed_id=u.user_id) FROM users u WHERE user_id=%s""",
                (user.user_id if user else None,target_id))
    row = cur.fetchone()
    if not row:
        return missing(request,user,"没有找到该影友")
    return render(request,user,"lists",row[0],profile_id=target_id,following=row[1],
                  result=lists.browse(cur,target_id,page,16))


@router.get("/people")
@router.get("/following")
@router.get("/followers")
@router.get("/feed")
def community(request: Request, page: PageNumber = 1, user=Depends(visitor), cur=Depends(catalogue_cursor)):
    path = request.url.path
    if path != "/people" and not user:
        return signin(request)
    titles = {"/people":"发现影友","/following":"我的关注","/followers":"我的粉丝","/feed":"关注动态"}
    size = 20
    if path == "/people":
        cur.execute("SELECT count(*) FROM users")
        total = cur.fetchone()[0]
        cur.execute("SELECT user_id,nickname FROM users ORDER BY user_id DESC LIMIT %s OFFSET %s",
                    (size,(page-1)*size))
        data = movies._page(movies._rows(cur),total,page,size)
    elif path == "/feed":
        data = social.feed(cur,user.user_id,page,size)
    else:
        data = social.people(cur,user.user_id,page,size,followers=path=="/followers")
    following = set()
    if user and path != "/feed":
        cur.execute("SELECT followed_id FROM follows WHERE follower_id=%s AND followed_id=ANY(%s)",
                    (user.user_id,[p["user_id"] for p in data["items"]]))
        following = {row[0] for row in cur.fetchall()}
    return render(request,user,"community",titles[path],result=data,following=following)
