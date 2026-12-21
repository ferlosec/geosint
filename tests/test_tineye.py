"""TinEye: the request carries the key header and the blurred image; answers are parsed. No network."""

import httpx
from PIL import Image

from geosint import config
from geosint.net import Net
from geosint.verify import tineye


def test_search_sends_key_and_image_and_reads_matches(tmp_path, monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["key"] = request.headers.get("x-api-key")
        seen["body"] = request.content
        return httpx.Response(200, json={"code": 200, "results": {"matches": [
            {"image_url": "<img>", "domain": "<domain>", "score": 90.0,
             "backlinks": [{"url": "<u1>", "backlink": "<page1>", "crawl_date": "2002-02-02"},
                           {"url": "<u2>", "backlink": "<page2>", "crawl_date": "2001-01-01"}]}]}})

    net = Net(cache_root=tmp_path)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(net, "client", lambda: client)
    cfg = config.Config()
    cfg.keys["tineye"] = "<key>"
    m = tineye.search(net, cfg, Image.new("RGB", (8, 8)), "0" * 64)
    assert seen["key"] == "<key>" and b'name="image_upload"' in seen["body"]
    assert m[0]["domain"] == "<domain>" and tineye.earliest(m) == ("2001-01-01", "<page2>")
    assert tineye.search(net, cfg, Image.new("RGB", (8, 8)), "0" * 64) == m  # cached: no second request needed


def test_no_key_no_request():
    assert tineye.search(None, config.Config(), None, "") == []
