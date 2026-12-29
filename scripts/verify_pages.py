"""只做本机 GET 请求，核对开发库或临时演示库中的示例网页。"""
import argparse
import json
from pathlib import Path
from time import perf_counter

import httpx
from bs4 import BeautifulSoup


def verify(client):
    calls = []

    def read(path, status=200, image=False):
        response = client.get(path)
        calls.append([path,response.status_code])
        assert response.status_code == status, (path, response.status_code)
        if image:
            assert response.headers["content-type"] == "image/webp"
            return
        if status == 303:
            assert response.headers["location"].startswith("/login?")
            return
        text = response.content.decode("utf8")
        assert "\ufffd" not in text
        return BeautifulSoup(text,"html.parser")

    home = read("/")
    cards = home.select(".film")
    assert len(cards) == 10 and len(home.select(".filters a")) == 16
    matched, = read("/?q=星际&genre=科幻").select(".film")
    assert matched["title"] == "星际穿越 Interstellar"
    assert matched["href"] in {card["href"] for card in cards}
    posters = 0
    for card in cards:
        detail = read(card["href"])
        if card["href"] == matched["href"]:
            assert {tag.get_text(strip=True) for tag in detail.select(".tags a")} == {"剧情", "冒险", "科幻"}
            assert detail.select_one(".intro .source strong").get_text(strip=True) == "9.4"
        assert len(detail.select(".review")) >= 3 and len(detail.select(".dist")) == 5
        assert "站内评分" in detail.select_one(".stats").get_text()
        poster = card.select_one("img.poster")
        assert poster and detail.select_one(".intro img.poster"), card["href"]
        assert poster["src"] == detail.select_one(".intro img.poster")["src"], card["href"]
        read(poster["src"],image=True)
        posters += 1
    assert not read("/?q=星际&genre=爱情").select(".film")
    for path in ["/lists","/people","/ranking","/register","/login"]:
        assert read(path).select_one("main")
    for path in ["/me","/following","/followers","/feed"]:
        read(path,303)
    read("/movies/2147483647",404)
    return dict(get=calls, posters=posters)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000, help="开发库用 8000，临时演示用 8010")
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    start = perf_counter()
    with httpx.Client(base_url=f"http://127.0.0.1:{args.port}",trust_env=False,timeout=15) as client:
        report = verify(client)
    report["seconds"] = round(perf_counter()-start,3)
    args.output.parent.mkdir(exist_ok=True,parents=True)
    with args.output.open("x",encoding="utf8") as f:
        json.dump(report,f,ensure_ascii=False,indent=2)
    print("PASS",len(report["get"]),"GET requests,",report["posters"],"posters,",report["seconds"],"s")
