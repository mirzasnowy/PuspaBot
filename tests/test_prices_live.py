"""Live price parsers: recorded provider shapes, no sample offers."""

from puspa.connectors.prices import (
    extract_query,
    parse_blibli,
    parse_shopee,
    parse_tokopedia,
    parse_zapi,
)


def test_extract_query():
    assert extract_query("Bandingkan harga TWS Sony WF-1000XM5") == "Sony WF-1000XM5"


def test_parse_zapi_blibli_shape():
    body = {
        "timestamp": "2026-12-18T00:00:00Z",
        "data": {
            "items": [
                {
                    "name": "Sony WF-1000XM5 Black",
                    "price": 3199000,
                    "url": "https://www.blibli.com/p/x/ps--A-1",
                    "shop": {"name": "Sony Official"},
                    "freeShipping": True,
                }
            ]
        },
    }
    offers = parse_zapi("Blibli", body, "Sony WF-1000XM5")
    assert offers[0]["price_rp"] == 3199000
    assert offers[0]["total_rp"] == 3199000
    assert offers[0]["captured_at"] == "2026-12-18T00:00:00Z"


def test_parse_tokopedia_unknown_shipping_no_total():
    body = [
        {
            "data": {
                "searchProductV5": {
                    "data": {
                        "products": [
                            {
                                "name": "Sony WF-1000XM5",
                                "url": "https://www.tokopedia.com/a/b",
                                "price": {"number": 2999000},
                                "shop": {"name": "A"},
                            }
                        ]
                    }
                }
            }
        }
    ]
    offers = parse_tokopedia(body, "Sony WF-1000XM5")
    assert offers[0]["shipping_rp"] is None
    assert offers[0]["total_rp"] is None


def test_parse_shopee_scaled_price():
    body = {
        "items": [
            {
                "item_basic": {
                    "name": "Sony WF-1000XM5",
                    "price_min": 328900000000,
                    "shopid": 1,
                    "itemid": 2,
                    "show_free_shipping": True,
                }
            }
        ]
    }
    offers = parse_shopee(body, "Sony WF-1000XM5")
    assert offers[0]["price_rp"] == 3289000
    assert offers[0]["url"] == "https://shopee.co.id/product/1/2"


def test_parse_blibli_backend_shape():
    body = {
        "data": {
            "products": [
                {
                    "name": "Sony WF-1000XM5",
                    "price": {"offerPrice": 3099000},
                    "url": "/p/x/ps--A-1",
                    "merchantName": "Sony",
                }
            ]
        }
    }
    offers = parse_blibli(body, "Sony WF-1000XM5")
    assert offers[0]["url"].startswith("https://www.blibli.com/p/")


def test_parse_html_cards_shopee_page():
    from puspa.connectors.prices import parse_html_cards

    page = (
        '<a href="/Sony-WF-1000XM5-i.1.2"><div>Sony WF-1000XM5 Wireless '
        "Earbuds</div><span>Rp3.299.000</span><span>Gratis Ongkir</span></a>"
        '<a href="/lain"><div>Produk lain</div><span>Rp10.000</span></a>'
    )
    offers = parse_html_cards("Shopee", page, "Sony WF-1000XM5", "https://shopee.co.id")
    assert len(offers) == 1
    assert offers[0]["price_rp"] == 3299000
    assert offers[0]["total_rp"] == 3299000
    assert offers[0]["url"].startswith("https://shopee.co.id/Sony")


def test_parse_lazada_and_bukalapak():
    from puspa.connectors.prices import parse_bukalapak, parse_lazada

    laz = parse_lazada(
        {"mods": {"listItems": [{"name": "Sony WF-1000XM5", "priceShow": "Rp3.499.000",
        "itemUrl": "//www.lazada.co.id/products/x.html", "sellerName": "Sony"}]}},
        "Sony WF-1000XM5",
    )
    assert laz[0]["price_rp"] == 3499000
    assert laz[0]["url"].startswith("https://www.lazada.co.id/")
    buk = parse_bukalapak(
        {"data": [{"name": "Sony WF-1000XM5", "price": 3199000,
        "url": "/p/sony-wf-1000xm5", "store": {"name": "Toko A"}}]},
        "Sony WF-1000XM5",
    )
    assert buk[0]["price_rp"] == 3199000
    assert buk[0]["total_rp"] is None


def test_parse_brave_blibli_and_tokopedia():
    from puspa.connectors.prices import parse_brave

    page = (
        '<a href="https://www.blibli.com/jual/sony-wf1000-xm5">'
        "<div>SONY WF-1000XM5 Headphone</div><span>IDR 3,499,000</span></a>"
        '<a href="https://www.tokopedia.com/find/sony-wf1000xm5">'
        "Jual Sony Wf1000xm5</a><div>Sony WF-1000XM5 Earbuds Rp2.799.000</div>"
        '<a href="https://www.blibli.com/jual/sony-wh1000-xm5">'
        "<div>SONY WH-1000XM5 Headphone</div><span>IDR 3,647,000</span></a>"
    )
    blibli = parse_brave("Blibli", page, "Sony WF-1000XM5")
    assert [o["price_rp"] for o in blibli] == [3499000]
    assert blibli[0]["total_rp"] is None
    tokopedia = parse_brave("Tokopedia", page, "Sony WF-1000XM5")
    assert tokopedia[0]["price_rp"] == 2799000


def test_parse_bing_redirect_link():
    import base64

    from puspa.connectors.prices import parse_bing

    real = "https://www.tokopedia.com/toko/sony-wf-1000xm5"
    u = "a1" + base64.urlsafe_b64encode(real.encode()).decode().rstrip("=")
    page = (
        f'<a href="https://www.bing.com/ck/a?!&amp;&amp;u={u}&amp;ntb=1">'
        "Jual Sony WF-1000XM5</a><p>Sony WF-1000XM5 Rp2.969.000 di Tokopedia</p>"
    )
    offers = parse_bing("Tokopedia", page, "Sony WF-1000XM5")
    assert offers[0]["price_rp"] == 2969000
    assert offers[0]["url"] == real
    assert offers[0]["total_rp"] is None
def test_no_product_named_never_substitutes_default():
    from puspa.connectors.prices import price_reply

    assert extract_query("cek harga") == ""
    reply = price_reply("cek harga")
    assert reply["data"]["offers"] == []
    assert "Produk apa" in reply["reply"]


def test_unsafe_offer_url_and_bad_prices_rejected():
    body = {
        "data": {
            "items": [
                {
                    "name": "Sony WF-1000XM5",
                    "price": 1000,
                    "url": "javascript:alert(1)",
                },
                {
                    "name": "Sony WF-1000XM5",
                    "price": float("inf"),
                    "url": "https://shopee.co.id/x",
                },
            ]
        }
    }
    assert parse_zapi("Shopee", body, "Sony WF-1000XM5") == []
