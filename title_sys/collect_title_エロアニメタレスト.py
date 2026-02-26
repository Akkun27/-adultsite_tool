import csv
import random
import re
import time
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

# =========================
# 設定
# =========================
BASE_URL = "https://anime.eroterest.net/?word=&c=&page={page}"

# Edge persistent profile
PROFILE_DIR = r"C:\naishoku_edge_profile"

# このスクリプトと同じフォルダにCSVを出す
SCRIPT_DIR = Path(__file__).resolve().parent

TARGET_COUNT = 1000
PAGE_MIN = 1
PAGE_MAX = 500
MAX_TRIES = 5000

NAV_TIMEOUT_MS = 60000
WAIT_SELECTOR_MS = 25000

SLEEP_MIN = 1.0
SLEEP_MAX = 2.2

TITLE_PAGE_RE = re.compile(r"^https://anime\.eroterest\.net/page/\d+/?$")

def stamp():
    return datetime.now().strftime("%Y%m%d_%H%M%S")

def extract_items(html: str):
    soup = BeautifulSoup(html, "html.parser")
    rows = []

    for w in soup.select(".listWrapper .itemWrapper"):
        a = w.select_one(".itemTitle a[href]")
        if not a:
            continue

        href = (a.get("href") or "").strip()
        title = a.get_text(strip=True)

        # 詳細ページURLだけ採用
        if not TITLE_PAGE_RE.match(href):
            continue

        # 余計な固定文言が混ざるならここで調整
        title = title.replace("優良サイト", "").strip()
        if not title:
            continue

        rows.append((title, href))

    # ページ内重複排除（順序保持）
    seen = set()
    uniq = []
    for r in rows:
        if r in seen:
            continue
        seen.add(r)
        uniq.append(r)
    return uniq

def main():
    run_id = stamp()
    out_csv = SCRIPT_DIR / f"titles_raw_{run_id}.csv"

    collected = []
    seen = set()
    visited = set()

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=PROFILE_DIR,
            channel="msedge",
            headless=False,
            viewport={"width": 1300, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )

        page = context.new_page()
        page.set_default_navigation_timeout(NAV_TIMEOUT_MS)
        page.set_default_timeout(WAIT_SELECTOR_MS)

        for i in range(1, MAX_TRIES + 1):
            if len(collected) >= TARGET_COUNT:
                break

            # 未訪問優先でランダム
            for _ in range(80):
                pn = random.randint(PAGE_MIN, PAGE_MAX)
                if pn not in visited:
                    break
            visited.add(pn)

            url = BASE_URL.format(page=pn)
            print("\n==============================")
            print(f"[TRY] {i}/{MAX_TRIES} page={pn} collected={len(collected)}")
            print("[OPEN]", url)

            try:
                page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
            except PWTimeout:
                print("[WARN] goto timeout")
                continue

            page_title = ""
            try:
                page_title = page.title()
            except Exception:
                page_title = "(title failed)"

            print("[INFO] page.title=", page_title)

            # 403なら即停止（これ以上叩くと悪化）
            if "403" in page_title or "Forbidden" in page_title:
                print("[STOP] 403 detected. stopping to avoid worsening block.")
                break

            # 一覧が出るまで軽く待つ（出なくても解析は試す）
            try:
                page.wait_for_selector(".listWrapper .itemWrapper", timeout=8000)
            except PWTimeout:
                pass

            html = page.content()
            items = extract_items(html)
            print(f"[INFO] extracted_items = {len(items)}")

            added = 0
            for t, href in items:
                key = (t, href)
                if key in seen:
                    continue
                seen.add(key)
                collected.append((t, href, pn))
                added += 1
                if len(collected) >= TARGET_COUNT:
                    break

            print(f"[INFO] ADDED = {added}  TOTAL = {len(collected)}")

            time.sleep(random.uniform(SLEEP_MIN, SLEEP_MAX))

        # CSV保存（スクリプトと同じフォルダ）
        with open(out_csv, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["title", "detail_url", "list_page"])
            w.writerows(collected)

        try:
            context.close()
        except Exception:
            pass

    print("\nDONE:", len(collected), "->", out_csv)

if __name__ == "__main__":
    main()
