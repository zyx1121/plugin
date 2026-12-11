#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["typer", "playwright==1.56.0", "opencc-python-reimplemented==0.1.7"]
# ///
"""Web toolbox: search, read and fetch papers through one real browser.

Built-in agent search and fetch fail on three kinds of pages: Chinese
marketplaces (Taobao, 1688), paywalled papers, and pages behind Cloudflare or
JavaScript. A headed Chrome (under Xvfb) passes all three where curl and
headless browsers do not, because the block is on the browser fingerprint,
not the IP. The browser host sits on the NYCU network, so publisher
subscriptions that are granted by IP (IEEE, ACM) also apply.

Where the browser lives:

- Local: when Chrome and the profile directory exist on this machine, the
  script starts Chrome as a transient user unit and talks CDP on 127.0.0.1.
- Remote: otherwise it asks the SSH host in WEB_BROWSER_SSH (default `kilo`)
  to start the same unit, and tunnels CDP over SSH. Files land on the caller.

Each call re-arms an idle timer that stops the browser after 15 minutes, so
the browser does not hold memory on a small host.

The profile keeps cookies, so a site the owner signed in once (Taobao after a
QR scan, for example) stays signed in. Signed in, `search --scope taobao` runs
Taobao's own search and `read` on an item URL returns its options with a
price per option, read from the page's own data without clicking anything. Use is personal and low rate: one
browser, a pause between requests to the same publisher, no crawling.
"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path[:] = [p for p in _sys.path if _Path(p).resolve() != _Path(__file__).resolve().parent]
_LIB = str(_Path(__file__).resolve().parent.parent / "lib")
if _LIB not in _sys.path:
    _sys.path.insert(0, _LIB)

import asyncio
import json
import os
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

import typer

from _envelope import emit, fail  # noqa: E402

app = typer.Typer(
    rich_markup_mode=None,
    no_args_is_help=True,
    add_completion=False,
    help="Web toolbox: search, read pages and fetch papers through a real browser.",
)

PORT = int(os.environ.get("WEB_BROWSER_PORT", "9377"))
PROFILE = os.environ.get("WEB_BROWSER_PROFILE", "~/.local/share/kilo-browser/profile")
SSH_HOST = os.environ.get("WEB_BROWSER_SSH", "kilo")
UNIT = "kilo-browser"
IDLE_SECONDS = int(os.environ.get("WEB_BROWSER_IDLE", "900"))
STATE_DIR = Path.home() / ".cache" / "zyx-web"
PAPER_DIR = Path(os.environ.get("WEB_PAPER_DIR", str(Path.home() / "Downloads" / "papers")))
PUBLISHER_GAP_SECONDS = 6
UA = "zyx-web/1.0 (personal research tool)"

SHOP_SITES = "(site:taobao.com OR site:tmall.com OR site:1688.com)"
# Google's results for shopee.tw carry the price, the rating and the review count of
# each listing in the snippet, with no Shopee login.
SHOPEE_PRICE = re.compile(r"\$\s*([\d,]+(?:\.\d+)?)(?:\s*[-~～]\s*\$?\s*([\d,]+(?:\.\d+)?))?")
SHOPEE_RATING = re.compile(r"(?<![\d.])([0-5]\.\d)\s*\((\d[\d,.]*)\s*(萬|千|k)?\)")
SHOPEE_ITEM = re.compile(r"-i\.(\d+)\.(\d+)(?:$|[?#])")


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def shopee_fields(r: dict) -> dict:
    """Price, rating and review count from a Google result for a shopee.tw listing."""
    text = f"{r['title']} {r['snippet']}"
    out = {"price": None, "price_high": None, "rating": None, "reviews": None}
    # The snippet names shipping first ("運費：$0 起"): the price is the next amount.
    m = next((m for m in SHOPEE_PRICE.finditer(text) if "運費" not in text[max(0, m.start() - 4) : m.start()]), None)
    if m:
        out["price"] = _num(m.group(1))
        if m.group(2):
            out["price_high"] = _num(m.group(2))
    m = SHOPEE_RATING.search(text)
    if m:
        n = _num(m.group(2)) * {"萬": 10000, "千": 1000, "k": 1000}.get(m.group(3) or "", 1)
        out["rating"], out["reviews"] = float(m.group(1)), int(n)
    m = SHOPEE_ITEM.search(urllib.parse.unquote(r["url"]))
    if m:
        out["url"] = f"https://shopee.tw/product/{m.group(1)}/{m.group(2)}"
    return out
# Taobao shows a slider CAPTCHA after a few item pages in a row. Keep a long
# gap between Taobao page loads across calls, and load one page per call.
TAOBAO_GAP_SECONDS = int(os.environ.get("WEB_TAOBAO_GAP", "20"))
TAOBAO_ITEM = re.compile(r"^https?://(item\.taobao\.com|detail\.tmall\.com|detail\.tmall\.hk)/item\.htm", re.I)

# Bash run on the browser host (locally or over SSH). Starts Chrome once, waits
# for CDP, then re-arms the idle stop timer.
ENSURE = r"""
set -e
export XDG_RUNTIME_DIR=/run/user/$(id -u)
profile=$(eval echo "{profile}")
if ! systemctl --user is-active -q {unit}; then
  systemd-run --user --unit {unit} --collect xvfb-run -a google-chrome \
    --user-data-dir="$profile" --remote-debugging-address=127.0.0.1 \
    --remote-debugging-port={port} --no-first-run --no-default-browser-check \
    --window-size=1280,900 about:blank >/dev/null 2>&1
fi
ok=0
for i in $(seq 40); do
  if curl -s -m 1 127.0.0.1:{port}/json/version >/dev/null; then ok=1; break; fi
  sleep 0.5
done
if [ {idle} -gt 0 ]; then
systemctl --user stop {unit}-idle.timer >/dev/null 2>&1 || true
systemd-run --user --unit {unit}-idle --collect --on-active={idle} \
  systemctl --user stop {unit} >/dev/null 2>&1 || true
fi
[ $ok = 1 ]
"""


def _ensure_cmd() -> str:
    return ENSURE.format(profile=PROFILE, unit=UNIT, port=PORT, idle=IDLE_SECONDS)


def _local_browser() -> bool:
    return shutil.which("google-chrome") is not None and Path(os.path.expanduser(PROFILE)).is_dir()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_port(port: int, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.2)
    return False


class Browser:
    """Context manager that yields a CDP endpoint URL, local or tunnelled."""

    def __init__(self) -> None:
        self.tunnel: Optional[subprocess.Popen] = None
        self.where = "local"

    def __enter__(self) -> str:
        if _local_browser():
            r = subprocess.run(["bash", "-c", _ensure_cmd()], capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                fail("Browser did not start", why=(r.stderr or r.stdout).strip()[-300:] or None,
                     hint="Check `systemctl --user status kilo-browser` on this host.")
            return f"http://127.0.0.1:{PORT}"
        if not shutil.which("ssh"):
            fail("No browser on this host and no ssh", hint="Run on the browser host, or install ssh and set WEB_BROWSER_SSH.")
        self.where = SSH_HOST
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", SSH_HOST, "bash", "-s"],
                           input=_ensure_cmd(), capture_output=True, text=True, timeout=90)
        if r.returncode != 0:
            fail(f"Browser on {SSH_HOST} did not start", why=(r.stderr or r.stdout).strip()[-300:] or None,
                 hint=f"Check `ssh {SSH_HOST} systemctl --user status kilo-browser`.")
        port = _free_port()
        self.tunnel = subprocess.Popen(
            ["ssh", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes", "-N",
             "-L", f"{port}:127.0.0.1:{PORT}", SSH_HOST],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not _wait_port(port, 15):
            self.tunnel.kill()
            fail(f"SSH tunnel to {SSH_HOST} did not open")
        return f"http://127.0.0.1:{port}"

    def __exit__(self, *exc: Any) -> None:
        if self.tunnel:
            self.tunnel.terminate()


async def _open(endpoint: str):
    from playwright.async_api import async_playwright
    pw = await async_playwright().start()
    browser = await pw.chromium.connect_over_cdp(endpoint)
    ctx = browser.contexts[0] if browser.contexts else await browser.new_context()
    return pw, browser, ctx


async def _close(pw, browser) -> None:
    # Closing a CDP connection detaches; it does not quit the shared Chrome.
    try:
        await browser.close()
    finally:
        await pw.stop()


async def _settle(page, seconds: float = 30) -> None:
    """Wait out interstitials such as Cloudflare's 'Just a moment...'."""
    end = time.time() + seconds
    while time.time() < end:
        title = await page.title()
        if title and not re.search(r"Just a moment|請稍候|Attention Required", title):
            break
        await page.wait_for_timeout(1000)
    try:
        await page.wait_for_load_state("networkidle", timeout=5000)
    except Exception:
        pass


def _captcha(title: str, text: str, url: str) -> Optional[str]:
    if "/sorry/" in url:
        return "Google asked for a captcha (unusual traffic)"
    if re.search(r"Are you a robot|confirm you are a human|百度安全验证|Verify you are human|CAPTCHA Verification", title + " " + text[:400]):
        return "The site shows a human check"
    if re.search(r"/punish|_____tmd_____|x5sec", url):
        return "Taobao shows a slider CAPTCHA (too many pages in a short time)"
    if re.search(r"login\.taobao\.com|login\.1688\.com|passport\.", url):
        return "The site sent the browser to a login page"
    return None


def _clean(text: str) -> str:
    text = re.sub(r"[ \t ]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


# ---------------------------------------------------------------- taobao

# Signed-in Taobao pages fill themselves from mtop JSONP calls. We read those
# responses as the page loads them, and never click anything: no SKU buttons,
# no cart, no buy. Output is a whitelist of product fields, because the raw
# data also carries the owner's address id and account nick.

def _jsonp(body: str) -> Optional[dict]:
    body = body.strip()
    if not body.startswith("{"):
        i, j = body.find("("), body.rfind(")")
        if i < 0 or j < i:
            return None
        body = body[i + 1:j]
    try:
        return json.loads(body)
    except ValueError:
        return None


def _mtop_ok(j: dict) -> bool:
    return any(str(r).startswith("SUCCESS") for r in j.get("ret", []))


def _strip_tags(s: Any) -> str:
    return _clean(re.sub(r"<[^>]+>", "", str(s or "")).replace("&nbsp;", " "))


def _item_url(item_id: str) -> str:
    return f"https://item.taobao.com/item.htm?id={item_id}"


def taobao_items(data: dict) -> list[dict]:
    """Search results from mtop.relationrecommend.wirelessrecommend.recommend."""
    out = []
    for it in data.get("itemsArray") or []:
        iid = str(it.get("item_id") or "")
        if not iid:
            continue
        show = it.get("priceShow") or {}
        price = show.get("price") or it.get("price")
        row = {
            "title": _strip_tags(it.get("title")),
            "url": _item_url(iid),
            "item_id": iid,
            "price": price,
            "sales": it.get("realSales") or None,
            "shop": (it.get("shopInfo") or {}).get("title") or it.get("nick"),
            "location": it.get("procity") or None,
            "ad": str(it.get("isP4p")) == "true",
        }
        if show.get("priceDesc"):
            row["price_note"] = show["priceDesc"]
        if it.get("price") and it.get("price") != price:
            row["list_price"] = it.get("price")
        out.append(row)
    return out


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif v not in (None, {}, []):
            out[k] = v
    return out


def _price_text(p: Any) -> Optional[str]:
    if not isinstance(p, dict):
        return None
    if p.get("priceText"):
        return str(p["priceText"])
    money = str(p.get("priceMoney", ""))
    return f"{int(money) / 100:g}" if money.isdigit() else None


def taobao_item(res: dict, desc: Optional[str] = None) -> dict:
    """Whitelisted product fields from the merged SSR and pcdetail data."""
    item = res.get("item") or {}
    cv = res.get("componentsVO") or {}
    seller = res.get("seller") or {}
    sku_base = res.get("skuBase") or {}
    sku2info = (res.get("skuCore") or {}).get("sku2info") or {}

    props = sku_base.get("props") or []
    names = {}
    options = []
    for prop in props:
        pid, pname = str(prop.get("pid")), prop.get("name")
        vals = []
        for v in prop.get("values") or []:
            names[f"{pid}:{v.get('vid')}"] = (pname, v.get("name"))
            vals.append(v.get("name"))
        options.append({"name": pname, "values": vals})

    def info(sid: str) -> dict:
        x = sku2info.get(sid) or {}
        row = {"price": _price_text(x.get("price"))}
        promo = _price_text(x.get("subPrice"))
        if promo and promo != row["price"]:
            row["promo_price"] = promo
        if x.get("quantity") not in (None, ""):
            row["stock"] = x.get("quantity")
        if x.get("quantityText"):
            row["stock_text"] = x["quantityText"]
        return row

    skus = []
    for sk in sku_base.get("skus") or []:
        chosen = {}
        for part in str(sk.get("propPath") or "").split(";"):
            if part in names:
                chosen[names[part][0]] = names[part][1]
        skus.append({"options": chosen, "sku_id": str(sk.get("skuId")), **info(str(sk.get("skuId")))})

    params = []
    for block in (cv.get("extensionInfoVO") or {}).get("infos") or []:
        if block.get("type") == "BASE_PROPS":
            for row in block.get("items") or []:
                params.append({"name": row.get("title"), "value": "，".join(row.get("text") or [])})

    price = _price_text((cv.get("priceVO") or {}).get("price")) or _price_text((sku2info.get("0") or {}).get("price"))
    delivery = cv.get("deliveryVO") or {}
    rate = cv.get("rateVO") or {}
    store = cv.get("storeCardVO") or {}
    out = {
        "item_id": str(item.get("itemId") or ""),
        "title": item.get("title") or ((cv.get("titleVO") or {}).get("title") or {}).get("title"),
        "price": price,
        "price_range": None,
        "options": options,
        "skus": skus,
        "params": params,
        "shop": {
            "name": seller.get("shopName") or store.get("shopName"),
            "url": ("https:" + seller["pcShopUrl"]) if str(seller.get("pcShopUrl", "")).startswith("//") else seller.get("pcShopUrl"),
            "scores": {e.get("title"): str(e.get("score", "")).strip() for e in seller.get("evaluates") or []},
        },
        "ships_from": delivery.get("deliveryFromAddr"),
        "ships_within": delivery.get("agingDesc") or (sku2info.get("0") or {}).get("logisticsTime"),
        "reviews": rate.get("totalCount"),
        "images": (item.get("images") or [])[:8],
    }
    prices = sorted({float(s["price"]) for s in skus if s.get("price") and re.fullmatch(r"[\d.]+", s["price"])})
    if len(prices) > 1:
        out["price_range"] = f"{prices[0]:g}-{prices[-1]:g}"
    if not skus:
        out.update({k: v for k, v in info("0").items() if k != "price"})
    if desc:
        out["description"] = desc[:3000]
    return out


def _desc_text(j: dict) -> Optional[str]:
    comp = ((j.get("data") or {}).get("components") or {}).get("componentData") or {}
    parts = []
    for v in comp.values():
        t = ((v or {}).get("model") or {}).get("text")
        if t and "到最底" not in t:
            parts.append(_strip_tags(t))
    return "\n".join(p for p in parts if p) or None


async def _tb_page(page, url: str, want: tuple[str, ...], seconds: float = 20, accept=None) -> dict[str, dict]:
    """Load url once and collect the first successful mtop response per api name.

    accept, when given, also has to hold for a response: Taobao's search page sends
    the search api several times, and only one of the answers carries the listings."""
    got: dict[str, dict] = {}
    bad: list[str] = []
    done = asyncio.Event()

    async def on_resp(r):
        for api in want:
            if api in r.url and api not in got:
                try:
                    j = _jsonp(await r.text())
                except Exception:
                    j = None
                if not j:
                    continue
                if _mtop_ok(j):
                    if accept is None or accept(j):
                        got[api] = j
                else:
                    bad.append(f"{api}: {(j.get('ret') or ['?'])[0]}")
                if all(a in got for a in want):
                    done.set()

    page.on("response", on_resp)
    _pace("taobao", TAOBAO_GAP_SECONDS)
    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
    try:
        await asyncio.wait_for(done.wait(), seconds)
    except asyncio.TimeoutError:
        pass
    got["_bad"] = bad  # type: ignore[assignment]
    return got


async def _tb_blocked(page) -> Optional[str]:
    title = await page.title()
    text = await page.locator("body").inner_text()
    return _captcha(title, text, page.url)


# ---------------------------------------------------------------- search

SERP_JS = r"""
() => {
  const out = [];
  for (const a of document.querySelectorAll('a:has(h3)')) {
    const h = a.querySelector('h3');
    if (!h || !a.href.startsWith('http') || a.href.includes('google.com/')) continue;
    let box = a;
    for (let i = 0; i < 8 && box.parentElement; i++) {
      box = box.parentElement;
      if (box.classList.contains('MjjYud') || box.getAttribute('data-hveid') && box.innerText.length > h.innerText.length + 40) break;
    }
    let snip = box.innerText.replace(h.innerText, '').replace(/\s+/g, ' ').trim()
      .replace(/^.*?(轉為繁體網頁|翻譯這個網頁|Translate this page)\s*/, '');
    out.push({title: h.innerText.trim(), url: a.href, snippet: snip.slice(0, 400)});
  }
  return out;
}
"""


SEARCH_API = "mtop.relationrecommend.wirelessrecommend.recommend/2.0"

# Taiwan and mainland China name things differently (螢幕 and 屏幕, 隨身碟 and U盘). Queries
# for Taobao, Tmall and 1688 go out in mainland words, and titles come back in Taiwan
# words next to the original. OpenCC converts phrases; these fill what it misses for
# electronics and hobby parts. Model numbers and brand names pass through as written.
TW_TO_CN = {
    "記憶卡": "存储卡", "行動電源": "充电宝", "串口螢幕": "串口屏", "觸控螢幕": "触摸屏",
    "慢熔": "慢断", "快熔": "快断", "陶晶馳": "淘晶驰", "模組": "模块", "電晶體": "三极管",
    "二極體": "二极管", "麵包板": "面包板", "熱縮套管": "热缩管", "熱縮管": "热缩管",
    "晶片": "芯片", "介面": "接口", "烙鐵": "电烙铁", "杜邦線": "杜邦线", "排線": "排线",
}
CN_TO_TW_FIX = {"串列埠": "串口"}
TAOBAO_NOTE = ("Taobao ships to Taiwan through consolidated shipping (集運), which adds its own fee "
               "(by weight) and about 5 to 10 days. price_twd is the item price only, at the rate below.")


def _cc(name: str):
    from opencc import OpenCC
    return OpenCC(name)


def to_mainland(text: str) -> str:
    for tw, cn in TW_TO_CN.items():
        text = text.replace(tw, cn)
    return _cc("tw2sp").convert(text)


def to_taiwan(text: str) -> str:
    out = _cc("s2twp").convert(text or "")
    for cn, tw in CN_TO_TW_FIX.items():
        out = out.replace(cn, tw)
    return out


def cny_rate() -> Optional[dict]:
    """CNY to TWD, cached for a day."""
    f = STATE_DIR / "cny-twd.json"
    try:
        c = json.loads(f.read_text())
        if time.time() - c["fetched"] < 86400:
            return c
    except Exception:
        pass
    j = _http_json("https://open.er-api.com/v6/latest/CNY")
    if not j or j.get("result") != "success":
        return None
    c = {"rate": j["rates"]["TWD"], "date": j.get("time_last_update_utc"), "source": "open.er-api.com", "fetched": time.time()}
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(c))
    return c


def with_twd(out: dict) -> dict:
    """Add Taiwan titles, an approximate TWD price and the shipping note to Taobao results."""
    rate = cny_rate()
    for r in out["results"]:
        r["title_tw"] = to_taiwan(r.get("title", ""))
        cny = _num(r.get("price"))
        r["price_cny"] = cny
        r["price_twd"] = round(cny * rate["rate"]) if cny is not None and rate else None
    out["cny_to_twd"] = {k: rate[k] for k in ("rate", "date", "source")} if rate else None
    out["notes"] = [TAOBAO_NOTE] + ([] if rate else ["The exchange rate was not available; price_twd is empty."])
    return out
TAOBAO_SORT = {"default": None, "sales": "sale-desc", "price-asc": "price-asc", "price-desc": "price-desc"}


TAOBAO_BLOCK = ("FAIL_SYS_USER_VALIDATE", "RGV587", "punish")


async def _search_taobao(endpoint: str, query: str, limit: int, sort: str) -> dict:
    searched = to_mainland(query)
    params = {"q": searched, "page": "1", "tab": "all"}
    if TAOBAO_SORT.get(sort):
        params["sort"] = TAOBAO_SORT[sort]
    # quote, not quote_plus: Taobao reads a + in the query as part of the words.
    url = "https://s.taobao.com/search?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    pw, browser, ctx = await _open(endpoint)
    page = await ctx.new_page()
    try:
        got = await _tb_page(page, url, (SEARCH_API,), accept=lambda j: bool((j.get("data") or {}).get("itemsArray")))
        problem = await _tb_blocked(page)
        bad = "; ".join(got.get("_bad") or [])
        if not problem and any(k in bad for k in TAOBAO_BLOCK):
            problem = "Taobao asked for a slider check before it would search"
        if problem:
            fail(problem, why=bad or None,
                 hint="Taobao rate limits signed-in pages. Wait 25 minutes, ask the owner to pass the slider once in the kilo browser, or use scope=shop (Google, no login).")
        j = got.get(SEARCH_API)
        data = (j or {}).get("data") or {}
        items = taobao_items(data)
        info = data.get("mainInfo") or {}
        out = {"query": query, "query_searched": searched, "source": "s.taobao.com", "url": url, "sort": sort,
               "total_pages": info.get("totalPage"), "results": items[:limit]}
        if not j:
            out["note"] = "Taobao answered without listings. Try fewer words, or the model number alone."
        return with_twd(out)
    finally:
        await page.close()
        await _close(pw, browser)


async def _search(endpoint: str, query: str, scope: str, limit: int, lang: str) -> dict:
    searched = to_mainland(query) if scope == "shop" else query
    q = f"{searched} {SHOP_SITES}" if scope == "shop" else f"{query} site:shopee.tw" if scope == "shopee" else query
    url = "https://www.google.com/search?" + urllib.parse.urlencode({"q": q, "hl": lang})
    pw, browser, ctx = await _open(endpoint)
    page = await ctx.new_page()
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(1500)
        title = await page.title()
        body = await page.locator("body").inner_text()
        problem = _captcha(title, body, page.url)
        if problem:
            fail(problem, hint="Wait a few minutes before searching again; the browser is shared and rate limited by Google.")
        results = await page.evaluate(SERP_JS)
        seen, uniq = set(), []
        for r in results:
            if r["url"] in seen:
                continue
            seen.add(r["url"])
            uniq.append(r)
        overview = None
        m = re.search(r"AI (?:摘要|Overview)\s*(.{40,1500}?)(?:\n\n|顯示更多|Show more)", body, re.S)
        if m:
            overview = _clean(m.group(1))
        out = {"query": q, "results": uniq[:limit], "ai_overview": overview}
        if scope == "shop":
            out["query_searched"] = searched
            for r in out["results"]:
                m = re.search(r"[¥￥]\s*(\d+(?:\.\d+)?)", f"{r['title']} {r['snippet']}")
                r["price"] = m.group(1) if m else None
            out = with_twd(out)
        if scope == "shopee":
            # Category and shop pages have no price: keep listings only.
            out["results"] = [{**r, **shopee_fields(r)} for r in out["results"]]
            out["results"] = [r for r in out["results"] if "/product/" in r["url"]]
            out["note"] = "Prices in TWD from Google's copy of each listing; it can be days old. Read the page with web_shop before buying."
        return out
    finally:
        await page.close()
        await _close(pw, browser)


@app.command()
def search(
    query: str = typer.Argument(..., help="Search words."),
    scope: str = typer.Option("web", help="web; taobao for Taobao's own signed-in search; shop for Google limited to Taobao, Tmall and 1688; shopee for Google limited to shopee.tw."),
    limit: int = typer.Option(10, help="Maximum results."),
    lang: str = typer.Option("zh-TW", help="Interface language for Google (hl)."),
    sort: str = typer.Option("default", help="taobao scope only: default, sales, price-asc or price-desc."),
) -> None:
    """Search Google, or Taobao itself, in the real browser."""
    if scope not in ("web", "shop", "taobao", "shopee"):
        fail(f"Unknown scope: {scope}", hint="Use web, taobao, shop or shopee.")
    if sort not in TAOBAO_SORT:
        fail(f"Unknown sort: {sort}", hint="Use default, sales, price-asc or price-desc.")
    with Browser() as endpoint:
        if scope == "taobao":
            data = asyncio.run(_search_taobao(endpoint, query, limit, sort))
        else:
            data = asyncio.run(_search(endpoint, query, scope, limit, lang))
    emit(data, {"count": len(data["results"])})


# ---------------------------------------------------------------- read

DETAIL_API = "mtop.taobao.pcdetail.data"
DESC_API = "mtop.taobao.detail.getdesc"
SSR_JS = "() => { try { return JSON.stringify(window.__ICE_APP_CONTEXT__.loaderData.home.data.res) } catch (e) { return null } }"


async def _read_taobao(endpoint: str, url: str, max_chars: int) -> dict:
    pw, browser, ctx = await _open(endpoint)
    page = await ctx.new_page()
    try:
        got = await _tb_page(page, url, (DETAIL_API, DESC_API))
        title = await page.title()
        problem = await _tb_blocked(page)
        if problem:
            return {"url": page.url, "title": title, "blocked": problem, "text": "", "taobao": None}
        ssr = await page.evaluate(SSR_JS)
        res = json.loads(ssr) if ssr else {}
        if DETAIL_API in got:
            res = _merge(res, got[DETAIL_API].get("data") or {})
        if not res:
            fail("Taobao item data not found on the page", why="; ".join(got.get("_bad") or []) or None,
                 hint="The page layout may have changed. Read it again with the plain text, or check the login.")
        desc = _desc_text(got[DESC_API]) if DESC_API in got else None
        text = _clean(await page.locator("body").inner_text())
        return {"url": page.url, "title": title, "blocked": None,
                "taobao": taobao_item(res, desc),
                "text": text[:max_chars], "chars": len(text), "truncated": len(text) > max_chars}
    finally:
        await page.close()
        await _close(pw, browser)


async def _read(endpoint: str, url: str, max_chars: int, wait_ms: int) -> dict:
    if TAOBAO_ITEM.match(url):
        return await _read_taobao(endpoint, url, max_chars)
    pw, browser, ctx = await _open(endpoint)
    page = await ctx.new_page()
    try:
        resp = None
        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception as e:  # downloads and aborted navigations land here
            if "Download is starting" not in str(e):
                fail("Page did not load", why=str(e)[:300])
        ctype = (resp.headers.get("content-type", "") if resp else "")
        if "pdf" in ctype:
            return {"url": page.url, "title": None, "pdf": True,
                    "text": "", "note": "This URL is a PDF. Use web_get_paper with the URL to save it, then read it with pdf_extract_text."}
        await _settle(page)
        if wait_ms:
            await page.wait_for_timeout(wait_ms)
        title = await page.title()
        text = _clean(await page.locator("body").inner_text())
        problem = _captcha(title, text, page.url)
        total = len(text)
        return {
            "url": page.url,
            "status": resp.status if resp else None,
            "title": title,
            "blocked": problem,
            "text": text[:max_chars],
            "chars": total,
            "truncated": total > max_chars,
        }
    finally:
        await page.close()
        await _close(pw, browser)


@app.command()
def read(
    url: str = typer.Argument(..., help="Page URL."),
    max_chars: int = typer.Option(20000, help="Maximum characters of page text to return."),
    wait_ms: int = typer.Option(0, help="Extra wait after load for slow client-side pages."),
) -> None:
    """Open a URL in the real browser and return its visible text."""
    with Browser() as endpoint:
        data = asyncio.run(_read(endpoint, url, max_chars, wait_ms))
    emit(data)



# ---------------------------------------------------------------- elsevier

# ScienceDirect shows the browser a human check, but Elsevier's Article
# Retrieval API returns full text to a registered key when the request comes
# from a subscribing institution's IP. The PDF route of the API returns only
# page 1, so we take the XML and flatten it to text. The key lives in
# kilo-secrets on the browser host, and the request must leave from that host.
ELSEVIER_FETCH = r"""
set -e
key=${ELSEVIER_API_KEY:-$(~/.local/bin/kilo-secrets get kilo/elsevier-api-key)}
curl -s -f -m 60 -H "X-ELS-APIKey: $key" -H "Accept: text/xml" \
  "https://api.elsevier.com/content/article/doi/$1?view=FULL"
"""


def _elsevier_xml(doi: str) -> Optional[str]:
    if _local_browser():
        cmd = ["bash", "-c", ELSEVIER_FETCH, "_", doi]
    else:
        cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", SSH_HOST,
               "bash", "-c", _shq(ELSEVIER_FETCH), "_", _shq(doi)]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=90)
    except subprocess.TimeoutExpired:
        return None
    if r.returncode != 0 or b"<full-text-retrieval-response" not in r.stdout[:400]:
        return None
    return r.stdout.decode("utf-8", "replace")


def _shq(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


def _elsevier_text(xml: str) -> tuple[str, Optional[str], int]:
    """Flatten Elsevier full-text XML to headings and paragraphs."""
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml)
    local = lambda t: t.rsplit("}", 1)[-1]
    title = None
    for el in root.iter():
        if local(el.tag) == "title" and el.text:
            title = el.text.strip()
            break
    lines: list[str] = []
    paras = 0
    parts = [el for el in root.iter() if local(el.tag) in ("abstract", "sections", "bibliography")]
    walk = [el for part in parts for el in part.iter()] or list(root.iter())
    for el in walk:
        tag = local(el.tag)
        if tag in ("section-title", "para", "simple-para"):
            text = re.sub(r"\s+", " ", "".join(el.itertext())).strip()
            if not text:
                continue
            if tag == "section-title":
                lines.append("\n## " + text)
            else:
                lines.append(text)
                paras += 1
        elif tag == "bib-reference":
            text = re.sub(r"\s+", " ", "".join(el.itertext())).strip()
            if text:
                lines.append("- " + text)
    body = "\n\n".join(lines).strip()
    if title:
        body = "# " + title + "\n\n" + body
    return body, title, paras


# ---------------------------------------------------------------- paper

def _doi_of(target: str) -> Optional[str]:
    m = re.search(r"(10\.\d{4,9}/[^\s?#]+)", urllib.parse.unquote(target))
    return m.group(1).rstrip(".") if m else None


def _http_json(url: str) -> Optional[dict]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None


def _http_pdf(url: str) -> Optional[bytes]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 " + UA})
        with urllib.request.urlopen(req, timeout=40) as r:
            data = r.read()
        return data if data[:5] == b"%PDF-" else None
    except Exception:
        return None


def _openalex(doi: str) -> dict:
    w = _http_json("https://api.openalex.org/works/doi:" + urllib.parse.quote(doi)) or {}
    urls = []
    for loc in [w.get("best_oa_location")] + list(w.get("locations") or []):
        if loc and loc.get("pdf_url") and loc["pdf_url"] not in urls:
            urls.append(loc["pdf_url"])
    return {"title": w.get("title"), "year": w.get("publication_year"), "oa_pdf_urls": urls}


def _pace(host: str, gap: float = PUBLISHER_GAP_SECONDS) -> None:
    """Keep a gap between requests to the same host across calls."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    f = STATE_DIR / "publisher-last.json"
    try:
        state = json.loads(f.read_text())
    except Exception:
        state = {}
    wait = state.get(host, 0) + gap - time.time()
    if wait > 0:
        time.sleep(wait)
    state[host] = time.time()
    f.write_text(json.dumps(state))


def _pdf_candidates(url: str, meta_pdf: Optional[str], doi: Optional[str]) -> list[str]:
    host = urllib.parse.urlparse(url).netloc
    out = []
    if meta_pdf:
        out.append(urllib.parse.urljoin(url, meta_pdf))
    if "ieeexplore.ieee.org" in host:
        m = re.search(r"/document/(\d+)", url)
        if m:
            out.append(f"https://ieeexplore.ieee.org/stampPDF/getPDF.jsp?tp=&arnumber={m.group(1)}")
    if "dl.acm.org" in host and doi:
        out.append(f"https://dl.acm.org/doi/pdf/{doi}")
    if "link.springer.com" in host and doi:
        out.append(f"https://link.springer.com/content/pdf/{doi}.pdf")
    if "arxiv.org" in host:
        m = re.search(r"/abs/([^?#]+)", url)
        if m:
            out.append(f"https://arxiv.org/pdf/{m.group(1)}")
    seen, uniq = set(), []
    for c in out:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
    return uniq


async def _grab_pdf(page, pdf_url: str) -> Optional[bytes]:
    """Navigate to a PDF URL and capture the body before Chrome's viewer eats it."""
    cdp = await page.context.new_cdp_session(page)
    got: dict[str, bytes] = {}

    async def on_paused(e: dict) -> None:
        try:
            headers = e.get("responseHeaders") or []
            is_pdf = any(h["name"].lower() == "content-type" and "pdf" in h["value"].lower() for h in headers)
            if is_pdf and "body" not in got:
                r = await cdp.send("Fetch.getResponseBody", {"requestId": e["requestId"]})
                import base64
                body = base64.b64decode(r["body"]) if r.get("base64Encoded") else r["body"].encode()
                if body[:5] == b"%PDF-":
                    got["body"] = body
        except Exception:
            pass
        try:
            await cdp.send("Fetch.continueRequest", {"requestId": e["requestId"]})
        except Exception:
            pass

    cdp.on("Fetch.requestPaused", lambda e: asyncio.ensure_future(on_paused(e)))
    await cdp.send("Fetch.enable", {"patterns": [{"urlPattern": "*", "resourceType": "Document", "requestStage": "Response"},
                                                 {"urlPattern": "*", "resourceType": "Other", "requestStage": "Response"}]})
    try:
        try:
            await page.goto(pdf_url, wait_until="commit", timeout=45000)
        except Exception:
            pass
        for _ in range(40):
            if "body" in got:
                break
            await page.wait_for_timeout(500)
            if "body" not in got:
                title = await page.title()
                if re.search(r"Just a moment", title or ""):
                    continue
        if "body" not in got:
            # Some sites return the PDF to an in-page fetch but not to navigation.
            try:
                b64 = await page.evaluate(
                    """async u => { const r = await fetch(u, {credentials: 'include'});
                       const b = new Uint8Array(await r.arrayBuffer()); let s = '';
                       for (let i = 0; i < b.length; i += 32768) s += String.fromCharCode(...b.subarray(i, i + 32768));
                       return btoa(s); }""", pdf_url)
                import base64
                body = base64.b64decode(b64)
                if body[:5] == b"%PDF-":
                    got["body"] = body
            except Exception:
                pass
    finally:
        try:
            await cdp.send("Fetch.disable")
            await cdp.detach()
        except Exception:
            pass
    return got.get("body")


async def _paper_browser(endpoint: str, target: str, doi: Optional[str]) -> dict:
    land = f"https://doi.org/{doi}" if doi and not target.startswith("http") else target
    pw, browser, ctx = await _open(endpoint)
    page = await ctx.new_page()
    tried: list[str] = []
    try:
        _pace(urllib.parse.urlparse(land).netloc)
        try:
            await page.goto(land, wait_until="domcontentloaded", timeout=45000)
        except Exception as e:
            return {"pdf": None, "landing": land, "tried": tried, "blocked": f"landing page failed: {str(e)[:200]}"}
        await _settle(page)
        title = await page.title()
        text = await page.locator("body").inner_text()
        problem = _captcha(title, text, page.url)
        if problem:
            return {"pdf": None, "landing": page.url, "tried": tried, "blocked": problem}
        meta = await page.evaluate(
            "() => (document.querySelector('meta[name=citation_pdf_url]') || {}).content || null")
        if not doi:
            doi = await page.evaluate(
                "() => (document.querySelector('meta[name=citation_doi], meta[name=\"dc.identifier\"]') || {}).content || null")
            doi = _doi_of(doi) if doi else None
        landing = page.url
        for cand in _pdf_candidates(landing, meta, doi):
            tried.append(cand)
            body = await _grab_pdf(page, cand)
            if body:
                return {"pdf": body, "landing": landing, "source": cand, "tried": tried, "page_title": title, "doi": doi}
        return {"pdf": None, "landing": landing, "tried": tried, "page_title": title, "doi": doi,
                "blocked": "No PDF came back; the subscription may not cover it."}
    finally:
        await page.close()
        await _close(pw, browser)


def _safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("_")[:120] or "paper"


@app.command()
def paper(
    target: str = typer.Argument(..., help="DOI, doi.org link, or article page URL."),
    out: Optional[str] = typer.Option(None, help="Output PDF path. Default: ~/Downloads/papers/<doi>.pdf."),
) -> None:
    """Save a paper's full-text PDF: open access first, then the publisher through the browser."""
    doi = _doi_of(target)
    meta: dict[str, Any] = {}
    body: Optional[bytes] = None
    source = None
    route = None
    tried: list[str] = []
    if doi:
        meta = _openalex(doi)
        for u in meta.get("oa_pdf_urls", []):
            tried.append(u)
            body = _http_pdf(u)
            if body:
                source, route = u, "open access"
                break
    blocked = None
    if not body and doi and doi.startswith("10.1016/"):
        tried.append("api.elsevier.com (XML full text)")
        xml = _elsevier_xml(doi)
        if xml:
            text, title, paras = _elsevier_text(xml)
            if paras >= 10:
                path = Path(out).expanduser() if out else PAPER_DIR / (_safe_name(doi) + ".txt")
                if path.suffix.lower() == ".pdf":
                    path = path.with_suffix(".txt")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                emit({"file": str(path), "doi": doi, "title": title or meta.get("title"), "year": meta.get("year"),
                      "route": "Elsevier API full text", "source": "api.elsevier.com", "format": "text",
                      "paragraphs": paras, "size_bytes": len(text.encode())},
                     {"next": "Read the text file directly; Elsevier's API gives full text as XML, not a full PDF."})
                return
    if not body:
        with Browser() as endpoint:
            r = asyncio.run(_paper_browser(endpoint, target, doi))
        tried += r.get("tried", [])
        doi = doi or r.get("doi")
        if r.get("pdf"):
            body, source, route = r["pdf"], r["source"], "publisher via browser"
        else:
            blocked = r.get("blocked")
            # A browser-opened OA link can still work when plain HTTP was refused.
    if not body:
        fail("No full-text PDF found",
             why=blocked or "Neither open access copies nor the publisher returned a PDF.",
             hint="Try the article page URL instead of the DOI, or ask the owner to open it once. Tried: " + ", ".join(tried[:6]))
    path = Path(out).expanduser() if out else PAPER_DIR / (_safe_name(doi or target) + ".pdf")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)
    pages = len(re.findall(rb"/Type\s*/Page[^s]", body)) or None
    emit({"file": str(path), "doi": doi, "title": meta.get("title"), "year": meta.get("year"),
          "route": route, "source": source, "size_bytes": len(body), "pages_estimate": pages},
         {"next": "Read it with pdf_extract_text."})


# ---------------------------------------------------------------- shop

# One product page from a Taiwan shop, read for a buying decision: price and
# options, stock, shipping, the seller and the reviews. Called only when the
# owner asks about a product, never on a schedule, one page per call. The tool
# reads; it never clicks a cart, buy or login button.
#
# - momo and PChome 24h: the kilo browser, signed out. Data comes from the
#   page's JSON-LD, the responses the page loads itself and the visible text.
# - Shopee shows products only when signed in, so its page opens as a
#   background tab in the owner's signed-in Safari on the Mac (over SSH and
#   AppleScript). The tool reads the page text only, no cookies and no API
#   calls, and closes only the tab it opened.
# - Taobao and Tmall items go through the same path as web_read.

SHOP_GAP_SECONDS = int(os.environ.get("WEB_SHOP_GAP", "10"))
SHOPEE_GAP_SECONDS = int(os.environ.get("WEB_SHOPEE_GAP", "30"))
SAFARI_SSH = os.environ.get("WEB_SAFARI_SSH", "workbench")
SHOP_SITES_TEXT = "momo, PChome 24h, Shopee, Taobao or Tmall"
LOW_STARS = {"oneStar": 1, "twoStars": 2, "threeStars": 3}


def shop_target(url: str) -> tuple[str, str, str]:
    """Site, canonical URL and product id. Only known shops; the URL is rebuilt from the id."""
    u = urllib.parse.urlparse(url.strip())
    host = (u.hostname or "").lower()
    q = urllib.parse.parse_qs(u.query)
    if host.endswith("momoshop.com.tw"):
        m = re.search(r"/product/(\d+)", u.path)
        gid = (q.get("i_code") or [m.group(1) if m else ""])[0]
        if re.fullmatch(r"\d{4,12}", gid):
            return "momo", f"https://www.momoshop.com.tw/goods/GoodsDetail.jsp?i_code={gid}", gid
    if host == "24h.pchome.com.tw":
        m = re.match(r"/prod/([A-Z0-9]{4,8}-[A-Z0-9]{6,12})", u.path)
        if m:
            return "pchome", f"https://24h.pchome.com.tw/prod/{m.group(1)}", m.group(1)
    if host in ("shopee.tw", "www.shopee.tw"):
        m = re.search(r"-i\.(\d+)\.(\d+)", u.path) or re.match(r"/product/(\d+)/(\d+)", u.path)
        if m:
            return "shopee", f"https://shopee.tw/product/{m.group(1)}/{m.group(2)}", f"{m.group(1)}.{m.group(2)}"
    if TAOBAO_ITEM.match(url.strip()):
        return "taobao", url.strip(), ""
    fail(f"Not a product page of {SHOP_SITES_TEXT}",
         hint="Pass a product URL, for example one from the shop MCP search. Use web_read for other pages.")
    raise AssertionError


def _num(s: Any) -> Optional[float]:
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(s or ""))
    return float(m.group(0).replace(",", "")) if m else None


def _int(s: Any) -> Optional[int]:
    n = _num(s)
    return int(n) if n is not None else None


def _after(text: str, label: str, span: int = 40) -> Optional[str]:
    """The first line of text after a label, for 'label\\nvalue' layouts."""
    m = re.search(re.escape(label) + r"\s*\n?\s*([^\n]{1," + str(span) + r"})", text)
    return m.group(1).strip() if m else None


def _ld_products(lds: list[str]) -> list[dict]:
    out = []
    for raw in lds:
        try:
            j = json.loads(raw)
        except Exception:
            continue
        nodes = j if isinstance(j, list) else (j.get("@graph") or [j])
        out += [n for n in nodes if isinstance(n, dict) and n.get("@type") in ("Product", "ProductGroup")]
    return out


def _ld_offer(node: dict) -> dict:
    o = node.get("offers") or {}
    return (o[0] if o else {}) if isinstance(o, list) else o


def _ld_variants(p: dict) -> list[dict]:
    out = []
    for v in p.get("hasVariant") or [p]:
        o = _ld_offer(v)
        prop = v.get("additionalProperty") or {}
        name = prop.get("value") if isinstance(prop, dict) else None
        out.append({"name": name or v.get("name"), "price": _num(o.get("price")),
                    "in_stock": None if not o.get("availability") else "InStock" in str(o.get("availability"))})
    return out


def _ld_shipping(p: dict) -> list[dict]:
    o = _ld_offer((p.get("hasVariant") or [p])[0])
    ship = o.get("shippingDetails") or []
    ship = ship if isinstance(ship, list) else [ship]
    return [{"label": s.get("shippingLabel"), "fee": _num((s.get("shippingRate") or {}).get("value"))} for s in ship]


def momo_reviews(head: dict, recent: list[dict], low: list[dict]) -> dict:
    info = head.get("goodsHeaderInfo") or {}
    stars = {}
    for f in head.get("filterList") or []:
        n = {"fiveStars": 5, "fourStars": 4, "threeStars": 3, "twoStars": 2, "oneStar": 1}.get(f.get("type"))
        if n:
            stars[str(n)] = _int(f.get("count")) or 0

    def quote(c: dict) -> dict:
        return {"date": c.get("date"), "stars": _int(c.get("score")), "text": _clean(c.get("comment") or "")[:400],
                "reply": _clean(c.get("replyContent") or "")[:200] or None}

    return {"count": _int(info.get("commentCount")), "average": _num(info.get("commentAvg")), "stars": stars,
            "scores": {s.get("title"): _num(s.get("value")) for s in info.get("scoreInfo") or []},
            "recent": [quote(c) for c in recent if c.get("comment")][:8],
            "low": [quote(c) for c in low if c.get("comment")][:8]}


MOMO_COMMENTS = "eccapi.momoshop.com.tw/user/getGoodsCommentList"
# The same request the page sends when a star filter is clicked.
MOMO_LOW_JS = r"""
async ([code, type]) => {
  const r = await fetch('https://eccapi.momoshop.com.tw/user/getGoodsCommentList', {
    method: 'POST', headers: {'content-type': 'application/json', 'version': '999999'},
    body: JSON.stringify({host: 'momoshop', goodsCode: code, custNo: '', filterType: 'total', multiFilterType: [type], curPage: 1})});
  return r.ok ? await r.json() : null;
}
"""
LD_JS = "() => [...document.querySelectorAll('script[type=\"application/ld+json\"]')].map(s => s.textContent)"


async def _momo(page, url: str, gid: str) -> dict:
    got: dict[str, Any] = {}

    async def on_resp(r):
        for key in ("getGoodsRealTimeInfo", "getGoodsCommentList"):
            if key in r.url and key not in got and r.status == 200:
                try:
                    got[key] = await r.json()
                except Exception:
                    pass

    page.on("response", on_resp)
    _pace("shop-momo", SHOP_GAP_SECONDS)
    resp = await page.goto(url, wait_until="domcontentloaded", timeout=45000)
    if resp and resp.status == 403:
        return {"blocked": "momo answered 403 (its bot wall). Try again later."}
    for _ in range(6):  # the comment list loads when the page scrolls to it
        await page.mouse.wheel(0, 1600)
        await page.wait_for_timeout(600)
        if "getGoodsCommentList" in got:
            break
    await page.wait_for_timeout(800)
    text = _clean(await page.locator("body").inner_text())
    problem = _captcha(await page.title(), text, page.url)
    if problem:
        return {"blocked": problem}
    products = _ld_products(await page.evaluate(LD_JS))
    if not products:
        return {"blocked": "momo returned a page without product data; the product may be gone."}
    p = products[0]
    head = got.get("getGoodsCommentList") or {}
    low: list[dict] = []
    counts = {f.get("type"): _int(f.get("count")) or 0 for f in head.get("filterList") or []}
    for t in LOW_STARS:
        if counts.get(t):
            j = await page.evaluate(MOMO_LOW_JS, [gid, t])
            low += (j or {}).get("goodsCommentList") or []
    rt = (got.get("getGoodsRealTimeInfo") or {}).get("rtnGoodsData") or {}
    variants = _ld_variants(p)
    stock = re.search(r"庫存[^\n]{0,12}(?:\n[^\n]{1,8})?", text)
    sale = _after(text, "限時折後價") or _after(text, "折後價")
    price = _num(sale) or (variants[0]["price"] if variants else None)
    return {
        "title": p.get("name"),
        "brand": (p.get("brand") or {}).get("name") if isinstance(p.get("brand"), dict) else p.get("brand"),
        "price": price,
        "list_price": _num(_after(text, "市售價")),
        "variants": variants,
        "stock": stock.group(0).replace("\n", " ") if stock else None,
        "limit": rt.get("purchaseText") or None,
        "delivery": rt.get("goodsPaymentDescription") or None,
        "shipping": _ld_shipping(p),
        "seller": {"name": "momo購物網", "rating": None, "response_rate": None, "years": None, "followers": None},
        "reviews": momo_reviews(head, head.get("goodsCommentList") or [], low),
        "notes": ["momo shows no seller rating, response rate or follower count."],
    }


def pchome_quotes(text: str) -> list[dict]:
    """Reviews listed on a PChome page: name, option, date, likes, then the text, which may be empty."""
    i = text.find("附圖片評價")
    block = text[i + len("附圖片評價"):] if i >= 0 else ""
    ends = [k for k in (block.find("搜尋更多"), block.find("商品詳情")) if k > 0]
    out: list[dict] = []
    cur: Optional[dict] = None
    for ln in (x.strip() for x in block[:min(ends) if ends else len(block)].split("\n")):
        if not ln:
            continue
        if re.fullmatch(r".{1,12}\*\*", ln):
            cur = {"date": None, "stars": None, "option": None, "text": ""}
            out.append(cur)
        elif cur is None:
            continue
        elif ln.startswith("規格：") and not cur["date"]:
            cur["option"] = ln[len("規格："):]
        elif re.fullmatch(r"\d{4}/\d{2}/\d{2}", ln) and not cur["date"]:
            cur["date"] = ln
        elif re.fullmatch(r"\d+|\.\.\.", ln):
            continue  # likes and page numbers
        else:
            cur["text"] = (cur["text"] + "\n" + ln).strip()[:400]
    return [q for q in out if q["text"]][:8]


def pchome_reviews(text: str) -> dict:
    """Count, average and the share of each star from a PChome page after its review tab opened."""
    i = text.find("商品評價")
    block = text[i:i + 400] if i >= 0 else ""
    stars = {s: int(pct) for s, pct in re.findall(r"\n([1-5])\.0\n(\d+)%", block)}
    m = re.search(r"共\s*([\d,]+)\s*則評價", block)
    avg = re.search(r"商品評價\s*\n([0-5]\.\d)", block)
    return {"count": _int(m.group(1)) if m else None, "average": float(avg.group(1)) if avg else None,
            "stars_percent": stars, "recent": [], "low": []}


async def _pchome_sort(page, current: str, to: str) -> Optional[str]:
    """Pick another order in the review list; returns the page text, or None when it is not there."""
    try:
        await page.get_by_text(current, exact=True).first.click(timeout=4000)
        await page.wait_for_timeout(600)
        await page.get_by_text(to, exact=True).first.click(timeout=4000)
        await page.wait_for_timeout(2500)
        return _clean(await page.locator("body").inner_text())
    except Exception:
        return None


def _pchome_button(pid: str) -> Optional[dict]:
    url = (f"https://ecapi-cdn.pchome.com.tw/ecshop/prodapi/v2/prod/button&id={pid}"
           "&fields=Id,Price,Qty,ButtonType,SaleStatus")
    j = _http_json(url)
    return j[0] if isinstance(j, list) and j else None


async def _pchome(page, url: str, pid: str) -> dict:
    _pace("shop-pchome", SHOP_GAP_SECONDS)
    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(2500)
    try:
        await page.get_by_text("則評價").first.click(timeout=5000)
        await page.wait_for_timeout(2500)
    except Exception:
        pass
    text = _clean(await page.locator("body").inner_text())
    problem = _captcha(await page.title(), text, page.url)
    if problem:
        return {"blocked": problem}
    products = _ld_products(await page.evaluate(LD_JS))
    p = products[0] if products else {}
    btn = _pchome_button(pid) or {}
    price = btn.get("Price") or {}
    sale = _num(_after(text, "折扣價"))
    regular = _num(_after(text, "網路價")) or _num(price.get("P"))
    ship = re.search(r"配送資訊\n(.{0,400}?)\n(?:ＳＳＤ|[^\n]*Top 30|付款方式)", text, re.S)
    reviews = pchome_reviews(text)
    notes = ["PChome 24h sells this itself and shows no seller rating.",
             "PChome shows each review's stars only as an icon: low holds the reviews it ranks lowest, without stars."]
    newest = await _pchome_sort(page, "最相關", "最新")
    reviews["recent"] = pchome_quotes(newest or text)
    if not newest:
        notes.append("The newest-first order was not found; recent holds PChome's most relevant reviews.")
    if any(reviews["stars_percent"].get(s, 0) > 0 for s in "123"):
        lowest = await _pchome_sort(page, "最新" if newest else "最相關", "最低分")
        reviews["low"] = pchome_quotes(lowest) if lowest else []
    return {
        "title": p.get("name") or await page.title(),
        "brand": (p.get("brand") or {}).get("name") if isinstance(p.get("brand"), dict) else p.get("brand"),
        "price": sale or regular,
        "list_price": regular if sale and regular and regular > sale else
        (_num(price.get("M")) if (_num(price.get("M")) or 0) > (regular or 0) else None),
        "variants": _ld_variants(p) if p.get("hasVariant") else [],
        "stock": (f"{btn.get('Qty')} left" if btn.get("ButtonType") == "ForSale" else btn.get("ButtonType")) if btn else None,
        "limit": None,
        "delivery": _after(text, "配送資訊"),
        "shipping": [{"label": line.strip(), "fee": None} for line in (ship.group(1).split("\n") if ship else [])
                     if re.search(r"運|到貨|取貨", line)],
        "seller": {"name": "PChome 24h", "rating": None, "response_rate": None, "years": None, "followers": None},
        "reviews": reviews,
        "notes": notes,
    }


# AppleScript for the owner's Safari on the Mac, sent on stdin; values come in argv.
SAFARI_OPEN = r"""
on run argv
  tell application "Safari"
    if (count of windows) = 0 then error "Safari has no open window"
    tell window 1 to make new tab at end of tabs with properties {URL:(item 1 of argv)}
  end tell
end run
"""
# Find the last tab whose URL holds the item id (the one just opened, at the end),
# then run JavaScript in it, or close it.
SAFARI_TAB = r"""
on run argv
  set itemKey to item 1 of argv
  set act to item 2 of argv
  tell application "Safari"
    set found to missing value
    repeat with t in tabs of window 1
      if (URL of t) contains itemKey then set found to t
    end repeat
    if found is missing value then return "NO_TAB"
    if act is "close" then
      close found
      return "closed"
    end if
    return do JavaScript (item 3 of argv) in found
  end tell
end run
"""
SHOPEE_READ_JS = (
    "JSON.stringify({url: location.href, title: document.title, ready: document.readyState,"
    " ld: [...document.querySelectorAll('script[type=\"application/ld+json\"]')].map(s => s.textContent),"
    " text: document.body ? document.body.innerText.slice(0, 40000) : ''})"
)
SHOPEE_SCROLL_JS = "window.scrollBy(0, 1400); String(document.body.scrollHeight)"


def _safari(script: str, *args: str, timeout: int = 30) -> str:
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", SAFARI_SSH, "osascript", "-"]
    cmd += [shlex_quote(a) for a in args]
    r = subprocess.run(cmd, input=script, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        fail("Safari on the Mac did not answer", why=(r.stderr or r.stdout).strip()[-300:] or None,
             hint=f"Check `ssh {SAFARI_SSH}`, and that Safari allows JavaScript from Apple Events (Develop menu).")
    return r.stdout.strip()


def shlex_quote(s: str) -> str:
    import shlex
    return shlex.quote(s)


def shopee_body(text: str, title: Optional[str]) -> str:
    """Drop the Shopee page header: it holds the signed-in account name, the search
    history and the cart count. The body starts at the product title in the breadcrumb.
    Without a known anchor nothing is returned, so the header never leaks."""
    flat = re.sub(r"\s+", " ", title or "").strip()
    if flat:
        for line in re.finditer(r"[^\n]+", text):
            if re.sub(r"\s+", " ", line.group()).strip() == flat:
                return text[line.start():]
    i = text.find("\n分享:")
    if i >= 0:
        j = text.rfind("\n", 0, i)
        return text[j + 1:] if j >= 0 else text[i + 1:]
    return ""


SHOPEE_ONLINE = re.compile(r"^(在線上|.*前上線)$")


def shopee_count(s: Optional[str]) -> Optional[int]:
    """Shopee counts: '4,771', '2.7萬' or '1.2k'."""
    m = re.match(r"([\d,.]+)\s*(萬|千|k|K)?", (s or "").strip())
    if not m:
        return None
    n = float(m.group(1).replace(",", ""))
    return int(round(n * {"萬": 10000, "千": 1000, "k": 1000, "K": 1000}.get(m.group(2) or "", 1)))


def shopee_seller(body: str) -> dict:
    """The shop card: name, online status, then label and value lines."""
    out: dict = {"name": None, "rating": None, "response_rate": None, "years": None, "followers": None,
                 "ratings": None, "products": None, "response_time": None}
    i = body.find("\n聊聊\n查看賣場")
    if i < 0:
        return out
    above = body[:i].split("\n")
    while above and (not above[-1].strip() or SHOPEE_ONLINE.match(above[-1].strip())):
        above.pop()
    out["name"] = above[-1].strip() if above else None
    lines = [x.strip() for x in body[i:i + 400].split("\n") if x.strip()]

    def val(label: str) -> Optional[str]:
        return lines[lines.index(label) + 1] if label in lines[:-1] else None

    out["ratings"] = shopee_count(val("商品評價"))
    out["response_rate"] = val("聊聊回應率")
    years = re.match(r"(\d+)\s*年", val("加入時間") or "")
    out["years"] = int(years.group(1)) if years else None
    out["products"] = shopee_count(val("商品"))
    out["response_time"] = val("回應速度")
    out["followers"] = shopee_count(val("粉絲"))
    return out


SHOPEE_REVIEW_HEAD = re.compile(r"\n(\S+\*{3,}\S*)\n(\d{4}-\d{2}-\d{2} \d{2}:\d{2})(?: \| ([^\n]*))?\n")


def shopee_reviews(body: str) -> dict:
    """The review block: average, star counts and the reviews on the first page.
    Each review's stars are only icons, so stars stays None."""
    m = re.search(r"商品評價\n([\d.]+)/5\n([^\n]*)", body)
    out: dict = {"average": None, "stars": {}, "recent": [], "low": []}
    if not m:
        return out
    out["average"] = _num(m.group(1))
    out["stars"] = {n: int(c) for n, c in re.findall(r"(\d) 星 \((\d+)\)", m.group(2))}
    block = body[m.end():m.end() + 8000]
    stop = min([k for k in (block.find(s) for s in ("\n逛逛賣場其他好物", "\n你可能感興趣的商品", "\n你可能也喜歡")) if k >= 0] or [len(block)])
    block = "\n" + block[:stop]
    heads = list(SHOPEE_REVIEW_HEAD.finditer(block))
    for n, h in enumerate(heads):
        end = heads[n + 1].start() if n + 1 < len(heads) else len(block)
        rest = [x.strip() for x in block[h.end():end].split("\n") if x.strip()]
        rest = [x for x in rest if x not in ("有幫助的評價",) and not x.isdigit()]
        scores = [x for x in rest if re.match(r"^[^:：]{1,6}[:：] ", x)]
        words = [x for x in rest if x not in scores and not x.startswith("賣家回覆")]
        reply = next((x for x in rest if x.startswith("賣家回覆")), None)
        out["recent"].append({"date": h.group(2), "stars": None, "option": h.group(3),
                              "scores": scores or None, "text": "\n".join(words)[:400] or None,
                              "reply": reply[:200] if reply else None})
    out["recent"] = out["recent"][:8]
    return out


def shopee_sections(body: str) -> dict:
    """Cut the page body (header already dropped) into the parts a buyer reads."""
    def cut(start: re.Pattern, stops: tuple[str, ...], size: int) -> Optional[str]:
        m = start.search(body)
        if not m:
            return None
        part = body[m.start():m.start() + size]
        ends = [k for k in (part.find(s) for s in stops) if k > 0]
        return part[:min(ends)] if ends else part
    return {
        "product": body[:2500] or None,
        "seller": cut(re.compile(r"聊聊\n查看賣場"), ("商品規格", "商品詳情"), 800),
        "reviews": cut(re.compile(r"商品評價\n[\d.]+/5"), ("逛逛賣場其他好物", "你可能感興趣的商品", "你可能也喜歡"), 5000),
    }


def shopee_list_price(body: str) -> Optional[float]:
    m = re.search(r"\n\$([\d,]+)\n\$([\d,]+)\n\d+(?:\.\d+)?折", body[:3000])
    return _num(m.group(2).replace(",", "")) if m else None


def _shopee(url: str, key: str) -> dict:
    item = key.split(".")[1]
    _pace("shop-shopee", SHOPEE_GAP_SECONDS)
    _safari(SAFARI_OPEN, url)
    data: dict = {}
    try:
        for i in range(30):  # wait for load at a human pace, then scroll down to the reviews
            time.sleep(2)
            raw = _safari(SAFARI_TAB, item, "js", SHOPEE_READ_JS if i % 2 else SHOPEE_SCROLL_JS)
            if raw == "NO_TAB":
                fail("The Safari tab was not found", hint="The page may have redirected away from the product.")
            if i % 2 and raw:
                data = json.loads(raw)
                if "/buyer/login" in data.get("url", ""):
                    return {"blocked": "Shopee sent Safari to its sign-in page. Ask the owner to sign in to Shopee in Safari once."}
                if "/verify/" in data.get("url", ""):
                    return {"blocked": "Shopee asked Safari to pass a check. Ask the owner to open Shopee in Safari and pass it once."}
                if data.get("ready") == "complete" and "商品評價" in data.get("text", "") and i >= 7:
                    break
    finally:
        _safari(SAFARI_TAB, item, "close")
    text = _clean(data.get("text") or "")
    products = _ld_products(data.get("ld") or [])
    p = products[0] if products else {}
    rating = p.get("aggregateRating") or {}
    title = p.get("name") or data.get("title")
    body = shopee_body(text, p.get("name"))
    reviews = shopee_reviews(body)
    notes = ["Shopee shows each review's stars only as an icon: recent has no stars and low stays empty."]
    if not body:
        notes.append("The product title was not found in the page, so the page text was dropped.")
    return {
        "title": title,
        "brand": (p.get("brand") or {}).get("name") if isinstance(p.get("brand"), dict) else p.get("brand"),
        "price": _num(_ld_offer(p).get("price") or _ld_offer(p).get("lowPrice")),
        "list_price": shopee_list_price(body),
        "variants": _ld_variants(p) if p.get("hasVariant") else [],
        "stock": None, "limit": None, "delivery": None, "shipping": [],
        "seller": shopee_seller(body),
        "reviews": {"count": _int(rating.get("ratingCount") or rating.get("reviewCount")),
                    "average": _num(rating.get("ratingValue")) or reviews["average"],
                    "stars": reviews["stars"], "recent": reviews["recent"], "low": []},
        "sections": shopee_sections(body),
        "notes": notes,
    }


async def _browse(endpoint: str, site: str, url: str, key: str) -> dict:
    pw, browser, ctx = await _open(endpoint)
    page = await ctx.new_page()
    try:
        return await (_momo(page, url, key) if site == "momo" else _pchome(page, url, key))
    finally:
        await page.close()
        await _close(pw, browser)


@app.command()
def shop(
    url: str = typer.Argument(..., help="Product URL on momo, PChome 24h, Shopee, Taobao or Tmall."),
) -> None:
    """Read one product page for a buying decision: price, options, stock, shipping, seller and reviews."""
    site, canon, key = shop_target(url)
    if site == "taobao":
        with Browser() as endpoint:
            data = asyncio.run(_read_taobao(endpoint, canon, 6000))
        emit({"site": site, "url": canon, **data})
        return
    if site == "shopee":
        if os.environ.get("WEB_SHOP_SHOPEE") != "1":
            emit({"site": site, "url": canon, "blocked": "Shopee reading is off until the owner allows it (WEB_SHOP_SHOPEE=1): it uses the owner's signed-in Safari on the Mac."})
            return
        data = _shopee(canon, key)
    else:
        with Browser() as endpoint:
            data = asyncio.run(_browse(endpoint, site, canon, key))
    emit({"site": site, "url": canon, "blocked": None, **data})


if __name__ == "__main__":
    app()
