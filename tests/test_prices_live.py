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
