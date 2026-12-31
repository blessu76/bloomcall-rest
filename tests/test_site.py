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

# 콘텐츠에 적힌 날짜에서 나온다 — 어느 날 돌려도 같은 결과.
TODAY = site.SITE["lastmod"]
FILES = site.expected_files({"today": TODAY})
TEXT = {p: b.decode("utf-8") for p, b in FILES.items() if not p.endswith((".png", ".ico"))}

# 사이트가 실제로 나가는 외부 호스트 — 이 목록 밖으로 나가면 실패.
EXTERNAL_HOSTS = {"ipe.rest", "bloomcall.ipe.rest"}
# 번역이 en 과 똑같아도 되는 고유명사·브랜드 (언어별 미번역 검출 예외).
UNTRANSLATED_OK = {"name", "subname", "appTitle"}
# 언어에 따라 철자가 정당하게 같은 낱말 — 미번역이 아니다.
SHARED_WORDS = {("fr", "journal"), ("de", "journal")}
# 원작·플랫폼 이름 — 대소문자 구분 없이 사이트·copy.json 어디에도 나오면 실패.
FORBIDDEN_TERMS = (
    "오징어게임", "오징어 게임",       # ko
    "イカゲーム",                      # ja
    "魷魚遊戲",                        # zh-Hant
    "calamar",                        # es / pt-BR
    "Round 6",                        # en
    "TestFlight",                     # 배포 채널명
    "Squid Game", "Red Light Green Light", "Squid", "Red Light",  # 기존
)
# 원작 이름의 언어별 표기 — 해당 언어 본문·copy.json 에만 있으면 실패.
# (fr·de·id·th·vi·tr 은 원작을 가리키는 자체 제목을 절대 쓰지 않는다.)
FORBIDDEN_TERMS_BY_LANG = {
    "fr": ("Le Jeu du calmar", "Jeu du calmar", "jeu du calmar"),
    "de": ("Tintenfischspiel", "Tintenfisch-Spiel"),
    "id": ("Permainan Cumi", "permainan cumi"),
    "th": ("สควิดเกม", "สควิด เกม"),
    "vi": ("Trò chơi con mực", "trò chơi con mực"),
    "tr": ("Kalamar Oyunu", "kalamar oyunu"),
}
# 「사람이 녹음한 실제 음성」처럼 읽히는 표현 — 지금 목소리는 합성 음성이라 사실과 다르다.
# 다시 들어오면 실패(대소문자 무시). 뜻을 바꾸지 않고 표현만 합성 음성에 맞춘다.
RECORDED_VOICE_PHRASES = (
    "실제 음성", "실제 목소리", "사람 목소리", "녹음한 목소리", "육성",  # ko
    "real voice", "real voices", "recorded voice", "human voice", "a real actor",  # en
    "生の声", "実際の声", "収録した声", "録音した音声",  # ja
    "真人配音", "真人語音", "錄製的",  # zh-Hant
    "voz real", "voz humana", "voz gravada", "voz de verdad",  # es
    "voz real", "voz humana", "voz gravada",  # pt-BR
    "voix réelle", "voix réelles", "voix humaine", "voix enregistrée",  # fr
    "echte stimme", "aufgenommene stimme", "menschliche stimme",  # de
    "suara asli", "suara manusia", "suara rekaman",  # id
    "เสียงจริง", "เสียงคนจริง", "เสียงบันทึก",  # th
    "giọng thật", "giọng người thật", "giọng thu âm",  # vi
    "gerçek ses", "insan sesi", "kaydedilmiş ses",  # tr
)
# 광고·구매 유무를 단정하는 표현 — 소개 글에는 쓰지 않는다.
NO_ADS_FREE_CLAIMS = (
    "광고 없", "광고가 없", "광고 없는", "구매 없", "구매가 없",  # ko
    "no ads", "ad-free", "ad free", "no in-app purchases", "no purchases",  # en
    "広告なし", "広告はありません", "課金なし",  # ja
    "無廣告", "沒有廣告",  # zh-Hant
    "sin anuncios", "sem anúncios", "sin publicidad",  # es / pt-BR
    "sans publicité", "sans pub", "aucune publicité",  # fr
    "werbefrei", "keine werbung", "ohne werbung",  # de
    "tanpa iklan", "tanpa iklan",  # id
    "ไม่มีโฆษณา", "ไม่มีค่าใช้จ่าย", "ไม่มีโฆษณาแฝง",  # th
    "không quảng cáo", "không có quảng cáo",  # vi
    "reklamsız", "reklam yok",  # tr
)
# 비한국어 본문에 한글이 섞이면 실패. 언어 이름 표기처럼 정당한 자리만 여기 적어 예외로 둔다.
HANGEUL_IN_NON_KO_OK = set()  # {(lang, key)} — 지금은 없다.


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


class _LinkTextParser(HTMLParser):
    # 각 <a> 의 href 와 안쪽 글자를 짝지어 모은다(링크 이름표 확인용).
    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.links = []
        self._href = None
        self._text = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append({"href": self._href, "text": "".join(self._text).strip()})
            self._href = None


def _labeled_links(path):
    return _LinkTextParser(TEXT[path]).links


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

    def test_jsonld_has_no_rating_or_offer(self):
        for lang in languages.SUPPORTED:
            with self.subTest(lang=lang):
                graph = json.loads(
                    TEXT[page_path(lang)].split('<script type="application/ld+json">', 1)[1].split("</script>", 1)[0]
                )["@graph"]
                for node in graph:
                    self.assertNotIn("aggregateRating", node)
                    self.assertNotIn("offers", node)
                    self.assertNotIn("numberOfPlayers", node)

    def test_forbidden_terms_absent_everywhere(self):
        # 원작·플랫폼 이름이 어느 언어·어느 페이지에도 남지 않아야 한다.
        joined = "\n".join(TEXT.values()).lower()
        for banned in FORBIDDEN_TERMS:
            with self.subTest(term=banned):
                self.assertNotIn(banned.lower(), joined)

    def test_forbidden_terms_absent_in_copy(self):
        # 생성기 밖 원문(content/copy.json)에도 금지어가 없어야 한다 —
        # 사이트에 안 나와도 원문에 남으면 다음 빌드에서 되살아난다.
        for lang, copy in site.COPY.items():
            for key, value in copy.items():
                values = value if isinstance(value, list) else [value]
                for text in values:
                    for banned in FORBIDDEN_TERMS:
                        with self.subTest(lang=lang, key=key, term=banned):
                            self.assertNotIn(banned.lower(), text.lower())

    def test_play_page_explains_rules(self):
        for lang in languages.SUPPORTED:
            html = TEXT[page_path(lang, "play/")]
            with self.subTest(lang=lang):
                self.assertIn(f"<h1>{site.esc(site.COPY[lang]['how'])}</h1>", html)
                for step in site.COPY[lang]["steps"]:
                    self.assertIn(f"<li>{site.esc(step)}</li>", html)

    def test_journal_present(self):
        for lang in languages.SUPPORTED:
            html = TEXT[page_path(lang, "journal/")]
            with self.subTest(lang=lang):
                self.assertIn(f"<h1>{site.esc(site.COPY[lang]['journal'])}</h1>", html)

    def test_no_privacy_or_terms_pages_in_build(self):
        # 자체 처리방침·약관 페이지는 없다 — 공통 문서는 ipe.rest 에 있다.
        for path in FILES:
            with self.subTest(path=path):
                self.assertIsNone(re.search(r"(^|/)(privacy|terms)/", path), path)

    def test_copy_has_no_unused_policy_keys(self):
        dropped = {"privacyIntro", "termsIntro", "policyShared", "policySharedTerms", "privacyBody", "termsBody"}
        for lang, copy in site.COPY.items():
            with self.subTest(lang=lang):
                self.assertFalse(dropped & set(copy), dropped & set(copy))
                self.assertIn("privacy", copy)
                self.assertIn("terms", copy)

    def test_home_shows_app_text(self):
        for lang in languages.SUPPORTED:
            with self.subTest(lang=lang):
                self.assertIn(site.esc(site.COPY[lang]["appText"]), TEXT[page_path(lang)])

    def test_home_has_hero_steps_voice_and_journal(self):
        for lang in languages.SUPPORTED:
            with self.subTest(lang=lang):
                page = Page(page_path(lang))
                self.assertEqual(len(page.find("figure", **{"class": "hero-art"})), 1)
                image, = page.find("img")
                self.assertEqual((image["width"], image["height"]), ("750", "1000"))
                self.assertTrue(image["alt"])
                self.assertEqual(len(page.find("span", **{"class": "step-number"})), 3)
                self.assertEqual(len(page.find("span", **{"class": "speed-meter"})), 5)
                self.assertIn(site.esc(site.COPY[lang]["voiceTitle"]), TEXT[page_path(lang)])
                self.assertIn(site.esc(site.COPY[lang]["voiceText"]), TEXT[page_path(lang)])
                self.assertEqual(len(page.find("section", **{"class": "journal-card wrap"})), 1)

    def test_no_language_reuses_english_text(self):
        keys = [k for k in site.COPY["en"] if k not in UNTRANSLATED_OK]
        for lang in languages.SUPPORTED:
            if lang == "en":
                continue
            for key in keys:
                if (lang, key) in SHARED_WORDS:
                    continue
                en, other = site.COPY["en"][key], site.COPY[lang][key]
                if isinstance(en, list):
                    for i, (a, b) in enumerate(zip(en, other)):
                        with self.subTest(lang=lang, key=key, i=i):
                            self.assertNotEqual(a, b, f"{lang}.{key}[{i}] is identical to en")
                else:
                    with self.subTest(lang=lang, key=key):
                        self.assertNotEqual(en, other, f"{lang}.{key} is identical to en")

    def test_built_for_another_date(self):
        other = site.expected_files({"today": "2027-01-15"})
        self.assertEqual(set(other), set(FILES))
        self.assertIn("2027-01-15", other["sitemap.xml"].decode("utf-8"))
        self.assertIn(TODAY, FILES["sitemap.xml"].decode("utf-8"))


# 지난 문구 교정에서 새로 생긴 잘못된 표현 — 다시 나오지 않게 막는다.
BANNED_PHRASES = (
    "안팝", "되푸리", "글자 띄로", "외칭",            # ko 오타
    "can not",                                        # en
    "พี่เลี้ยง", "หน้าจ้าง",                            # th (보모·오타)
    "gehen zur Bank", "van al banco",                # de/es 벤치→은행
    "vão para o banco", "banka gider",               # pt-BR/tr 벤치→은행
    "recomeça a mesma rodada do 0.",                 # pt-BR 거리 없이
    "dreht sich um und ruft",                        # de 등 돌리기=돌아보기
    "arkasını döner ve", "arkasını döner ve Korece",  # tr 등 돌리기=돌아보기
)
# 0.42초 앞에 '약'에 해당하는 말이 있어야 하는 낱말 — 언어별로 하나.
APPROX = (
    "about", "약", "約", "约", "unos", "cerca de", "environ", "etwa",
    "sekitar", "ราว", "khoảng", "yaklaşık",
)


class CopyRegressionTests(unittest.TestCase):
    def test_banned_phrases_absent_in_copy(self):
        for lang, copy in site.COPY.items():
            for key, value in copy.items():
                values = value if isinstance(value, list) else [value]
                for text in values:
                    for bad in BANNED_PHRASES:
                        with self.subTest(lang=lang, key=key, phrase=bad):
                            self.assertNotIn(bad, text)

    def test_banned_phrases_absent_in_built_site(self):
        joined = "\n".join(TEXT.values())
        for bad in BANNED_PHRASES:
            with self.subTest(phrase=bad):
                self.assertNotIn(bad, joined)

    def _wobble_sentences(self, lang):
        copy = site.COPY[lang]
        for key in ("description", "steps"):
            value = copy[key]
            values = value if isinstance(value, list) else [value]
            for text in values:
                if "0.42" in text or "0,42" in text:
                    yield key, text

    def test_wobble_seconds_are_approximate_in_every_language(self):
        for lang in languages.SUPPORTED:
            for key, text in self._wobble_sentences(lang):
                with self.subTest(lang=lang, key=key):
                    head, _, _ = text.partition("0.42" if "0.42" in text else "0,42")
                    self.assertTrue(
                        any(word in head[-24:] for word in APPROX),
                        f"{lang}.{key}: 0.42 앞에 '약' 표현이 없습니다 — {text[-40:]}",
                    )

    def test_thai_uses_hide_and_seek_tagger_not_nanny(self):
        joined = "\n".join(
            v if isinstance(v, str) else "\n".join(v)
            for v in site.COPY["th"].values()
        )
        self.assertNotIn("พี่เลี้ยง", joined)
        self.assertIn("คน", joined)

    def _copy_texts(self):
        for lang, copy in site.COPY.items():
            for key, value in copy.items():
                values = value if isinstance(value, list) else [value]
                for i, text in enumerate(values):
                    yield lang, key, i, text

    def test_no_recorded_voice_claims(self):
        # 「사람이 녹음한 실제 음성」처럼 읽히는 표현이 원문·사이트에 다시 들어오면 실패.
        # 지금 목소리는 합성 음성이다(appText·voiceTitle 이 그렇게 안내한다).
        for lang, key, i, text in self._copy_texts():
            low = text.lower()
            for bad in RECORDED_VOICE_PHRASES:
                with self.subTest(lang=lang, key=key, i=i, phrase=bad):
                    self.assertNotIn(bad.lower(), low)
        joined = "\n".join(TEXT.values()).lower()
        for bad in RECORDED_VOICE_PHRASES:
            with self.subTest(site=True, phrase=bad):
                self.assertNotIn(bad.lower(), joined)

    def test_no_free_and_no_ads_flat_claim(self):
        # 광고·구매 유무를 단정하는 표현이 원문·사이트에 들어오면 실패.
        for lang, key, i, text in self._copy_texts():
            low = text.lower()
            for bad in NO_ADS_FREE_CLAIMS:
                with self.subTest(lang=lang, key=key, i=i, phrase=bad):
                    self.assertNotIn(bad.lower(), low)
        joined = "\n".join(TEXT.values()).lower()
        for bad in NO_ADS_FREE_CLAIMS:
            with self.subTest(site=True, phrase=bad):
                self.assertNotIn(bad.lower(), joined)

    def test_original_title_absent_in_specific_languages(self):
        # fr·de·id·th·vi·tr 은 원작 이름을 그 언어 표기로도 쓰지 않는다.
        for lang, terms in FORBIDDEN_TERMS_BY_LANG.items():
            joined = "\n".join(
                v if isinstance(v, str) else "\n".join(v)
                for v in site.COPY[lang].values()
            )
            for term in terms:
                with self.subTest(lang=lang, term=term):
                    self.assertNotIn(term.lower(), joined.lower())
            for section in site.SECTIONS:
                with self.subTest(lang=lang, section=section, where="site"):
                    page = TEXT[page_path(lang, section)].lower()
                    for term in terms:
                        self.assertNotIn(term.lower(), page)

    def test_no_hangeul_in_non_korean_copy(self):
        # ko 말고 다른 언어의 본문에 한글이 섞이면 실패(언어 이름 표기 등 정당한 자리는 예외).
        hangeul = re.compile(r"[\uac00-\ud7a3]")
        for lang, key, i, text in self._copy_texts():
            if lang == "ko" or (lang, key) in HANGEUL_IN_NON_KO_OK:
                continue
            with self.subTest(lang=lang, key=key, i=i):
                self.assertIsNone(hangeul.search(text), f"{lang}.{key}[{i}]: {text[:60]}")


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

    def test_content_hashed_asset_urls_match_bytes(self):
        # 12개 언어의 홈·play·journal(+404) 모든 HTML 에서 이 사이트가 직접 해시를 붙이는
        # `/assets/…?v=해시`(sha256 앞 10자리)를 모아 실제 그 자산 바이트와 대조한다.
        # (파일이 바뀌면 ?v= 가 따라오지 않아 옛 캐시가 남는 것을 막는다.)
        # 키트 자산(ipe-kit.css·ipe-lang.js)은 키트 자체 버전 체계를 쓰므로 여기서 제외한다.
        own_assets = (
            "bloomcall.css", "language.js", "og.png", "design/schoolyard.png",
            "apple-touch-icon.png", "favicon-32.png", "favicon.ico",
        )
        pattern = re.compile(r'/assets/([^"?]+)\?v=([0-9a-f]{10})(?![0-9a-f])')
        referenced = {}  # 자산 경로 → 이번에 확인한 해시 집합
        pages = [page_path(lang, section) for lang in languages.SUPPORTED for section in site.SECTIONS]
        pages.append("404.html")
        for path in pages:
            for match in pattern.finditer(TEXT[path]):
                name, version = match.group(1), match.group(2)
                with self.subTest(path=path, asset=name):
                    key = "assets/" + name
                    self.assertIn(key, FILES, f"{path}: 없는 자산 {name}")
                    expected = hashlib.sha256(FILES[key]).hexdigest()[:10]
                    self.assertEqual(version, expected, f"{path}: {name} 해시 불일치")
                referenced.setdefault(key, set()).add(version)
        # 자기 해시를 붙이는 자산은 모든 페이지에서 같은 값이어야 한다.
        for key, versions in referenced.items():
            with self.subTest(asset=key):
                self.assertEqual(len(versions), 1, f"{key}: 페이지마다 다른 해시 {versions}")
        # 사이트가 실제로 붙이는 자산은 하나도 빠짐없이 위 대조를 거쳐야 한다.
        for asset in own_assets:
            with self.subTest(asset=asset):
                self.assertIn("assets/" + asset, referenced, f"{asset} 이 어느 페이지에서도 ?v= 로 참조되지 않음")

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
        self.assertFalse(any(re.search(r"/(privacy|terms)/$", loc) for loc in locs))
        self.assertEqual(TEXT["CNAME"].strip(), site.DOMAIN)
        self.assertIn(f"{site.BASE}/play/", TEXT["llms.txt"])

    def test_404_is_noindex(self):
        page = Page("404.html")
        self.assertEqual(len(page.find("meta", name="robots", content="noindex,follow")), 1)

    # 공통 문서의 기대 주소를 시험에 직접 적는다(함수에서 가져오지 않는다).
    # 한국어 → 한국어 문서, 그 밖의 언어와 404 → 영어 문서.
    SHARED_TERMS_KO = "https://ipe.rest/ko/legal/terms/"
    SHARED_PRIVACY_KO = "https://ipe.rest/ko/legal/privacy/"
    SHARED_TERMS_EN = "https://ipe.rest/en/legal/terms/"
    SHARED_PRIVACY_EN = "https://ipe.rest/en/legal/privacy/"

    def test_footer_links_go_to_shared_documents(self):
        # 12개 언어 모든 페이지(404 포함)의 바닥글이 공통 문서 두 주소로 간다.
        pages = [(lang, page_path(lang, section)) for lang in languages.SUPPORTED for section in site.SECTIONS]
        pages.append(("en", "404.html"))
        for lang, path in pages:
            with self.subTest(lang=lang, path=path):
                # 한국어 페이지만 한국어 문서, 그 밖의 언어와 404 는 영어 문서로 간다.
                ko = lang == "ko"
                terms_href = self.SHARED_TERMS_KO if ko else self.SHARED_TERMS_EN
                privacy_href = self.SHARED_PRIVACY_KO if ko else self.SHARED_PRIVACY_EN
                # 링크의 이름표(그 언어의 「약관」「처리방침」 문구)와 주소의 짝을 함께 확인한다.
                links = Page(path).find("a")
                self.assertIn({"href": terms_href, "text": site.COPY[lang]["terms"]}, _labeled_links(path))
                self.assertIn({"href": privacy_href, "text": site.COPY[lang]["privacy"]}, _labeled_links(path))
                # 공통 약관은 언어별 경로만 있다(https://ipe.rest/legal/ 는 404).
                self.assertNotIn("https://ipe.rest/legal/", TEXT[path])
                self.assertNotIn("https://ipe.rest/privacy/", TEXT[path])

    def test_no_internal_policy_links(self):
        # 사이트 안 어디에도 자체 /privacy/·/terms/ 주소가 남지 않는다.
        # 절대(https://bloomcall.ipe.rest/privacy/)·상대(../privacy/, privacy/, ./terms/) 모두 잡는다.
        # ipe.rest 공통 문서(/ko|en/legal/...)는 허용한다.
        forbidden = re.compile(r'(?:^|/)\.?\.?/?(?:privacy|terms)/$')
        for path, text in TEXT.items():
            hrefs = re.findall(r'(?:href|src|loc)="([^"]+)"', text)
            for url in hrefs:
                parsed = urlsplit(url)
                # ipe.rest 공통 문서는 이 사이트가 아니라 공통 자원이므로 통과.
                if parsed.netloc == "ipe.rest" and parsed.path.startswith("/legal/"):
                    continue
                if parsed.netloc == "ipe.rest":
                    continue
                with self.subTest(path=path, url=url):
                    self.assertIsNone(
                        forbidden.search(parsed.path) or forbidden.search(parsed.path + "/"),
                        f"{path}: 자체 정책 링크 {url}",
                    )
        # 남은 자체 호스트 절대 주소(경로가 /privacy/·/terms/)도 막는다.
        pattern = re.compile(r'bloomcall\.ipe\.rest(?:/[a-z]{2})?/(?:privacy|terms)/')
        for path, text in TEXT.items():
            with self.subTest(path=path):
                self.assertIsNone(pattern.search(text), path)

    def test_external_links_are_allowlisted(self):
        for path, text in TEXT.items():
            if not path.endswith((".html", ".txt", ".xml")):
                continue
            for attr in re.findall(r'(?:href|src|loc)="(https?://[^"]+)"', text):
                host = urlsplit(attr).netloc
                with self.subTest(path=path, url=attr):
                    self.assertIn(host, EXTERNAL_HOSTS)

    def test_no_python_files_in_site(self):
        for path in FILES:
            self.assertFalse(path.endswith(".py"), path)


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

    def test_stale_output_fails_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            for path, data in FILES.items():
                out = Path(tmp) / path
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
            # 오래된 산출물을 흉내 낸다 — 바이트 하나만 바꿔도 --check 는 실패해야 한다.
            (Path(tmp) / "sitemap.xml").write_bytes(b"stale")
            r = subprocess.run([sys.executable, str(ROOT / "scripts/build_site.py"), "--check", "--out", tmp],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)


class SafetyTests(unittest.TestCase):
    def test_out_refuses_dangerous_paths(self):
        for bad in (str(ROOT), str(Path.home()), "/"):
            with self.subTest(path=bad):
                with self.assertRaises(SystemExit):
                    site.safe_out_dir(bad)

    def test_out_refuses_outside_repo_and_tmp(self):
        with self.assertRaises(SystemExit):
            site.safe_out_dir("/opt/ipe-not-a-build-dir")

    def test_out_allows_temp_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "site"
            self.assertEqual(site.safe_out_dir(str(target)), target.resolve())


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

    def test_cartoon_tokens_and_touch_targets(self):
        css = (ROOT / "assets/bloomcall.css").read_text(encoding="utf-8")
        self.assertNotIn("--warm-", css)
        for token in ("--ink:", "--cream:", "--panel-dark:", "--bloom-soft:", "--button-light:"):
            self.assertIn(token, css)
        for selector in (".header-links a, .footer-links a", ".action", ".page-section a, .page .back"):
            self.assertRegex(css, re.escape(selector) + r"[^\{]*\{[^}]*min-height: (?:4[4-9]|[5-9][0-9])px")


if __name__ == "__main__":
    unittest.main()
