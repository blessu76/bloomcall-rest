# bloomcall-rest — bloomcall.ipe.rest

「무궁화 술래놀이 / Bloom Call - Listen & Freeze」 소개 웹(ipe_web_kit · GitHub Pages).

## 로컬 빌드와 검사

Python 3.9 이상이 필요합니다. 비공개 웹킷은 로컬에 설치하고 `vendor/ipe_web_kit.lock`으로 버전을 고정합니다.

```sh
python3 scripts/kit_lock.py sync --kit ~/Developer/ipe_web_kit
python3 scripts/build_site.py
bash scripts/check.sh
python3 -m http.server 8000 --bind 127.0.0.1 --directory _site
```

- 문구는 `content/copy.json`(12개 언어), 화면 스타일과 언어 진입 처리는 `assets/`.
- 정적 생성물은 `_site/`(gitignore, CI 가 빌드)로 나옵니다. 커밋되는 정적 파일은 `public/`(CNAME · .nojekyll).
- `geo.json` 이 robots.txt · sitemap 언어 목록의 정본입니다. 바꾸면 `python3 scripts/build_site.py` 로 다시 빌드합니다.

## check.sh 가 하는 일

1. `scripts/kit_lock.py check` — `vendor/ipe_web_kit/` 가 잠금과 같은지.
2. `scripts/build_site.py` — `_site/` 생성.
3. `python3 -m ipe_web_kit.geocheck _site --config geo.json` — GEO 규칙(h1 · canonical · OG · JSON-LD · sitemap · robots) 검사. 문제가 있으면 종료 코드 1이라 check.sh 가 멈춥니다.
4. `python3 -m unittest discover -s tests`.

## GitHub Pages

출력물은 `_site/`(CI 빌드)에 있습니다. Pages 소스가 GitHub Actions로 설정되면 **Deploy Bloom Call to GitHub Pages** 워크플로가 `check` 게이트를 통과한 뒤 배포합니다. 비공개 킷은 `IPE_WEB_KIT_DEPLOY_KEY` 시크릿(읽기 전용 deploy key)으로 받습니다. CNAME은 `bloomcall.ipe.rest`입니다.
