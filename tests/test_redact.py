"""0.85.14: the Land Survey key stays out of what the panel shows and the log says, and pictures
from outside are only opened as the kinds map services send."""

import asyncio
import io
import logging
import subprocess
import sys
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from PIL import Image, UnidentifiedImageError

from ferrywatch import mapsources, parcels, satellite
from ferrywatch.pictures import open_picture
from ferrywatch.redact import Formatter, reason, redact
from ferrywatch.tilecache import TileCache

KEY = "0f3a-secret-key"


def test_takes_out_keys_and_leaves_the_rest():
    text = f"503, message='Service Unavailable', url='https://a.fi/9/4/8.png?api-key={KEY}&f=json'"
    assert redact(text) == text.replace(KEY, "***")
    assert redact("my-ntfy-topic answered 500", ["my-ntfy-topic", None, ""]) == "*** answered 500"
    assert reason(TimeoutError()) == "TimeoutError" and reason(ValueError("HTTP 400")) == "HTTP 400"


def test_a_failing_land_survey_service_doesnt_show_the_key(tmp_path, monkeypatch):
    said = io.StringIO()
    log = logging.StreamHandler(said)
    log.setFormatter(Formatter("%(message)s"))
    logger = logging.getLogger("ferrywatch")
    monkeypatch.setattr(logger, "level", logging.DEBUG)
    monkeypatch.setattr(logger, "handlers", [log])

    async def down(request):
        assert request.query.get("api-key", KEY) == KEY
        return web.Response(status=503)

    class Store:
        def kv_get(self, name, default=None):
            return KEY

    async def main():
        import aiohttp
        app = web.Application()
        app.router.add_get("/{tail:.*}", down)
        server = TestServer(app)
        await server.start_server()
        base = str(server.make_url("/"))
        monkeypatch.setattr(satellite, "KAPSI_WMS", base + "kapsi?BBOX={bbox}")
        monkeypatch.setattr(satellite, "MML_WMTS", base + "{z}/{y}/{x}.jpg?api-key={key}")
        async with aiohttp.ClientSession() as session:
            photos = satellite.Satellite(TileCache(tmp_path / "tiles", session), KEY)
            assert await photos.tile(14, *mapsources._tile_xy(60.17, 24.94, 14)) is None
            ids = parcels.Parcels(tmp_path / "parcels", session, Store())

            async def fetch(*box):
                async with session.get(base + "items", params={"api-key": KEY}) as resp:
                    resp.raise_for_status()
            ids._fetch = fetch
            assert await ids.tile(*mapsources._tile_xy(60.17, 24.94, parcels.TILE_Z)) is None
        await server.close()
        return [row["failing"] for row in photos.sources() if row["failing"]] + [ids.failing]
    shown = asyncio.run(main())
    assert len(shown) == 3 and all("503" in text for text in shown)
    assert "api-key=***" in shown[1] and "api-key=***" in shown[2]
    assert KEY not in str(shown)
    assert "api-key=***" in said.getvalue() and KEY not in said.getvalue()


def test_only_the_kinds_of_picture_map_services_send():
    def saved(kind):
        body = io.BytesIO()
        Image.new("RGB", (8, 8), (10, 200, 30)).save(body, kind)
        return body.getvalue()
    for kind in ("PNG", "JPEG", "GIF", "WEBP"):
        assert open_picture(saved(kind)).convert("RGB").size == (8, 8)
    for body in (saved("TIFF"), saved("BMP"), saved("PPM"), b"<?xml version='1.0'?><ServiceException/>", b""):
        with pytest.raises(UnidentifiedImageError):
            open_picture(body)


def test_an_error_text_doesnt_load_every_picture_reader():
    code = ("import sys\nfrom ferrywatch.pictures import open_picture\n"
            "try: open_picture(b'<ServiceException/>')\nexcept OSError: pass\n"
            "print('PIL.TiffImagePlugin' in sys.modules)")
    app = Path(__file__).resolve().parents[1] / "ferry_watch" / "app"
    out = subprocess.run([sys.executable, "-c", code], cwd=app, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"
