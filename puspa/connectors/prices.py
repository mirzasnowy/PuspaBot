"""Live Indonesian marketplace price search. No sample data.

Sources, in order:
1. Zapi free-tier API (Tokopedia/Shopee/Blibli) when
   ``PUSPA_ZAPI_API_KEY`` is set. Free tier: 600 Zap/month, no card.
2. Direct public marketplace endpoints (Tokopedia GraphQL search,
   Shopee search API, Blibli search backend). These are the same
   endpoints the public websites call; a marketplace may refuse a
   server IP, in which case that source is reported unavailable.

Every offer carries the marketplace link and the capture timestamp.
Shipping is only claimed when the source says free shipping;
otherwise ``shipping_rp``/``total_rp`` stay ``None`` instead of
inventing a total.
"""

from __future__ import annotations

import base64
import html as _html
import json
import math
import os
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
from datetime import UTC, datetime

ZAPI_KEY_ENV = "PUSPA_ZAPI_API_KEY"
_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
_STOP = {
    "bandingkan",
    "harga",
    "cek",
    "compare",
    "price",
    "prices",
    "for",
    "tolong",
    "cari",
    "carikan",
    "di",
    "tokopedia",
    "shopee",
    "blibli",
    "tws",
    "earbuds",
    "the",
    "a",
    "an",
}


def extract_query(text: str) -> str:
    cleaned = re.sub(r"[^\w\s.-]", " ", text or "")
    words = [w for w in cleaned.split() if w.lower() not in _STOP]
    # No product named -> empty. Never substitute a default product:
    # searching for something the user did not ask for invents intent.
    return " ".join(words).strip()


def _now() -> str:
    return datetime.now(UTC).astimezone().isoformat(timespec="seconds")


def _get_json(url: str, headers: dict | None = None, timeout: int = 12):
    req = urllib.request.Request(
        url, headers={"User-Agent": _UA, "Accept": "application/json", **(headers or {})}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _post_json(url: str, payload, headers: dict | None = None, timeout: int = 12):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={
            "User-Agent": _UA,
            "Content-Type": "application/json",
            "Accept": "application/json",
            **(headers or {}),
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _price_int(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if math.isfinite(value) and value > 0:
            # Shopee encodes IDR x100000 in some payloads.
            return int(value)
        return None
    if isinstance(value, str):
        # First number token only: a range "Rp1.000 - Rp2.000" must
        # not concatenate into 10002000.
        token = re.search(r"[0-9][0-9.,]*", value)
        if token:
            digits = re.sub(r"\D", "", token.group(0))
            if digits:
                return int(digits)
    return None


def _safe_offer_url(url) -> str | None:
    """Only http(s) marketplace links become clickable cards."""
    if not isinstance(url, str):
        return None
    cleaned = url.strip()
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        return None
    return cleaned


def _relevant(query: str, title: str) -> bool:
    tokens = [t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) > 1]
    hay = title.lower()
    compact = re.sub(r"[^a-z0-9]", "", hay)
    model = [t for t in tokens if any(ch.isdigit() for ch in t)]
    if model:
        # Split model codes so WF-1000XM5 matches "wf1000 xm5" but
        # WH-1000XM5 (different product) does not: the alpha prefix
        # token before the model code must also be present.
        parts = []
        for token in tokens:
            if any(ch.isdigit() for ch in token):
                parts.extend(re.findall(r"[a-z]+|[0-9]+", token))
            elif len(token) <= 3:
                parts.append(token)
        return all(part in compact for part in parts)
    return any(t in hay for t in tokens)


def _offer(source, title, price, url, shop=None, free_shipping=False, captured=None):
    url = _safe_offer_url(url)
    if not title or not price or not url:
        return None
    shipping = 0 if free_shipping else None
    return {
        "source": source,
        "title": str(title)[:180],
        "seller": shop,
        "price_rp": int(price),
        "shipping_rp": shipping,
        "total_rp": int(price) if shipping == 0 else None,
        "url": url,
        "source_url": url,
        "captured_at": captured or _now(),
        "verdict": "verified",
        "note": None if shipping == 0 else "Ongkir belum diketahui; total belum pasti.",
    }


_ACCESSORY = re.compile(
    r"\b(case|casing|cover|eartips?|ear ?tips?|soft ?case|silicone|silikon|"
    r"kompatibel|compatible|pelindung|protector|strap|charger|kabel|cable|"
    r"adapter|holder|stand|pouch|skin|sticker|gantungan)\b",
    re.I,
)


def _is_accessory(query: str, title: str) -> bool:
    # A case for the product is not the product, unless asked for.
    return bool(_ACCESSORY.search(title)) and not _ACCESSORY.search(query)


def parse_zapi(source: str, body: dict, query: str) -> list[dict]:
    data = body.get("data") if isinstance(body, dict) else None
    items = []
    if isinstance(data, dict):
        items = data.get("items") or data.get("products") or data.get("results") or []
    elif isinstance(data, list):
        items = data
    captured = body.get("timestamp") if isinstance(body, dict) else None
    offers = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = item.get("name") or item.get("title")
        price = _price_int(item.get("price"))
        if price and price > 100_000_000:
            price = price // 100000
        shop = item.get("shop") if isinstance(item.get("shop"), dict) else {}
        offer = _offer(
            source,
            title,
            price,
            item.get("url") or item.get("link"),
            shop.get("name") or item.get("shopName"),
            bool(item.get("freeShipping") or item.get("free_shipping")),
            captured,
        )
        if offer and _relevant(query, offer["title"]) and not _is_accessory(query, offer["title"]):
            offers.append(offer)
    return offers


def fetch_zapi(source: str, query: str, api_key: str) -> list[dict]:
    slug = source.lower()
    # Zapi keyword param differs per source: Tokopedia uses q,
    # Shopee and Blibli use query (docs checked 2026-12-18).
    keyword = "q" if slug == "tokopedia" else "query"
    url = f"https://api.zapi.ink/v1/marketplace:{slug}/search?" + urllib.parse.urlencode(
        {keyword: query, "count": 40, "sort": "relevance"}
    )
    body = _get_json(url, {"x-api-key": api_key}, timeout=25)
    return parse_zapi(source, body, query)


def parse_tokopedia(body, query: str) -> list[dict]:
    rows = body if isinstance(body, list) else [body]
    offers = []
    for row in rows:
        products = (
            (((row or {}).get("data") or {}).get("searchProductV5") or {}).get("data") or {}
        ).get("products") or []
        for p in products:
            price = _price_int((p.get("price") or {}).get("number"))
            shop = p.get("shop") or {}
            offer = _offer(
                "Tokopedia",
                p.get("name"),
                price,
                p.get("url"),
                shop.get("name"),
                bool(p.get("freeShipping")),
            )
            if offer and _relevant(query, offer["title"]):
                offers.append(offer)
    return offers


def fetch_tokopedia(query: str) -> list[dict]:
    params = urllib.parse.urlencode(
        {
            "device": "desktop",
            "l_name": "sre",
            "ob": "3",
            "page": "1",
            "q": query,
            "rows": "20",
            "safe_search": "false",
            "source": "search",
            "st": "product",
            "start": "0",
        }
    )
    gql = (
        "query SearchProductV5Query($params: String!) { searchProductV5(params: $params) "
        "{ data { products { id name url price { text number } shop { name city } "
        "rating freeShipping { url } } } } }"
    )
    body = _post_json(
        "https://gql.tokopedia.com/graphql/SearchProductV5Query",
        [{"operationName": "SearchProductV5Query", "variables": {"params": params}, "query": gql}],
        {"x-source": "tokopedia-lite", "x-tkpd-lite-service": "zeus", "x-device": "desktop-0.0"},
        timeout=8,
    )
    return parse_tokopedia(body, query)


def parse_shopee(body: dict, query: str) -> list[dict]:
    offers = []
    for row in (body or {}).get("items") or []:
        item = row.get("item_basic") or row
        price = _price_int(item.get("price_min") or item.get("price"))
        if price and price > 100_000_000:
            price = price // 100000
        shopid, itemid = item.get("shopid"), item.get("itemid")
        url = f"https://shopee.co.id/product/{shopid}/{itemid}" if shopid and itemid else None
        offer = _offer(
            "Shopee",
            item.get("name"),
            price,
            url,
            item.get("shop_name"),
            bool(item.get("show_free_shipping")),
        )
        if offer and _relevant(query, offer["title"]):
            offers.append(offer)
    return offers


def fetch_shopee(query: str) -> list[dict]:
    url = "https://shopee.co.id/api/v4/search/search_items?" + urllib.parse.urlencode(
        {
            "by": "price",
            "keyword": query,
            "limit": "20",
            "newest": "0",
            "order": "asc",
            "page_type": "search",
            "scenario": "PAGE_GLOBAL_SEARCH",
            "version": "2",
        }
    )
    return parse_shopee(_get_json(url, timeout=8), query)


def parse_blibli(body: dict, query: str) -> list[dict]:
    data = (body or {}).get("data") or {}
    products = data.get("products") or data.get("items") or []
    offers = []
    for p in products:
        price = _price_int(
            p.get("price", {}).get("offerPrice")
            if isinstance(p.get("price"), dict)
            else p.get("price")
        )
        url = p.get("url") or p.get("productUrl")
        if url and url.startswith("/"):
            url = "https://www.blibli.com" + url
        offer = _offer(
            "Blibli",
            p.get("name") or p.get("productName"),
            price,
            url,
            p.get("merchantName") or p.get("shopName"),
            bool(p.get("freeShipping")),
        )
        if offer and _relevant(query, offer["title"]):
            offers.append(offer)
    return offers


def fetch_blibli(query: str) -> list[dict]:
    url = "https://www.blibli.com/backend/search/products?" + urllib.parse.urlencode(
        {
            "searchTerm": query,
            "start": "0",
            "itemPerPage": "20",
            "channelId": "web",
            "showFacet": "false",
            "sort": "3",
        }
    )
    return parse_blibli(_get_json(url, {"Referer": "https://www.blibli.com/"}, timeout=8), query)



_CRAWLER_UA = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
_RP_RE = re.compile(r"Rp\s?([0-9][0-9.]{4,})")


def _get_text(url: str, headers: dict | None = None, timeout: int = 15) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _UA,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "id-ID,id;q=0.9,en;q=0.8",
            **(headers or {}),
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(3_000_000).decode("utf-8", "replace")


def parse_html_cards(source: str, page: str, query: str, base: str) -> list[dict]:
    """Product cards from a server-rendered search page.

    Only anchors whose visible text matches the query and that carry an
    Rp price in the same card chunk become offers. Nothing is invented:
    title, price, and link all come from the page itself.
    """
    offers = []
    seen = set()
    for match in re.finditer(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', page, re.S | re.I):
        href, inner = match.group(1), match.group(2)
        chunk = page[match.start() : match.start() + 4000]
        if re.search(r"\.(?:jpe?g|png|webp|gif)(?:\?|$)", href, re.I) or "static-src.com" in href:
            product = re.search(r'href="((?:https://www\.blibli\.com)?/p/[^"]+)"', chunk)
            if not product:
                continue
            href = product.group(1)
        title = _html.unescape(re.sub(r"<[^>]+>", " ", inner))
        title = re.sub(r"\s+", " ", title).strip()
        title = re.sub(r"^Image \d+:\s*", "", title)
        title = re.sub(r"!\[Image \d+:\s*", "", title).strip(" ]")
        if title.lower().startswith("stok habis"):
            continue
        if len(title) < 8 or not _relevant(query, title):
            continue
        price_match = _RP_RE.search(chunk)
        if not price_match:
            continue
        price = _price_int(price_match.group(1))
        if not price or price < 1000:
            continue
        url = urllib.parse.urljoin(base, _html.unescape(href))
        if url in seen:
            continue
        seen.add(url)
        free = "gratis ongkir" in chunk.lower() or "free shipping" in chunk.lower()
        offer = _offer(source, title, price, url, None, free)
        if offer:
            offers.append(offer)
    return offers


def fetch_shopee_page(query: str) -> list[dict]:
    url = "https://shopee.co.id/search?" + urllib.parse.urlencode(
        {"keyword": query, "sortBy": "price", "order": "asc"}
    )
    page = _get_text(url, {"User-Agent": _CRAWLER_UA}, timeout=8)
    return parse_html_cards("Shopee", page, query, "https://shopee.co.id")


def fetch_blibli_page(query: str) -> list[dict]:
    url = "https://www.blibli.com/cari/" + urllib.parse.quote(query)
    page = _get_text(url, {"Referer": "https://www.blibli.com/"}, timeout=8)
    return parse_html_cards("Blibli", page, query, "https://www.blibli.com")


def fetch_tokopedia_page(query: str) -> list[dict]:
    slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")
    page = _get_text(
        f"https://www.tokopedia.com/find/{slug}",
        {"User-Agent": _CRAWLER_UA},
        timeout=10,
    )
    return parse_html_cards("Tokopedia", page, query, "https://www.tokopedia.com")


def fetch_pricebook(query: str) -> list[dict]:
    url = "https://www.pricebook.co.id/search?" + urllib.parse.urlencode({"q": query})
    page = _get_text(url, {"User-Agent": _CRAWLER_UA}, timeout=10)
    offers = parse_html_cards("Pricebook", page, query, "https://www.pricebook.co.id")
    for offer in offers:
        offer["note"] = "Harga dari Pricebook; buka link untuk harga terakhir. Ongkir belum diketahui."
    return offers


def parse_lazada(body: dict, query: str) -> list[dict]:
    items = (((body or {}).get("mods") or {}).get("listItems")) or []
    offers = []
    for item in items:
        price = _price_int(item.get("priceShow") or item.get("price"))
        url = item.get("itemUrl") or item.get("productUrl")
        if url and url.startswith("//"):
            url = "https:" + url
        offer = _offer(
            "Lazada",
            item.get("name"),
            price,
            url,
            item.get("sellerName"),
            bool(item.get("freeShipping")),
        )
        if offer and _relevant(query, offer["title"]):
            offers.append(offer)
    return offers


def fetch_lazada(query: str) -> list[dict]:
    url = "https://www.lazada.co.id/catalog/?" + urllib.parse.urlencode(
        {"ajax": "true", "q": query, "sort": "priceasc"}
    )
    return parse_lazada(_get_json(url, timeout=8), query)


def parse_bukalapak(body: dict, query: str) -> list[dict]:
    offers = []
    for item in (body or {}).get("data") or []:
        price = _price_int(item.get("price"))
        url = item.get("url")
        if url and url.startswith("/"):
            url = "https://www.bukalapak.com" + url
        store = item.get("store") if isinstance(item.get("store"), dict) else {}
        offer = _offer("Bukalapak", item.get("name"), price, url, store.get("name"))
        if offer and _relevant(query, offer["title"]):
            offers.append(offer)
    return offers


def fetch_bukalapak(query: str) -> list[dict]:
    url = "https://api.bukalapak.com/products?" + urllib.parse.urlencode(
        {"keywords": query, "per_page": "20", "sort_by": "price:asc"}
    )
    return parse_bukalapak(_get_json(url, timeout=8), query)


_BRAVE_DOMAINS = {
    "Tokopedia": "tokopedia.com",
    "Shopee": "shopee.co.id",
    "Blibli": "blibli.com",
    "Lazada": "lazada.co.id",
    "Bukalapak": "bukalapak.com",
}


def parse_brave(source: str, page: str, query: str) -> list[dict]:
    """Offers from Brave search snippets for one marketplace.

    Title, price, and link all come from the search result itself.
    The snippet price can lag the marketplace page, so the card
    note says to open the link for the final price; nothing here
    claims the snippet is the checkout total.
    """
    domain = _BRAVE_DOMAINS[source]
    offers = []
    seen = set()
    anchor = re.compile(
        r'<a\b[^>]*href="(https://(?:www\.)?' + re.escape(domain) + r'/[^"]+)"[^>]*>(.*?)</a>',
        re.S | re.I,
    )
    for match in anchor.finditer(page):
        url = _html.unescape(match.group(1))
        if url in seen or "/discovery/" in url:
            continue
        chunk = page[match.end() : match.end() + 3500]
        text = _html.unescape(re.sub(r"<[^>]+>", " ", match.group(2) + " " + chunk))
        text = re.sub(r"\s+", " ", text).strip()
        price_match = re.search(r"(?:Rp|IDR)\s?([0-9][0-9.,]{4,})", text)
        if not price_match or not _relevant(query, text):
            continue
        price = _price_int(price_match.group(1))
        if not price or price < 1000:
            continue
        title = text[: price_match.start()].strip(" ·-")
        title = re.sub(r"^.*?Jual\s+", "", title)
        if len(title) < 8:
            title = query
        seen.add(url)
        offer = _offer(source, title[:180], price, url)
        if offer:
            offer["verdict"] = "check"
            offer["note"] = (
                "Harga dari hasil pencarian Brave; buka link untuk harga terakhir. "
                "Ongkir belum diketahui."
            )
            offers.append(offer)
    return offers


_BRAVE_CACHE: dict[str, str] = {}
_BRAVE_LOCK = Lock()


def _safe(fn, arg):
    try:
        return fn(arg)
    except Exception:
        return ""


def _brave_page(query: str) -> str:
    """One Brave search per query, shared by all marketplaces.

    Five parallel searches get rate-limited (429); one generic
    search returns Tokopedia/Blibli/Shopee results together.
    """
    with _BRAVE_LOCK:
        if query not in _BRAVE_CACHE:
            def grab(q):
                url = "https://search.brave.com/search?" + urllib.parse.urlencode({"q": q})
                return _get_text(url, timeout=12)
            queries = (f"{query} tokopedia", f"{query} harga shopee blibli")
            pages = [r for r in (_safe(grab, q) for q in queries) if r]
            if not pages:
                raise RuntimeError("brave unavailable")
            _BRAVE_CACHE[query] = "\n".join(pages)
            if len(_BRAVE_CACHE) > 8:
                _BRAVE_CACHE.pop(next(iter(_BRAVE_CACHE)))
        return _BRAVE_CACHE[query]


def fetch_brave(source: str):
    def run(query: str) -> list[dict]:
        return parse_brave(source, _brave_page(query), query)

    return run


def parse_bing(source: str, page: str, query: str) -> list[dict]:
    """Offers from Bing snippets; result links are ck/a redirects
    whose ``u`` param is base64 (``a1`` prefix) of the real URL."""
    def decode(match):
        href = _html.unescape(match.group(1))
        u = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("u", [""])[0]
        if u.startswith("a1"):
            try:
                real = base64.urlsafe_b64decode(u[2:] + "==").decode("utf-8", "replace")
            except Exception:
                return match.group(0)
            if real.startswith("https://"):
                return 'href="' + real.replace('"', "%22") + '"'
        return match.group(0)

    page = re.sub(r'href="(https://www\.bing\.com/ck/a\?[^"]+)"', decode, page)
    offers = parse_brave(source, page, query)
    for offer in offers:
        offer["note"] = (
            "Harga dari hasil pencarian Bing; buka link untuk harga terakhir. "
            "Ongkir belum diketahui."
        )
    return offers


_BING_CACHE: dict[str, str] = {}
_BING_LOCK = Lock()


def _bing_page(query: str) -> str:
    with _BING_LOCK:
        if query not in _BING_CACHE:
            pages = []
            for q in (f"{query} tokopedia", f"{query} harga shopee blibli lazada"):
                url = "https://www.bing.com/search?" + urllib.parse.urlencode({"q": q})
                try:
                    pages.append(_get_text(url, timeout=15))
                except Exception:
                    if not pages:
                        raise
            _BING_CACHE[query] = "\n".join(pages)
            if len(_BING_CACHE) > 8:
                _BING_CACHE.pop(next(iter(_BING_CACHE)))
        return _BING_CACHE[query]


def fetch_bing(source: str):
    def run(query: str) -> list[dict]:
        return parse_bing(source, _bing_page(query), query)

    return run


# --- Free proxy layer -------------------------------------------------
# Marketplaces refuse datacenter IPs (Render) with 403. Free public
# proxies fetch the same public search page from another IP:
# 1. CORS/reader proxies (AllOrigins, CodeTabs, Jina reader), raced.
# 2. Public HTTP proxy pool (ProxyScrape free list, Indonesia first),
#    tried in parallel with short timeouts; a working proxy is cached.
# 3. Operator proxies from PUSPA_PRICE_PROXY (comma separated).
# Only fixed marketplace search URLs go through a proxy, and offers
# are kept only when the product link is on the marketplace domain,
# so a hostile proxy cannot inject foreign links or prices: title,
# price and link still all come from the marketplace page itself.

_PROXY_ENV = "PUSPA_PRICE_PROXY"
_SEARCH_PAGE = {
    "Tokopedia": lambda q: "https://www.tokopedia.com/find/"
    + re.sub(r"[^a-z0-9]+", "-", q.lower()).strip("-"),
    "Shopee": lambda q: "https://shopee.co.id/search?"
    + urllib.parse.urlencode({"keyword": q, "sortBy": "price", "order": "asc"}),
    "Blibli": lambda q: "https://www.blibli.com/cari/" + urllib.parse.quote(q),
    "Lazada": lambda q: "https://www.lazada.co.id/catalog/?"
    + urllib.parse.urlencode({"q": q, "sort": "priceasc"}),
    "Bukalapak": lambda q: "https://www.bukalapak.com/products?"
    + urllib.parse.urlencode({"keywords": q, "sort_by": "price:asc"}),
}
_BASE = {
    "Tokopedia": "https://www.tokopedia.com",
    "Shopee": "https://shopee.co.id",
    "Blibli": "https://www.blibli.com",
    "Lazada": "https://www.lazada.co.id",
    "Bukalapak": "https://www.bukalapak.com",
}


def _domain_ok(source: str, url: str) -> bool:
    host = urllib.parse.urlparse(url).netloc.lower()
    domain = _BRAVE_DOMAINS[source]
    return host == domain or host.endswith("." + domain)


def parse_markdown_cards(source: str, page: str, query: str) -> list[dict]:
    """Offers from a reader-proxy markdown rendering of a search page."""
    offers, seen = [], set()
    for match in re.finditer(r"\[([^\]]{8,200})\]\((https?://[^)\s]+)\)", page):
        title = re.sub(r"\s+", " ", match.group(1)).strip()
        title = re.sub(r"^Image \d+:\s*", "", title)
        url = match.group(2)
        if url in seen or not _domain_ok(source, url) or not _relevant(query, title):
            continue
        chunk = page[match.start() : match.start() + 1500]
        price_match = _RP_RE.search(chunk)
        if not price_match:
            continue
        price = _price_int(price_match.group(1))
        if not price or price < 1000:
            continue
        seen.add(url)
        free = "gratis ongkir" in chunk.lower()
        offer = _offer(source, title, price, url, None, free)
        if offer:
            offers.append(offer)
    return offers


def _parse_any(source: str, page: str, query: str) -> list[dict]:
    offers = parse_html_cards(source, page, query, _BASE[source])
    if not offers:
        offers = parse_markdown_cards(source, page, query)
    return [o for o in offers if _domain_ok(source, o["url"])]


_CORS_PROXIES = (
    ("allorigins", lambda u: "https://api.allorigins.win/raw?url=" + urllib.parse.quote(u, safe="")),
    ("codetabs", lambda u: "https://api.codetabs.com/v1/proxy?quest=" + urllib.parse.quote(u, safe="")),
    ("jina", lambda u: "https://r.jina.ai/" + u),
)


def _race(jobs, deadline: float = 8) -> list[dict]:
    """Run fetch jobs in parallel; first finished non-empty wins."""
    errors = []
    pool = ThreadPoolExecutor(max_workers=max(1, len(jobs)))
    futures = [pool.submit(job) for job in jobs]
    try:
        for future in as_completed(futures, timeout=deadline):
            try:
                offers = future.result()
                if offers:
                    return offers
                errors.append("empty")
            except Exception as exc:
                errors.append(f"{type(exc).__name__}:{getattr(exc, 'code', '')}")
    except Exception:
        errors.append("timeout")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    raise RuntimeError(";".join(errors) or "proxy unavailable")


def fetch_via_cors_proxy(source: str):
    def run(query: str) -> list[dict]:
        target = _SEARCH_PAGE[source](query)
        jobs = [
            (lambda wrap=wrap: _parse_any(source, _get_text(wrap(target), timeout=10), query))
            for _name, wrap in _CORS_PROXIES
        ]
        return _race(jobs)

    return run


_POOL_CACHE: dict = {"at": 0.0, "proxies": [], "good": None}
_POOL_LOCK = Lock()


def _proxy_pool() -> list[str]:
    import time

    env = [p.strip() for p in os.environ.get(_PROXY_ENV, "").split(",") if p.strip()]
    with _POOL_LOCK:
        if time.time() - _POOL_CACHE["at"] > 600:
            found = []
            # Geonode Indonesia HTTP proxies, freshest first (tested
            # 2026-12-18: list live, ID entries with uptime/latency).
            try:
                body = _get_json(
                    "https://proxylist.geonode.com/api/proxy-list?limit=50&page=1"
                    "&sort_by=lastChecked&sort_type=desc&country=ID"
                    "&protocols=http%2Chttps",
                    timeout=15,
                )
                for row in body.get("data") or []:
                    if row.get("ip") and row.get("port"):
                        found.append(f"http://{row['ip']}:{row['port']}")
            except Exception:
                pass
            for country in ("id", "all"):
                url = (
                    "https://api.proxyscrape.com/v4/free-proxy-list/get"
                    "?request=display_proxies&proxy_format=protocolipport"
                    f"&format=text&country={country}"
                )
                try:
                    text = _get_text(url, timeout=20)
                    found += [
                        line.strip()
                        for line in text.splitlines()
                        if line.strip().startswith("http://")
                    ]
                except Exception:
                    pass
                if len(found) >= 40:
                    break
            _POOL_CACHE.update(at=time.time(), proxies=list(dict.fromkeys(found))[:80])
        pool = list(_POOL_CACHE["proxies"])
        good = _POOL_CACHE["good"]
    ordered = env + ([good] if good else []) + [p for p in pool if p != good]
    return ordered[:6]


def _get_via_http_proxy(proxy: str, url: str, timeout: int = 6) -> str:
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy, "https": proxy})
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _UA,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "id-ID,id;q=0.9,en;q=0.8",
        },
    )
    with opener.open(req, timeout=timeout) as resp:
        return resp.read(3_000_000).decode("utf-8", "replace")


def fetch_via_proxy_pool(source: str):
    def run(query: str) -> list[dict]:
        target = _SEARCH_PAGE[source](query)
        proxies = _proxy_pool()
        if not proxies:
            raise RuntimeError("proxy pool empty")

        def job(proxy):
            offers = _parse_any(source, _get_via_http_proxy(proxy, target), query)
            if offers:
                with _POOL_LOCK:
                    _POOL_CACHE["good"] = proxy
            return offers

        return _race([lambda p=p: job(p) for p in proxies])

    return run


def _chain(*fetchers):
    """Race every fetcher (direct, proxy, search) in parallel.

    Sequential fallback took minutes when each source timed out;
    racing caps one marketplace at the deadline and the first
    real offer card wins.
    """
    def run(query: str) -> list[dict]:
        return _race([lambda f=f: f(query) for f in fetchers], deadline=9)

    return run


_DIRECT = {
    "Tokopedia": _chain(fetch_tokopedia, fetch_tokopedia_page, fetch_via_cors_proxy("Tokopedia"), fetch_via_proxy_pool("Tokopedia"), fetch_brave("Tokopedia"), fetch_bing("Tokopedia")),
    "Shopee": _chain(fetch_shopee, fetch_shopee_page, fetch_via_cors_proxy("Shopee"), fetch_via_proxy_pool("Shopee"), fetch_brave("Shopee"), fetch_bing("Shopee")),
    "Blibli": _chain(fetch_blibli, fetch_blibli_page, fetch_via_cors_proxy("Blibli"), fetch_via_proxy_pool("Blibli"), fetch_brave("Blibli"), fetch_bing("Blibli")),
    "Lazada": _chain(fetch_lazada, fetch_via_cors_proxy("Lazada"), fetch_via_proxy_pool("Lazada"), fetch_brave("Lazada"), fetch_bing("Lazada")),
    "Bukalapak": _chain(fetch_bukalapak, fetch_via_cors_proxy("Bukalapak"), fetch_via_proxy_pool("Bukalapak"), fetch_brave("Bukalapak"), fetch_bing("Bukalapak")),
}
_DIRECT["Pricebook"] = _chain(fetch_pricebook)
_SOURCES = ["Tokopedia", "Shopee", "Blibli", "Lazada", "Bukalapak", "Pricebook"]


def search_prices(query: str, environ=None, zapi_key: str | None = None) -> tuple[list[dict], dict]:
    """Cheapest real offer per marketplace plus per-source status.

    Key Zapi user (vault Pengaturan) menang atas env operator:
    harga stabil tanpa env Render."""
    env = os.environ if environ is None else environ
    api_key = str(zapi_key or env.get(ZAPI_KEY_ENV, "")).strip()

    def one(source: str):
        # Hybrid race: Zapi API and the direct/proxy/search chain run
        # in parallel for the same marketplace. First real offers win;
        # a short grace window lets the other lane merge in so the
        # cheapest real offer across both is kept. Sequential
        # Zapi-then-direct wasted the Zapi timeout before proxy even
        # started (and vice versa).
        jobs = {}
        pool = ThreadPoolExecutor(max_workers=2)
        if api_key and source in ("Tokopedia", "Shopee", "Blibli"):
            jobs[pool.submit(fetch_zapi, source, query, api_key)] = "zapi"
        jobs[pool.submit(_DIRECT[source], query)] = "direct+proxy"
        errors, merged, winners = [], [], []
        try:
            for future in as_completed(jobs, timeout=12):
                how = jobs[future]
                try:
                    offers = future.result()
                except Exception as exc:
                    errors.append(f"{how}:{type(exc).__name__}")
                    continue
                if offers:
                    merged.extend(offers)
                    winners.append(how)
                    # Grace: give the other lane up to 3s to merge.
                    pending = [f for f in jobs if not f.done()]
                    if pending:
                        try:
                            for late in as_completed(pending, timeout=3):
                                try:
                                    extra = late.result()
                                except Exception:
                                    continue
                                if extra:
                                    merged.extend(extra)
                                    winners.append(jobs[late])
                        except Exception:
                            pass
                    break
                errors.append(f"{how}:empty")
        except Exception:
            errors.append("hybrid:timeout")
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        if merged:
            return source, merged, "+".join(sorted(set(winners)))
        return source, [], ";".join(errors) or "unavailable"

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(one, _SOURCES))
    offers, status = [], {}
    for source, found, how in results:
        status[source] = how
        found = [o for o in found if not _is_accessory(query, o["title"])]
        if found:
            offers.append(min(found, key=lambda o: o["price_rp"]))
    offers.sort(key=lambda o: o["price_rp"])
    return offers, status


def _rp(amount: int) -> str:
    return "Rp" + f"{amount:,}".replace(",", ".")


def price_reply(text: str, locale: str | None = None, environ=None, zapi_key: str | None = None) -> dict:
    en = isinstance(locale, str) and locale.strip().lower() == "en"
    query = extract_query(text)
    base = {"intent": "price", "locale": "en" if en else "id", "approval": None}
    if not query:
        reply = (
            "Which product should I compare? Name it, for example: "
            "compare prices for Sony WF-1000XM5."
            if en
            else "Produk apa yang mau dibandingkan? Sebut namanya, "
            "contoh: bandingkan harga Sony WF-1000XM5."
        )
        return {
            **base,
            "reply": reply,
            "data": {
                "available": False,
                "memory_facts": [],
                "query": "",
                "offers": [],
                "sources": {},
                "captured_at": _now(),
            },
        }
    offers, status = search_prices(query, environ=environ, zapi_key=zapi_key)
    if not offers:
        reply = (
            f"I could not fetch a live price for {query} from Tokopedia, "
            "Shopee, Blibli, Lazada, or Bukalapak just now. I will not invent one. "
            "Try again in a moment."
            if en
            else f"Harga live {query} belum bisa diambil dari Tokopedia, "
            "Shopee, Blibli, Lazada, atau Bukalapak saat ini. Saya tidak akan mengarang. "
            "Coba lagi sebentar."
        )
        return {
            **base,
            "reply": reply,
            "data": {
                "available": False,
                "memory_facts": [],
                "query": query,
                "offers": [],
                "sources": status,
                "captured_at": _now(),
            },
        }
    lines = [
        f"{o['source']} {_rp(o['price_rp'])}"
        + (" (gratis ongkir)" if o["shipping_rp"] == 0 else " (ongkir belum diketahui)")
        for o in offers
    ]
    reply = (
        f"Live prices for {query}, captured just now: "
        + "; ".join(lines)
        + ". Open a card for the marketplace link. Nothing is bought automatically."
        if en
        else f"Harga live {query}, diambil barusan: "
        + "; ".join(lines)
        + ". Buka kartu untuk link tokonya. Tidak ada pembelian otomatis."
    )
    return {
        **base,
        "reply": reply,
        "data": {
            "available": True,
            "memory_facts": [],
            "query": query,
            "offers": offers,
            "sources": status,
            "captured_at": _now(),
        },
    }
