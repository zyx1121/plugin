#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["typer", "opencc-python-reimplemented==0.1.7"]
# ///
"""Offline tests for the shop parts of utils/scripts/web.py: word conversion for
Taobao, product URLs, review parsing and the TWD price. Nothing leaves the machine."""
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
spec = importlib.util.spec_from_file_location("web", ROOT / "scripts" / "web.py")
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)


class Words(unittest.TestCase):
    def test_vacuum_parts(self):
        cases = {
            "TJC8048X550_011R 串口螢幕": "TJC8048X550_011R 串口屏",
            "5x20 3A 慢熔 保險絲": "5x20 3A 慢断 保险丝",
            "2.4G IPEX 天線": "2.4G IPEX 天线",
            "XH2.54 4P 雙頭端子線": "XH2.54 4P 双头端子线",
            "EC11 旋鈕帽": "EC11 旋钮帽",
            "M3 螺絲": "M3 螺丝",
        }
        for tw, cn in cases.items():
            self.assertEqual(web.to_mainland(tw), cn)

    def test_everyday(self):
        cases = {"螢幕": "屏幕", "記憶卡": "存储卡", "隨身碟": "U盘", "硬碟": "硬盘", "滑鼠": "鼠标",
                 "軟體": "软件", "行動電源": "充电宝", "杜邦線": "杜邦线", "排線": "排线", "陶晶馳": "淘晶驰"}
        for tw, cn in cases.items():
            self.assertEqual(web.to_mainland(tw), cn)

    def test_titles_back(self):
        self.assertEqual(web.to_taiwan("串口屏 存储卡 U盘 鼠标 软件"), "串口屏 儲存卡 隨身碟 滑鼠 軟體")
        self.assertEqual(web.to_taiwan("TJC8048X550_011R 5寸HMI"), "TJC8048X550_011R 5寸HMI")


class Urls(unittest.TestCase):
    def test_shops(self):
        t = web.shop_target
        self.assertEqual(t("https://www.momoshop.com.tw/product/14533840")[:2],
                         ("momo", "https://www.momoshop.com.tw/goods/GoodsDetail.jsp?i_code=14533840"))
        self.assertEqual(t("https://24h.pchome.com.tw/prod/DRAH31-A900J9GWV?fq=x")[0], "pchome")
        self.assertEqual(t("https://shopee.tw/SAMSUNG-990-i.253518110.18462699793")[1],
                         "https://shopee.tw/product/253518110/18462699793")

    def test_other_hosts_fail(self):
        for url in ("https://biggo.com.tw/r/abc", "https://evil.example/prod/DRAH31-A900J9GWV", "https://shopee.tw/search?q=x"):
            with self.assertRaises(SystemExit):
                web.shop_target(url)


class Reviews(unittest.TestCase):
    def test_pchome_quotes(self):
        text = "附圖片評價\n錢**\n規格：灰藍色\n2025/05/13\n2\n很輕\n黃**\n2025/02/06\n0\n林**\n2026/12/09\n0\n不錯\n1\n2\n...\n206\n搜尋更多"
        q = web.pchome_quotes(text)
        self.assertEqual([(x["date"], x["option"], x["text"]) for x in q],
                         [("2025/05/13", "灰藍色", "很輕"), ("2026/12/09", None, "不錯")])

    def test_momo_reviews(self):
        head = {"goodsHeaderInfo": {"commentAvg": "4.9", "commentCount": "(共1,015則評價)", "scoreInfo": []},
                "filterList": [{"type": "fiveStars", "count": "902"}, {"type": "oneStar", "count": "5"}]}
        low = [{"date": "2026/04/11", "score": "1", "comment": "常常中斷充電"}, {"score": "1", "comment": ""}]
        r = web.momo_reviews(head, [], low)
        self.assertEqual((r["count"], r["average"], r["stars"]["1"]), (1015, 4.9, 5))
        self.assertEqual([x["text"] for x in r["low"]], ["常常中斷充電"])


class Prices(unittest.TestCase):
    def test_twd(self):
        web.cny_rate = lambda: {"rate": 4.5, "date": "d", "source": "s", "fetched": 0}
        out = web.with_twd({"results": [{"title": "串口屏", "price": "146"}, {"title": "x", "price": None}]})
        self.assertEqual([r["price_twd"] for r in out["results"]], [657, None])
        self.assertEqual(out["results"][0]["title_tw"], "串口屏")
        self.assertIn("集運", out["notes"][0])


if __name__ == "__main__":
    unittest.main()
