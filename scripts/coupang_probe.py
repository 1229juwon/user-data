"""쿠팡 접속 확인(1단계) 스크립트 — 본 수집기에 포함되지 않는 단독 진단용.

목적: 쿠팡 검색 결과 페이지를 자동화 도구로 열 수 있는지 실제로 확인하고,
결과(성공·실패, 응답 코드, 헤더, 화면)를 기록한다.

운영 규칙 (CLAUDE.md 6장 크롤링 규칙 준용):
- 로그인, 쿠키 주입, CAPTCHA 우회, 프록시, User-Agent·지문 위장을 하지 않는다.
- 시도마다 요청 1회, 재시도 없음. 시도 사이 고정 간격 3초 이상.
- 차단되면 그대로 기록하고 다음 시도로 넘어간다(차단을 넘기 위한 반복 없음).

시도 목록:
  A. robots.txt 조회 (httpx 기본 설정)
  B. 검색 결과 페이지 단순 HTTP GET (httpx 기본 설정, 브라우저 아님)
  C. Playwright Chromium headless (기존 YouTube 워커와 같은 설정)
  D. Playwright Chromium 창 표시 모드(headed) — 일반 브라우저 실행 형태. 위장 옵션 없음.
     C와 비교해 headless 여부가 차단 원인인지 구분하기 위한 진단용.

실행: .\\.venv\\Scripts\\python.exe scripts\\coupang_probe.py --query 비타민
결과: docs/coupang-probe/<시각>/ 아래 result.json, 응답 본문, 화면 캡처
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx

PROJECT_ROOT = Path(__file__).resolve().parents[1]
INTERVAL_SEC = 3.0
TIMEOUT_SEC = 30
SEARCH_URL = "https://www.coupang.com/np/search?q={q}"
ROBOTS_URL = "https://www.coupang.com/robots.txt"

# 응답 헤더 중 차단 솔루션 식별에 쓰는 것만 기록한다.
INTERESTING_HEADERS = (
    "server", "content-type", "content-length", "location", "x-cache",
    "akamai-grn", "x-akamai-transformed", "server-timing", "x-reference-error",
    "cache-control", "set-cookie", "via", "x-served-by", "cf-ray",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def pick_headers(headers: Any) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name in INTERESTING_HEADERS:
        if name == "set-cookie":
            # 쿠키 값은 기록하지 않고 이름만 남긴다(봇 관리 솔루션 식별용).
            raw = headers.get_list("set-cookie") if hasattr(headers, "get_list") else [headers.get("set-cookie") or ""]
            names = sorted({c.split("=", 1)[0].strip() for v in raw if v for c in v.split("\n") if "=" in c})
            if names:
                result["set-cookie(names)"] = names
            continue
        value = headers.get(name)
        if value is not None:
            result[name] = value
    return result


def write_text(path: Path, text: str) -> str:
    path.write_text(text, encoding="utf-8")
    return path.name


def attempt_httpx(label: str, url: str, out_dir: Path) -> dict[str, Any]:
    record: dict[str, Any] = {"attempt": label, "tool": f"httpx {httpx.__version__} (기본 User-Agent)", "url": url, "started_at": now_iso()}
    t0 = time.perf_counter()
    try:
        with httpx.Client(follow_redirects=True, timeout=TIMEOUT_SEC) as client:
            response = client.get(url)
        record.update({
            "ok": response.status_code == 200,
            "status_code": response.status_code,
            "http_version": response.http_version,
            "final_url": str(response.url),
            "redirects": [str(r.url) for r in response.history],
            "request_user_agent": response.request.headers.get("user-agent"),
            "headers": pick_headers(response.headers),
            "body_length": len(response.content),
            "body_head": response.text[:800],
            "body_file": write_text(out_dir / f"{label}-body.txt", response.text),
        })
    except httpx.HTTPError as error:
        record.update({"ok": False, "error": f"{error.__class__.__name__}: {error}"})
    record["elapsed_sec"] = round(time.perf_counter() - t0, 3)
    return record


PAGE_PROBE_JS = """
() => {
  const q = (s) => document.querySelectorAll(s).length;
  const text = (document.body && document.body.innerText) || '';
  return {
    title: document.title,
    body_text_head: text.slice(0, 800),
    body_text_length: text.length,
    counts: {
      'ul#productList > li': q('ul#productList > li'),
      'li.search-product': q('li.search-product'),
      '[class*="ProductUnit"]': q('[class*="ProductUnit"]'),
      'a[href*="/vp/products/"]': q('a[href*="/vp/products/"]'),
      'ad-badge 계열([class*="ad-badge"])': q('[class*="ad-badge"]'),
      'iframe': q('iframe'),
      'captcha 계열(iframe[src*=captcha], [id*=captcha])': q('iframe[src*="captcha"], [id*="captcha"]'),
    },
    webdriver_flag: navigator.webdriver === true,
    user_agent: navigator.userAgent,
  };
}
"""


def attempt_playwright(label: str, url: str, out_dir: Path, *, headless: bool) -> dict[str, Any]:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    record: dict[str, Any] = {
        "attempt": label,
        "tool": f"Playwright Chromium ({'headless' if headless else 'headed(창 표시)'}), 위장 옵션 없음",
        "url": url,
        "started_at": now_iso(),
    }
    t0 = time.perf_counter()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=headless)
        try:
            context = browser.new_context(locale="ko-KR", viewport={"width": 1280, "height": 900})
            page = context.new_page()
            document_responses: list[dict[str, Any]] = []
            page.on("response", lambda r: document_responses.append({"url": r.url, "status": r.status})
                    if r.request.resource_type == "document" else None)
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=TIMEOUT_SEC * 1000)
                try:
                    page.wait_for_load_state("networkidle", timeout=8_000)
                except PlaywrightError:
                    pass
                record.update({
                    "status_code": response.status if response else None,
                    "final_url": page.url,
                    "final_host": urlparse(page.url).hostname,
                    "headers": pick_headers(response.headers) if response else None,
                    "document_responses": document_responses,
                })
                probe = page.evaluate(PAGE_PROBE_JS)
                record["page"] = probe
                record["cookie_names"] = sorted({c["name"] for c in context.cookies()})
                record["html_file"] = write_text(out_dir / f"{label}-page.html", page.content())
                shot = out_dir / f"{label}-capture.png"
                page.screenshot(path=str(shot), full_page=False)
                record["capture_file"] = shot.name
                products = max(probe["counts"]["ul#productList > li"], probe["counts"]["li.search-product"],
                               probe["counts"]['a[href*="/vp/products/"]'])
                record["product_like_elements"] = products
                record["ok"] = bool(response and response.status == 200 and products > 0)
            except PlaywrightError as error:
                record.update({"ok": False, "error": f"{error.__class__.__name__}: {str(error).splitlines()[0]}",
                               "document_responses": document_responses})
        finally:
            browser.close()
    record["elapsed_sec"] = round(time.perf_counter() - t0, 3)
    return record


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="쿠팡 접속 확인(진단용)")
    parser.add_argument("--query", default="비타민")
    parser.add_argument("--skip-headed", action="store_true", help="D(창 표시 모드) 시도를 생략")
    args = parser.parse_args()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = PROJECT_ROOT / "docs" / "coupang-probe" / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    search_url = SEARCH_URL.format(q=quote(args.query))

    plan = [
        lambda: attempt_httpx("A-robots", ROBOTS_URL, out_dir),
        lambda: attempt_httpx("B-http-get", search_url, out_dir),
        lambda: attempt_playwright("C-playwright-headless", search_url, out_dir, headless=True),
    ]
    if not args.skip_headed:
        plan.append(lambda: attempt_playwright("D-playwright-headed", search_url, out_dir, headless=False))

    results = []
    for index, run in enumerate(plan):
        if index:
            time.sleep(INTERVAL_SEC)
        record = run()
        results.append(record)
        summary = {k: record.get(k) for k in ("attempt", "ok", "status_code", "final_url", "error", "elapsed_sec")}
        print(json.dumps(summary, ensure_ascii=False), flush=True)

    report = {"query": args.query, "run_at": now_iso(), "interval_sec": INTERVAL_SEC, "results": results}
    (out_dir / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"saved: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
