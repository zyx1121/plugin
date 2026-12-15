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



# A Shopee page as Safari's innerText gives it while signed in. The header carries the
# account name, the search history and the cart count; all of them are made up here.
SHOPEE_HEADER = """跳到主要內容
賣家中心
下載
追蹤我們
9+
通知總覽
幫助中心
繁體中文
fake_buyer_42
搜尋詞甲
搜尋詞乙 聊聊
Fake Brand 鞋子
Shopping Cart number of items in cart 37
37
蝦皮購物
居家生活
電動工具
"""
SHOPEE_PAGE = SHOPEE_HEADER + """【馬爹里電池】5X20 保險絲 0.25A 0.5A 1A 2A 3A 5A 8A 15A 20A 5*20保險絲
分享:
喜歡 (3)
【馬爹里電池】5X20 保險絲 0.25A 0.5A 1A 2A 3A 5A 8A 15A 20A 5*20保險絲
15 已售出
$100
$120
8.3折
運送
運費：$0 起
馬爹里電池
5 分鐘前上線
聊聊
查看賣場
商品評價
2,019
聊聊回應率
96%
加入時間
9年 前
商品
4,771
回應速度
幾小時內
粉絲
372
商品規格
分類
蝦皮購物
商品評價
4.9/5
全部5 星 (14)4 星 (0)3 星 (0)2 星 (0)1 星 (1)附上評論 (1)附上照片/影片 (1)
g*****u
2025-10-04 21:34 | 規格: 一整盒(10種規格)
品質: 讚
效能: 讚
保險絲品質非常好，已經完成安裝可以使用，而且種類很多。
有幫助的評價
n*****y
2025-03-08 21:02 | 規格: 一整盒(10種規格)
有幫助的評價
賣家回覆: 謝謝您的支持
1
2
3
逛逛賣場其他好物
查看全部
"""
TITLE = "【馬爹里電池】5X20 保險絲  0.25A 0.5A 1A 2A 3A 5A 8A 15A 20A 5*20保險絲"


class Shopee(unittest.TestCase):
    def test_header_never_comes_back(self):
        body = web.shopee_body(SHOPEE_PAGE, TITLE)
        out = repr({"sections": web.shopee_sections(body), "seller": web.shopee_seller(body),
                    "reviews": web.shopee_reviews(body)})
        for secret in ("fake_buyer_42", "搜尋詞甲", "搜尋詞乙", "Fake Brand", "Shopping Cart", "通知總覽"):
            self.assertNotIn(secret, out)
        self.assertTrue(body.startswith("【馬爹里電池】"))

    def test_header_dropped_without_title(self):
        body = web.shopee_body(SHOPEE_PAGE, None)
        self.assertNotIn("fake_buyer_42", body)
        self.assertIn("分享:", body)
        self.assertEqual(web.shopee_body(SHOPEE_HEADER, "not on the page"), "")

    def test_seller(self):
        s = web.shopee_seller(web.shopee_body(SHOPEE_PAGE, TITLE))
        self.assertEqual(s["name"], "馬爹里電池")
        self.assertEqual((s["ratings"], s["response_rate"], s["years"], s["products"], s["followers"]),
                         (2019, "96%", 9, 4771, 372))
        self.assertEqual(s["response_time"], "幾小時內")

    def test_reviews(self):
        r = web.shopee_reviews(web.shopee_body(SHOPEE_PAGE, TITLE))
        self.assertEqual(r["average"], 4.9)
        self.assertEqual(r["stars"]["5"], 14)
        self.assertEqual(r["stars"]["1"], 1)
        self.assertEqual(len(r["recent"]), 2)
        first, second = r["recent"]
        self.assertEqual(first["date"], "2025-10-04 21:34")
        self.assertEqual(first["option"], "規格: 一整盒(10種規格)")
        self.assertEqual(first["scores"], ["品質: 讚", "效能: 讚"])
        self.assertIn("保險絲品質非常好", first["text"])
        self.assertIsNone(second["text"])
        self.assertEqual(second["reply"], "賣家回覆: 謝謝您的支持")

    def test_counts(self):
        self.assertEqual([web.shopee_count(x) for x in ("2.7萬", "1,541", "1.2k", "", None)],
                         [27000, 1541, 1200, None, None])

    def test_list_price(self):
        self.assertEqual(web.shopee_list_price(web.shopee_body(SHOPEE_PAGE, TITLE)), 120)


class ShopeeSerp(unittest.TestCase):
    """Google results for site:shopee.tw, as the browser read them on 2026-12-11."""

    def test_price_rating_and_product_url(self):
        r = {
            "title": "【樂意創客官方店】樂鑫原廠ESP32-S3-WROOM CAM 開發 ...",
            "url": "https://shopee.tw/%E3%80%90%E6%A8%82%E6%84%8F%E3%80%91ESP32-S3-WROOM-CAM-i.139069730.23909529147",
            "snippet": "今天14:00 前下單，預計配達時間- 明天. 運費：$0 起. $198.00 · 供應中 · 5.0(143) · 7 天内可退货",
        }
        f = web.shopee_fields(r)
        self.assertEqual(f["url"], "https://shopee.tw/product/139069730/23909529147")
        self.assertEqual((f["rating"], f["reviews"]), (5.0, 143))

    def test_price_after_free_shipping_and_ranges(self):
        f = web.shopee_fields({"title": "x", "url": "https://shopee.tw/x-i.1.2", "snippet": "運費：$0 起. $1,000.00 · 供應中 · 4.9(1.2萬)"})
        self.assertEqual((f["price"], f["reviews"]), (1000.0, 12000))
        f = web.shopee_fields({"title": "x", "url": "https://shopee.tw/x-i.1.2", "snippet": "$80 - $120 · 供應中"})
        self.assertEqual((f["price"], f["price_high"]), (80.0, 120.0))
        self.assertIsNone(web.shopee_fields({"title": "x", "url": "https://shopee.tw/cat", "snippet": "no price"})["price"])

if __name__ == "__main__":
    unittest.main()
