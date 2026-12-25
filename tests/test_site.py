import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "vendor"))

from scripts import build_site as site  # noqa: E402
from ipe_web_kit import geo, languages, sitemap  # noqa: E402

TODAY = "2026-12-25"
FILES = site.expected_files({"today": TODAY})
TEXT = {p: b.decode("utf-8") for p, b in FILES.items()}


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.feed(TEXT[path])

    def find(self, tag, **selectors):
        return [
            attrs for name, attrs in self.tags
            if name == tag and all(key in attrs and attrs[key] == value for key, value in selectors.items())
        ]

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def page_path(lang, section=""):
    return site.route(lang, section).lstrip("/") + "index.html"


class KitTests(unittest.TestCase):
    def test_locked_web_kit(self):
        pkg = ROOT / "vendor/ipe_web_kit"
        lock = dict(line.split("=", 1) for line in (ROOT / "vendor/ipe_web_kit.lock").read_text().splitlines()
                    if line.strip() and not line.startswith("#"))
        self.assertEqual((pkg / "KIT_VERSION").read_text().split(), [lock["tag"], lock["commit"]])
        self.assertEqual(hashlib.sha256((pkg / "MANIFEST.sha256").read_bytes()).hexdigest(), lock["manifest_sha256"])

    def test_kit_source_untouched(self):
        r = subprocess.run([sys.executable, str(ROOT / "vendor/ipe_web_kit/vendor.py"), "verify", str(ROOT)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


class ContentTests(unittest.TestCase):
    def test_every_language_and_key(self):
        self.assertEqual(set(site.COPY), set(languages.SUPPORTED))
        keys = set(site.COPY["en"])
        for lang, copy in site.COPY.items():
            with self.subTest(lang=lang):
                self.assertEqual(set(copy), keys)
                self.assertEqual(len(copy["rules"]), 3)
                self.assertEqual(len(copy["steps"]), 5)

    def test_all_pages_exist(self):
        for lang in languages.SUPPORTED:
            for section in site.SECTIONS:
                with self.subTest(lang=lang, section=section):
                    self.assertIn(page_path(lang, section), FILES)

    def test_home_has_game_metadata(self):
        for lang in languages.SUPPORTED:
            with self.subTest(lang=lang):
                page = Page(page_path(lang))
                self.assertEqual(len(page.find("html", lang=lang)), 1)
                self.assertCountEqual([o["lang"] for o in page.find("option")], languages.SUPPORTED)
                button, = page.find("button", **{"class": "action store"})
                self.assertIn("disabled", button)
                game_json = TEXT[page_path(lang)].split('<script type="application/ld+json">', 1)[1].split("</script>", 1)[0]
                graph = json.loads(game_json)["@graph"]
                game, = [n for n in graph if n.get("@type") == "MobileApplication"]
                self.assertEqual(game["inLanguage"], lang)
                self.assertIn(site.COPY[lang]["name"], game["name"])

    def test_no_invented_store_or_rating(self):
        for lang in languages.SUPPORTED:
            for section in site.SECTIONS:
                html = TEXT[page_path(lang, section)]
                with self.subTest(lang=lang, section=section):
                    for banned in ("apps.apple.com", "play.google.com", "App Store", "Google Play"):
                        self.assertNotIn(banned, html)
                    self.assertNotIn("Squid", html)
                    self.assertNotIn("Red Light", html)

    def test_forbidden_terms_absent_everywhere(self):
        joined = "\n".join(TEXT.values())
        for banned in ("Squid Game", "Red Light Green Light", "오징어 게임"):
            self.assertNotIn(banned, joined)

    def test_play_page_explains_rules(self):
        for lang in languages.SUPPORTED:
            html = TEXT[page_path(lang, "play/")]
            with self.subTest(lang=lang):
                self.assertIn(f"<h1>{site.esc(site.COPY[lang]['how'])}</h1>", html)
                for step in site.COPY[lang]["steps"]:
                    self.assertIn(f"<li>{site.esc(step)}</li>", html)

    def test_journal_privacy_terms_present(self):
        for lang in languages.SUPPORTED:
            for section, key in (("journal/", "journal"), ("privacy/", "privacy"), ("terms/", "terms")):
                html = TEXT[page_path(lang, section)]
                with self.subTest(lang=lang, section=section):
                    self.assertIn(f"<h1>{site.esc(site.COPY[lang][key])}</h1>", html)


class DiscoveryTests(unittest.TestCase):
    def test_links_alternates_and_cache_busting(self):
        for lang in languages.SUPPORTED:
            for section in site.SECTIONS:
                path = page_path(lang, section)
                route = site.route(lang, section)
                page = Page(path)
                with self.subTest(lang=lang, section=section):
                    self.assertEqual(len(page.find("link", rel="canonical", href=site.BASE + route)), 1)
                    alternates = {t["hreflang"]: t["href"] for t in page.find("link", rel="alternate")}
                    self.assertEqual(alternates, {**site.alternate_urls(section), "x-default": site.BASE + site.route("en", section)})
                    for tag, attribute in (("a", "href"), ("option", "value"), ("link", "href"), ("script", "src"), ("img", "src")):
                        for attrs in page.find(tag):
                            target = urlsplit(attrs.get(attribute, ""))
                            if not target.path.startswith("/") or target.netloc:
                                continue
                            dest = target.path.lstrip("/")
                            real = FILES.get(dest + "index.html") if target.path.endswith("/") else FILES.get(dest)
                            self.assertIsNotNone(real, target.path)
                            if target.path.startswith("/assets/"):
                                self.assertTrue(target.query.startswith("v="), target.path)

    def test_og_meta_on_every_indexable_page(self):
        for path, text in TEXT.items():
            if not path.endswith(".html") or path == "404.html":
                continue
            with self.subTest(path=path):
                for prop in ("og:title", "og:description", "og:image"):
                    self.assertIn(f'property="{prop}"', text)
                self.assertIn('name="twitter:card"', text)
                image = Page(path).find("meta", property="og:image")
                self.assertTrue(image and image[0]["content"].startswith(site.BASE + "/assets/"), image)

    def test_sitemap_and_robots(self):
        conn = geo.load(ROOT / "geo.json")
        self.assertEqual(conn["host"], site.DOMAIN)
        ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        root = ET.fromstring(TEXT["sitemap.xml"])
        self.assertEqual(root.tag, "{%s}urlset" % ns["s"])
        locs = [e.text for e in root.findall("s:url/s:loc", ns)]
        expected = [site.BASE + site.route(lang, section) for section in site.SECTIONS for lang in languages.SUPPORTED]
        self.assertCountEqual(locs, expected)
        # every entry's hreflang set is complete and reciprocal
        self.assertEqual(sitemap.check(sitemap.parse_urlset(TEXT["sitemap.xml"]), langs=list(languages.SUPPORTED)), [])
        self.assertEqual(TEXT["robots.txt"], geo.render_robots(conn))
        self.assertIn(f"Sitemap: {site.BASE}/sitemap.xml", TEXT["robots.txt"])
        self.assertEqual(TEXT["CNAME"].strip(), site.DOMAIN)
        self.assertIn(f"{site.BASE}/play/", TEXT["llms.txt"])

    def test_404_is_noindex(self):
        page = Page("404.html")
        self.assertEqual(len(page.find("meta", name="robots", content="noindex,follow")), 1)


class GeoCheckTests(unittest.TestCase):
    def test_built_site_passes_geocheck(self):
        with tempfile.TemporaryDirectory() as tmp:
            for path, data in FILES.items():
                out = Path(tmp) / path
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
            r = subprocess.run([sys.executable, "-m", "ipe_web_kit.geocheck", tmp, "--config", str(ROOT / "geo.json")],
                               capture_output=True, text=True, env={"PYTHONPATH": str(ROOT / "vendor"), "PATH": "/usr/bin:/bin"})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_stale_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            for path, data in FILES.items():
                out = Path(tmp) / path
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
            r = subprocess.run([sys.executable, str(ROOT / "scripts/build_site.py"), "--check", "--out", tmp],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class LayoutTests(unittest.TestCase):
    def test_layout_css(self):
        css = (ROOT / "assets/bloomcall.css").read_text(encoding="utf-8")
        rules = {sel.strip(): " ".join(body.split()) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)}
        self.assertIn("display: flex;", rules["body"])
        self.assertIn("flex-direction: column;", rules["body"])
        self.assertIn("min-height: 100dvh;", rules["body"])
        self.assertIn("flex: 1 0 auto;", rules["main"])
        self.assertIn("word-break: keep-all;", rules[":lang(ko) body"])
        self.assertIn("overflow-wrap: break-word;", rules["body"])


if __name__ == "__main__":
    unittest.main()
