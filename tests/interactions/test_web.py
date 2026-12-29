"""第 14 轮真实浏览器验收。复用 lab 临时 PostgreSQL，禁止指向开发库。"""
import os
from pathlib import Path
import secrets

import pytest


def click(page, text):
    page.get_by_text(text, exact=True).click()


def button(page, text):
    page.get_by_role("button", name=text, exact=True).click()


def displayed(page, text):
    assert text in page.locator("main").inner_text(), text


def signup(page, nickname):
    username = "member_" + secrets.token_hex(4)
    password = secrets.token_urlsafe(20)
    click(page, "注册")
    page.get_by_label("用户名").fill(username)
    page.get_by_label("昵称").fill(nickname)
    page.get_by_label("密码").fill(password)
    button(page, "注册")
    displayed(page,"注册成功")
    page.get_by_label("用户名").fill(username)
    page.get_by_label("密码").fill(password)
    button(page, "登录")
    displayed(page, "登录成功")


def movie(page):
    page.locator("header nav").get_by_text("电影", exact=True).click()
    page.get_by_label("片名", exact=True).fill("星际")
    button(page,"搜索")
    page.locator(".film").click()
    displayed(page, "星际穿越 Interstellar")


def test_two_browser_users(web_lab):
    lab = web_lab
    pw = pytest.importorskip("playwright.sync_api", reason="浏览器专项需要 Playwright")
    output = Path(os.environ["DOUBAN_SCREENSHOTS"]) if os.getenv("DOUBAN_SCREENSHOTS") else None
    if output:
        output.mkdir(parents=True,exist_ok=False)
    steps = lab.report["browser_steps"] = []
    failures = []

    def snap(page, name, actual):
        assert page.locator("button:visible").evaluate_all(
            "buttons => buttons.every(b => b.scrollWidth <= b.clientWidth + 1)")
        if output:
            page.screenshot(path=output/(name+".png"), full_page=True)
        steps.append(dict(name=name, path=page.url.removeprefix(lab.url), actual=actual))

    with pw.sync_playwright() as engine:
        browser = engine.chromium.launch(channel=os.getenv("DOUBAN_BROWSER","chrome"),headless=True)
        lab.report["browser"] = browser.version
        a,b = [browser.new_page(viewport={"width":1360,"height":930},locale="zh-CN") for _ in range(2)]
        for page in (a,b):
            page.set_default_timeout(4500)
            page.on("pageerror",lambda e: failures.append(str(e)))
            page.on("response",lambda r: failures.append(r.status) if r.status>=400 else None)
            page.goto(lab.url+"/")
            assert page.locator(".film").count()==10
        loaded = a.locator(".film img").evaluate_all("imgs=>imgs.filter(i=>i.naturalWidth>0).length")
        assert loaded == a.locator(".film").count()
        sources = a.locator(".film img").evaluate_all("imgs=>imgs.map(i=>i.getAttribute('src'))")
        assert len(set(sources)) == loaded
        assert all(src.startswith("/static/posters/") and src.endswith(".webp") for src in sources)
        lab.report["covers"] = loaded
        snap(a,"01-home",f"游客浏览 10 部电影，{loaded} 张本地海报加载完成")
        a.set_viewport_size({"width":390,"height":844})
        assert a.evaluate("document.documentElement.scrollWidth<=innerWidth")
        a.set_viewport_size({"width":1360,"height":930})
        a.get_by_label("片名", exact=True).fill("interstellar")
        button(a,"搜索")
        click(a,"爱情")
        displayed(a,"没有找到匹配的电影")
        click(a,"科幻")
        assert a.locator(".film").count()==1
        a.get_by_label("片名", exact=True).fill("星际")
        button(a,"搜索")
        assert a.locator(".filters .selected").inner_text() == "科幻"
        assert a.locator(".film .filmline strong").all_text_contents() == ["星际穿越"]
        a.locator(".film").click()
        assert set(a.locator(".tags a").all_text_contents()) == {"剧情", "冒险", "科幻"}
        assert a.locator(".intro .source strong").inner_text() == "9.4"
        assert a.locator(".review").count()==3 and a.locator(".dist").count()==5
        assert "0 人评分" in a.locator(".stats").inner_text()
        assert a.locator(".stats .score").inner_text() == "暂无评分"
        assert not a.locator("form[action^='/actions/like']").count()
        snap(a,"02-guest","英文检索叠加爱情 0 部、科幻 1 部，详情 3 条外评和 5 档")
        click(a,"高分榜")
        displayed(a,"还没有站内评分")
        click(a,"动态")
        displayed(a,"需要登录")
        a.locator(".brand").click()
        signup(b,"小林")
        movie(b)
        button(b,"想看")
        button(b,"在看")
        button(b,"看过")
        b.get_by_label("星级",exact=True).select_option("3")
        button(b,"提交评分")
        displayed(b,"3.00")
        b.get_by_label("星级",exact=True).select_option("5")
        button(b,"修改评分")
        b.get_by_label("短评正文").fill("   ")
        button(b,"发表短评")
        displayed(b,"短评需要可见正文")
        b.get_by_label("短评正文").fill("第一次看，记住了那块手表。")
        button(b,"发表短评")
        click(b,"编辑短评")
        b.get_by_label("编辑正文").fill("重看时，最打动我的还是父女之间的时间差。")
        button(b,"保存短评")
        b.reload()
        displayed(b,"重看时")
        assert b.locator(".stats .score").inner_text() == "5.00"
        assert "1 人评分" in b.locator(".stats").inner_text()
        assert b.locator(".intro .source strong").inner_text() == "9.4"
        assert b.get_by_role("button",name="看过").get_attribute("aria-pressed")=="true"
        assert b.locator(".dist").first.inner_text().endswith("1 人")
        snap(b,"03-detail","乙切换三态，3 改 5 星，空白短评拒绝，发表修改后刷新仍在")
        click(b,"片单")
        click(b,"创建新片单")
        b.get_by_label("片单名称").fill("周末重看")
        b.get_by_label("简介").fill("关于时间，也关于希望。")
        button(b,"创建片单")
        b.get_by_label("选择电影").select_option(str(lab.mid))
        b.get_by_label("推荐语",exact=True).fill("留意手表的细节。")
        button(b,"添加电影")
        b.get_by_label("选择电影").select_option(str(lab.mid))
        button(b,"添加电影")
        displayed(b,"已在片单中")
        b.get_by_label("选择电影").select_option(label="霸王别姬")
        b.get_by_label("推荐语",exact=True).fill("戏里戏外。")
        button(b,"添加电影")
        second = b.locator("article").filter(has_text="霸王别姬")
        second.locator("summary").click()
        second.get_by_label("修改推荐语").fill("周末细看。")
        second.get_by_role("button",name="保存推荐语").click()
        b.reload()
        assert second.locator(".prose").inner_text() == "周末细看。"
        assert b.locator("article").filter(has_text="星际穿越").locator(".prose").inner_text() == "留意手表的细节。"
        displayed(b,"2 部电影")
        snap(b,"04-list","片单 2 部，重复加入被拒绝，修改推荐语后刷新可见")
        click(b,"我的记录")
        for key in ("statuses","ratings","reviews","lists"):
            assert b.locator("#"+key+" article").count()==1
        snap(b,"05-records","乙个人记录四类各 1 条")
        signup(a,"阿青")
        movie(a)
        button(a,"有用 0")
        a.reload()
        displayed(a,"取消有用 1")
        button(a,"取消有用 1")
        displayed(a,"有用 0")
        button(a,"有用 0")
        click(a,"小林")
        button(a,"关注")
        click(a,"周末重看")
        displayed(a,"仅片单创建者")
        assert a.locator("form[action='/actions/collect']").count()==0
        click(a,"影友")
        click(a,"我的关注")
        displayed(a,"小林")
        snap(a,"09-following","甲的关注列表有小林")
        click(b,"我的粉丝")
        displayed(b,"阿青")
        snap(b,"10-followers","乙的粉丝列表有阿青")
        click(a,"关注动态")
        assert a.locator("article").count()==2
        displayed(a,"重看时")
        displayed(a,"5 / 5 星")
        snap(a,"06-feed","甲赞、取消、再赞，从乙短评进入主页关注，互查关注粉丝，动态含两条")
        click(a,"高分榜")
        displayed(a,"星际穿越")
        snap(a,"07-rank","乙一票，榜单收录星际穿越")
        click(a,"影友")
        button(a,"取消关注")
        click(a,"关注动态")
        assert not a.locator("article").count()
        displayed(a,"还没有关注动态")
        snap(a,"08-empty","甲取关后动态为空")
        movie(b)
        button(b,"撤销评分")
        assert b.locator(".stats .score").inner_text() == "暂无评分"
        assert "0 人评分" in b.locator(".stats").inner_text()
        assert b.locator(".intro .source strong").inner_text() == "9.4"
        assert b.get_by_role("button",name="看过").get_attribute("aria-pressed")=="true"
        review = b.locator(".review").filter(has_text="重看时，最打动我的还是父女之间的时间差。")
        assert "有用 1" in review.inner_text()
        button(b,"清除状态")
        click(b,"编辑短评")
        button(b,"删除短评")
        assert b.locator(".review").count()==3
        click(b,"片单")
        click(b,"周末重看")
        b.locator("summary").first.click()
        b.get_by_role("button",name="移除电影").first.click()
        displayed(b,"1 部电影")
        click(b,"删除片单")
        button(b,"确认删除片单")
        movie(b)
        displayed(b,"暂无评分")
        for page in (a,b):
            button(page,"退出")
            displayed(page,"已退出登录")
        counts = lab.sql("""SELECT (SELECT count(*) FROM users), (SELECT count(*) FROM ratings),
            (SELECT count(*) FROM reviews WHERE origin='local'), (SELECT count(*) FROM review_likes),
            (SELECT count(*) FROM movie_statuses), (SELECT count(*) FROM follows),
            (SELECT count(*) FROM movie_lists), (SELECT count(*) FROM movie_list_items)""")[0]
        assert counts[0] >= 2 and counts[1:] == (0,0,0,0,0,0,0)
        lab.report["end_counts"] = counts
        assert failures == []
        browser.close()


def test_packaged_posters(web_lab):
    movies = web_lab.sql("SELECT movie_id, douban_id FROM movie_sources")
    assert len(movies) == 10
    with web_lab.client() as client:
        home = client.get("/").text
        for mid, did in movies:
            src = f"/static/posters/{did}.webp"
            assert f'src="{src}"' in home
            assert f'src="{src}"' in client.get(f"/movies/{mid}").text
            image = client.get(src)
            assert image.status_code == 200 and image.headers["content-type"] == "image/webp"
            assert image.content[:4] == b"RIFF" and image.content[8:12] == b"WEBP"
            assert client.get(f"/posters/{did}").content == image.content
        assert client.get("/posters/invalid").status_code == 404
        assert client.get("/posters/999999999999999999").status_code == 404


def test_form_access(web_lab):
    lab = web_lab
    with lab.client() as guest, lab.client() as owner, lab.client() as visitor:
        mid = lab.mid
        page = f"/movies/{mid}"
        data = dict(movie_id=mid, status="want", next=page)
        denied = guest.post("/actions/status",data=data,follow_redirects=True)
        assert denied.url.path == "/login" and "登录新豆瓣" in denied.text
        lab.member(owner,"片单创建者")
        lab.member(visitor,"公开访客")
        no_token = owner.post("/actions/status",data=data,follow_redirects=True)
        assert "CSRF 校验失败" in no_token.text
        assert lab.sql("SELECT count(*) FROM movie_statuses") == [(0,)]
        header = owner.post("/api/lists",json={"name":"本人片单"}).json()
        lid = header["list_id"]
        feedback = visitor.post("/actions/delete-list",data=dict(
            csrf=visitor.headers["X-CSRF-Token"],list_id=lid,next="/lists"),follow_redirects=True)
        assert "只能修改本人创建的片单" in feedback.text
        assert lab.sql("SELECT count(*) FROM movie_lists WHERE list_id=%s",(lid,)) == [(1,)]
        assert owner.delete(f"/api/lists/{lid}").status_code == 204
        assert guest.get(f"/lists/{lid}").status_code == 404
        lab.report["permissions"] = ["游客转登录","缺 CSRF 未写入","非所有者删单被拒","已删片单 404"]


def test_form_messages(web_lab):
    lab = web_lab
    with lab.client() as guest:
        password = secrets.token_urlsafe(20)
        result = guest.post("/actions/login",data=dict(username="unregistered",password=password),
                            follow_redirects=True)
        assert "用户名或密码错误" in result.text and password not in result.text
        assert guest.get("/movies/2147483647").status_code == 404
        assert "没有找到匹配的电影" in guest.get("/",params={"q":"未收录影片"}).text
