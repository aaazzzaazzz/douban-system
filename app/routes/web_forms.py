"""普通表单适配层。复用 JSON 路由的身份、验证、权限与写事务。"""
import re
from urllib.parse import parse_qsl, urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError

from app.auth import get_current_user, require_csrf
from app.routes import auth, interactions, lists, social
from app.schemas import LoginRequest, RegisterRequest

router = APIRouter(include_in_schema=False)


async def fields(request: Request):
    if request.headers.get("origin", str(request.base_url).rstrip("/")) != str(request.base_url).rstrip("/"):
        raise HTTPException(403,"请在本站页面提交表单")
    if request.headers.get("content-type","").split(";")[0] != "application/x-www-form-urlencoded":
        raise HTTPException(415,"需要普通网页表单")
    try:
        return dict(parse_qsl((await request.body()).decode(), keep_blank_values=True,
                              max_num_fields=16, errors="strict"))
    except ValueError:
        raise HTTPException(422,"表单格式错误") from None


def destination(value):
    if re.fullmatch(r"/(?:movies/[0-9]+|lists(?:/[0-9]+)?|people(?:/[0-9]+)?|me|following|"
                    r"followers|feed|ranking)?(?:\?[a-zA-Z0-9%&=+_.~-]*)?(?:#[a-z0-9-]+)?",value):
        return value
    return "/"


def number(value):
    if not re.fullmatch("[1-9][0-9]{0,9}", value) or int(value)>2147483647:
        raise HTTPException(422,"请选择有效的条目或星级")
    return int(value)


def submit(request, action, data, back):
    if action == "register":
        auth.register(RegisterRequest(username=data["username"],password=data["password"],
                                      nickname=data["nickname"]),request)
        return "/login?"+urlencode({"next":back}), "注册成功，请登录"
    if action == "login":
        auth.login(LoginRequest(username=data["username"],password=data["password"]),request)
        return back,"登录成功"

    user = require_csrf(request,get_current_user(request),data.get("csrf"))
    if action == "logout":
        auth.logout(request,user)
        return "/","已退出登录"
    if action == "new-list":
        row = lists.create(request,user,lists.NewList(name=data["name"],description=data["description"]))
        return f"/lists/{row['list_id']}","片单已创建"
    if action in {"delete-list","collect","remove","recommend"}:
        lid = number(data["list_id"])
        if action == "delete-list":
            lists.delete(request,user,lid)
            return "/lists","片单已删除"
        mid = number(data["movie_id"])
        note = data.get("recommendation") or None
        if action == "collect":
            lists.add(request,user,lid,lists.NewItem(movie_id=mid,recommendation=note))
            return back,"已加入片单"
        if action == "recommend":
            lists.recommend(request,user,lid,mid,lists.Recommendation(recommendation=note))
            return back,"推荐语已更新"
        lists.remove(request,user,lid,mid)
        return back,"已移出片单"
    if action in {"follow","unfollow"}:
        target = number(data["target_id"])
        if action == "follow":
            social.follow(request,target,user)
            return back,"关注成功"
        social.unfollow(request,target,user)
        return back,"已取消关注"
    if action in {"like","unlike","edit-review","delete-review"}:
        rid = number(data["review_id"])
        if action == "edit-review":
            interactions.change_review(request,rid,interactions.ReviewInput(body=data["body"]),user)
            return back,"短评已更新"
        if action == "delete-review":
            interactions.remove_review(request,rid,user)
            return back,"短评已删除"
        social.change_like(request,user,rid,action=="like")
        return back,"已标记有用" if action=="like" else "已取消有用"

    mid = number(data["movie_id"])
    if action == "status":
        interactions.set_status(request,mid,interactions.StatusInput(status=data["status"]),user)
        return back,"观看状态已更新"
    if action == "clear-status":
        interactions.clear_status(request,mid,user)
        return back,"已清除观看状态"
    if action in {"rate","rerate"}:
        rating = interactions.RatingInput(stars=number(data["stars"]))
        handler = interactions.add_rating if action=="rate" else interactions.change_rating
        handler(request,mid,rating,user)
        return back,"评分已保存"
    if action == "unrate":
        interactions.remove_rating(request,mid,user)
        return back,"已撤销评分"
    if action == "review":
        interactions.add_review(request,mid,interactions.ReviewInput(body=data["body"]),user)
        return f"/movies/{mid}#reviews","短评已发表"
    raise HTTPException(404,"没有此操作")


@router.post("/actions/{action}")
def process(request: Request, action: str, data=Depends(fields)):
    back = destination(data.get("next","/"))
    failed = True
    try:
        back, message = submit(request,action,data,back)
        failed = False
    except HTTPException as exc:
        message = exc.detail
        if exc.status_code==409 and action=="collect":
            message = "这部电影已在片单中，可在片单详情修改推荐语"
        if exc.status_code==401 and action!="login":
            return RedirectResponse("/login?"+urlencode({"next":back}),303)
    except (ValidationError,KeyError):
        message = {"register":"请检查用户名、昵称和密码的长度及空白字符",
                   "login":"请填写正确的用户名和密码","review":"短评需要可见正文",
                   "edit-review":"短评需要可见正文","new-list":"请填写有效的片单名"}.get(
                       action,"请检查输入，不能只填空白字符")
    if failed and action in {"login","register"}:
        back = "/"+action+"?"+urlencode({"next":back})
    request.session["notice"] = {"error":failed,"message":message}
    return RedirectResponse(back,303)
