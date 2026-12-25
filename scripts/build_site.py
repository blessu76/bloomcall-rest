#!/usr/bin/env python3
"""Build the static Bloom Call site into _site/ (or check it for drift with --check).

Sources: content/copy.json (12 languages), assets/, public/, geo.json.
Output is _site/ (git-ignored; built fresh in CI). public/ holds committed statics (CNAME, .nojekyll).
"""
import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "public"
OUT = ROOT / "_site"
sys.path.insert(0, str(ROOT / "vendor"))

from ipe_web_kit import geo, jsonld, langswitch, languages, llms, seo, sitemap, ui
from ipe_web_kit.seo import esc
from ipe_web_kit.version import AppVersion

DOMAIN = (PUBLIC / "CNAME").read_text(encoding="utf-8").strip()
BASE = "https://" + DOMAIN
PRIVACY_SHARED = "https://ipe.rest/privacy/"
TERMS_SHARED = "https://ipe.rest/legal/"
APP_VERSION = AppVersion.parse("1.0.0")
COPY = json.loads((ROOT / "content/copy.json").read_text(encoding="utf-8"))
GEO = geo.load(ROOT / "geo.json")
SECTIONS = ("", "play/", "journal/", "privacy/", "terms/")
SOON = "soon"


def route(lang, section=""):
    return "/" + ("" if lang == languages.DEFAULT else f"{lang}/") + section


def alternate_urls(section):
    return {lang: BASE + route(lang, section) for lang in languages.SUPPORTED}


def asset_url(name, data):
    return f"/assets/{name}?v={hashlib.sha256(data).hexdigest()[:10]}"


def game_data(lang, copy):
    return jsonld.script(jsonld.graph(
        seo.ORG,
        jsonld.softwareapplication(
            copy["name"] + " - " + copy["subname"],
            url=BASE + route(lang),
            category="GameApplication",
            os=["iOS", "Android"],
            description=copy["description"],
            image=BASE + "/assets/design/og.svg",
            publisher=seo.org_ref(),
            mobile=True,
            extra={"inLanguage": lang, "genre": ["Casual", "Action"], "numberOfPlayers": {"@type": "QuantitativeValue", "value": 1}},
        ),
    ))


def facts(copy):
    return "".join(f"<li>{esc(item)}</li>" for item in (copy["round"], copy["lives"], copy["goal"]))


def render_home(lang, copy):
    rules = "".join(f"<li>{esc(rule)}</li>" for rule in copy["rules"])
    return f"""<section class="hero wrap">
  <div class="hero-copy">
    <p class="tagline">{esc(copy["tagline"])}</p>
    <h1>{esc(copy["name"])}</h1>
    <p class="hero-sub">{esc(copy["subname"])}</p>
    <p class="hero-line">{esc(copy["hero"])}</p>
    <p class="intro">{esc(copy["description"])}</p>
    <div class="actions">
      <a class="action" href="{route(lang, 'play/')}">{esc(copy["how"])}</a>
      <button type="button" disabled class="action store">{esc(copy["appTitle"])} <span>{esc(copy[SOON])}</span></button>
    </div>
  </div>
  <ul class="facts">{facts(copy)}</ul>
</section>
<section class="how wrap">
  <div><h2>{esc(copy["how"])}</h2><ol>{rules}</ol></div>
</section>"""


def render_detail(lang, section, copy):
    back = f'<a class="back" href="{route(lang)}">{esc(copy["home"])}</a>'
    if section == "play/":
        steps = "".join(f"<li>{esc(step)}</li>" for step in copy["steps"])
        return f"""<section class="page wrap">
  <h1>{esc(copy["how"])}</h1>
  <p class="intro">{esc(copy["playIntro"])}</p>
  <section class="page-section"><ol class="steps">{steps}</ol></section>
  <ul class="facts">{facts(copy)}</ul>
  {back}
</section>"""
    if section == "journal/":
        return f"""<section class="page wrap">
  <h1>{esc(copy["journal"])}</h1>
  <p class="intro">{esc(copy["journalIntro"])}</p>
  <p class="empty">{esc(copy["journalEmpty"])}</p>
  {back}
</section>"""
    if section == "privacy/":
        return f"""<section class="page wrap">
  <h1>{esc(copy["privacy"])}</h1>
  <p class="intro">{esc(copy["privacyIntro"])}</p>
  <section class="page-section"><p>{esc(copy["privacyBody"])}</p></section>
  <section class="page-section"><a href="{PRIVACY_SHARED}">{esc(copy["policyShared"])}</a></section>
  {back}
</section>"""
    if section == "terms/":
        return f"""<section class="page wrap">
  <h1>{esc(copy["terms"])}</h1>
  <p class="intro">{esc(copy["termsIntro"])}</p>
  <section class="page-section"><p>{esc(copy["termsBody"])}</p></section>
  <section class="page-section"><a href="{TERMS_SHARED}">{esc(copy["policySharedTerms"])}</a></section>
  {back}
</section>"""
    return f'<section class="page wrap"><h1>{esc(copy["missing"])}</h1>{back}</section>'


def render_page(lang, section, stylesheets, scripts, artwork):
    copy = COPY[lang]
    is_home = section == ""
    missing = section == "404.html"
    brand = copy["name"]
    title = {
        "": f'{brand} — {copy["tagline"]}',
        "play/": f'{copy["how"]} — {brand}',
        "journal/": f'{copy["journal"]} — {brand}',
        "privacy/": f'{copy["privacy"]} — {brand}',
        "terms/": f'{copy["terms"]} — {brand}',
        "404.html": f'404 — {brand}',
    }[section]
    desc = {
        "": copy["description"], "play/": copy["playIntro"], "journal/": copy["journalIntro"],
        "privacy/": copy["privacyIntro"], "terms/": copy["termsIntro"], "404.html": copy["missing"],
    }[section]
    description = esc(seo.meta_desc(desc))
    url = BASE + route(lang, section)
    indexing = (
        '<meta name="robots" content="noindex,follow">'
        if missing else
        f'<link rel="canonical" href="{url}">\n'
        + seo.alternate_links(alternate_urls(section), x_default=BASE + route("en", section))
    )
    metadata = game_data(lang, copy) if is_home else ""
    stylesheet_tags = "\n".join(f'<link rel="stylesheet" href="{esc(path)}">' for path in stylesheets)
    lang_entry = " data-language-entry" if lang == "en" and not missing else ""
    select = langswitch.select_html(lang, lambda code: route(code, "" if missing else section))
    content = render_home(lang, copy) if is_home else render_detail(lang, section, copy)
    return f"""<!doctype html>
<html lang="{lang}" dir="{langswitch.dir_for(lang)}"{lang_entry}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title>
<meta name="description" content="{description}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="{esc(brand)}">
<meta property="og:title" content="{esc(title)}">
<meta property="og:description" content="{description}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{esc(BASE + artwork['og'])}">
<meta name="twitter:card" content="summary_large_image">
{indexing}
{stylesheet_tags}
{metadata}
{langswitch.script(scripts)}
<script defer src="{esc(scripts["local"])}"></script>
</head>
<body>
<header class="masthead">
  <div class="wrap">
    <a class="wordmark" href="{route(lang)}"><span class="brand-mark" aria-hidden="true">✿</span>{esc(brand)}</a>
    <div class="header-links"><a href="{route(lang, 'journal/')}">{esc(copy["journal"])}</a>{select}</div>
  </div>
</header>
<main>
{content}
</main>
<footer class="footer">
  <div class="wrap">
    <div class="footer-links"><a href="{route(lang, 'terms/')}">{esc(copy["terms"])}</a><a href="{route(lang, 'privacy/')}">{esc(copy["privacy"])}</a></div>
    {ui.studio_line(label="", year=2026, version=APP_VERSION)}
  </div>
</footer>
</body>
</html>
"""


def sitemap_xml(pages):
    entries = []
    for section in SECTIONS:
        alts = alternate_urls(section)
        x_default = alts["en"]
        for lang in languages.SUPPORTED:
            entries.append({
                "loc": alts[lang], "lang": lang, "type": section.strip("/") or "home",
                "alternates": dict(alts), "x_default": x_default,
            })
    problems = sitemap.check(entries, langs=list(languages.SUPPORTED))
    if problems:
        raise ValueError("sitemap: " + "; ".join(problems))
    return sitemap.build(entries, BASE, split=(), today=pages["today"])["sitemap.xml"]


def robots_txt():
    return geo.render_robots(GEO)


def llms_txt(pages):
    cfg = dict(GEO)
    cfg["langs"] = list(languages.SUPPORTED)
    cfg["llms"] = {
        "name": "Bloom Call",
        "summary": "A listen-and-freeze schoolyard game by ipe studio. Walk while the caller chants, freeze when it stops, and reach the tree 100 meters ahead.",
        "links": [
            ["Game overview", BASE + "/"],
            ["How to play", BASE + "/play/"],
            ["Journal", BASE + "/journal/"],
            ["Privacy policy", PRIVACY_SHARED],
            ["Terms of use", TERMS_SHARED],
        ],
    }
    return llms.build(cfg, posts=[])


def expected_files(pages):
    css = (ROOT / "assets/bloomcall.css").read_bytes()
    script = (ROOT / "assets/language.js").read_bytes()
    og = (ROOT / "assets/design/og.svg").read_bytes()
    artwork = {"og": asset_url("design/og.svg", og)}
    css_urls = (
        f"/assets/ipe-kit.css?v={ui.css_version()}",
        asset_url("bloomcall.css", css),
    )
    scripts = {"js": f"/assets/ipe-lang.js?v={langswitch.asset_version()}", "local": asset_url("language.js", script)}
    files = {
        "CNAME": DOMAIN + "\n",
        ".nojekyll": b"",
        "assets/bloomcall.css": css,
        "assets/language.js": script,
        "assets/ipe-kit.css": ui.CSS.read_bytes(),
        "assets/ipe-lang.js": langswitch.JS.read_bytes(),
        "assets/design/og.svg": og,
        "robots.txt": robots_txt(),
        "sitemap.xml": sitemap_xml(pages),
        "404.html": render_page("en", "404.html", css_urls, scripts, artwork),
    }
    files.update(llms_txt(pages))
    for lang in languages.SUPPORTED:
        for section in SECTIONS:
            files[route(lang, section).lstrip("/") + "index.html"] = render_page(lang, section, css_urls, scripts, artwork)
    return {path: text.encode("utf-8") if isinstance(text, str) else text for path, text in files.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--out", default=str(OUT), help="output dir (default _site)")
    args = parser.parse_args()
    import datetime as dt
    today = dt.datetime.now(seo.KST).date().isoformat()
    pages = {"today": today}
    files = expected_files(pages)
    target = Path(args.out)
    if args.check:
        root = target if target.is_absolute() else ROOT / target
        actual = {f.relative_to(root).as_posix() for f in root.rglob("*") if f.is_file()}
        stale = sorted(set(files) ^ actual)
        stale.extend(p for p in sorted(set(files) & actual) if (root / p).read_bytes() != files[p])
        if stale:
            print("Stale output. Run python3 scripts/build_site.py:", *stale, sep="\n", file=sys.stderr)
            return 1
        print(f"Static output matches ({len(files)} files)")
        return 0
    if target.exists():
        shutil.rmtree(target)
    for path, data in files.items():
        output = target / path
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)
    print(f"Built {len(files)} files in {target.relative_to(ROOT) if target.is_absolute() else target}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
