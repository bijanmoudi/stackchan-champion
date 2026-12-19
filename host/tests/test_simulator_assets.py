"""Ensure the simulator ships with the backend and all referenced static files."""
from html.parser import HTMLParser
from unittest import TestCase

from fastapi.testclient import TestClient

from champion.server import create_app


class PageAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.urls = []
        self.remote_urls = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if "id" in values:
            if values["id"] in self.ids:
                raise AssertionError(f"duplicate HTML id: {values['id']}")
            self.ids.add(values["id"])
        for attr in ("src", "href"):
            if attr not in values:
                continue
            url = values[attr]
            if url.startswith("/static/"):
                self.urls.append(url)
            elif "://" in url:
                self.remote_urls.append(url)


class TestSimulatorAssets(TestCase):
    def test_static_assets_and_controls_ship_with_server(self):
        client = TestClient(create_app(token=""))
        page = client.get("/")
        self.assertEqual(page.status_code, 200)
        parser = PageAssets()
        parser.feed(page.text)
        self.assertFalse(parser.remote_urls, "Simulator must not load third-party assets")
        self.assertTrue({
            "connection", "utterance", "face", "speech-form", "speech-input",
            "screen-colors", "stop-game", "image-form", "audio-form", "token-form", "events",
        }.issubset(parser.ids))
        self.assertEqual(set(parser.urls), {"/static/styles.css", "/static/app.js"})
        for path in [*parser.urls, "/static/simulator.mjs"]:
            with self.subTest(path=path):
                response = client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertGreater(len(response.content),100)
                self.assertNotIn("text/html", response.headers["Content-Type"])
                self.assertEqual(response.headers["Cache-Control"], "no-store")
