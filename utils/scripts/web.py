#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["typer", "playwright==1.56.0"]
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


async def _tb_page(page, url: str, want: tuple[str, ...], seconds: float = 20) -> dict[str, dict]:
    """Load url once and collect the first successful mtop response per api name."""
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
TAOBAO_SORT = {"default": None, "sales": "sale-desc", "price-asc": "price-asc", "price-desc": "price-desc"}


async def _search_taobao(endpoint: str, query: str, limit: int, sort: str) -> dict:
    params = {"q": query, "page": "1", "tab": "all"}
    if TAOBAO_SORT.get(sort):
        params["sort"] = TAOBAO_SORT[sort]
    url = "https://s.taobao.com/search?" + urllib.parse.urlencode(params)
    pw, browser, ctx = await _open(endpoint)
    page = await ctx.new_page()
    try:
        got = await _tb_page(page, url, (SEARCH_API,))
        problem = await _tb_blocked(page)
        if problem:
            fail(problem, hint="Taobao rate limits signed-in pages. Wait 15 minutes or ask the owner to pass the slider once in the kilo browser.")
        j = got.get(SEARCH_API)
        if not j:
            fail("Taobao search returned no result list", why="; ".join(got.get("_bad") or []) or None,
                 hint="Check that the kilo browser is still signed in to Taobao.")
        data = j.get("data") or {}
        items = taobao_items(data)
        info = data.get("mainInfo") or {}
        return {"query": query, "source": "s.taobao.com", "url": url, "sort": sort,
                "total_pages": info.get("totalPage"), "results": items[:limit]}
    finally:
        await page.close()
        await _close(pw, browser)


async def _search(endpoint: str, query: str, scope: str, limit: int, lang: str) -> dict:
    q = f"{query} {SHOP_SITES}" if scope == "shop" else query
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
        return {"query": q, "results": uniq[:limit], "ai_overview": overview}
    finally:
        await page.close()
        await _close(pw, browser)


@app.command()
def search(
    query: str = typer.Argument(..., help="Search words."),
    scope: str = typer.Option("web", help="web; taobao for Taobao's own signed-in search; shop for Google limited to Taobao, Tmall and 1688."),
    limit: int = typer.Option(10, help="Maximum results."),
    lang: str = typer.Option("zh-TW", help="Interface language for Google (hl)."),
    sort: str = typer.Option("default", help="taobao scope only: default, sales, price-asc or price-desc."),
) -> None:
    """Search Google, or Taobao itself, in the real browser."""
    if scope not in ("web", "shop", "taobao"):
        fail(f"Unknown scope: {scope}", hint="Use web, taobao or shop.")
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


if __name__ == "__main__":
    app()
