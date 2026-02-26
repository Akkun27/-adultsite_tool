import re
from datetime import datetime, timedelta
from typing import List, Optional, Tuple, Dict

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout


# =========================
# 設定
# =========================
SITE_BASE = "https://mmmeeeccc.com"
WP_ADMIN_HOME = f"{SITE_BASE}/wp-admin/index.php"

POST_TYPE = "post"
LIST_FUTURE = f"{SITE_BASE}/wp-admin/edit.php?post_status=future&post_type={POST_TYPE}&orderby=date&order=asc"

PROFILE_DIR = r"C:\naishoku_edge_profile"

HEADLESS = False
NAV_TIMEOUT_MS = 60_000
LAUNCH_TIMEOUT_MS = 120_000

MAX_LIST_PAGES = 200          # future件数に応じて
MAX_PASSES = 3                # Aモードは原則1周で決まるが安全のため
VERBOSE_PLAN = True           # 変更計画を表示

# 未来判定の安全マージン（WP保存直後に「過去扱い」になる事故回避）
FUTURE_GUARD_MINUTES = 2

# 1件あたりの保存後待機
AFTER_SAVE_WAIT_MS = 500

# 投稿を探すときの再スキャン上限（ページがズレても確実に探す）
FIND_POST_MAX_PAGES = 200


# =========================
# 入力
# =========================
def ask_site_rank_minute() -> int:
    while True:
        s = input("エロアニメタレスト ぺぺろんちの のサイトランクはいくつですか？ (1/2/3): ").strip()
        if s in {"1", "2"}:
            return 10
        if s == "3":
            return 26
        print("入力が不正です。1 / 2 / 3 を入力してください。")


# =========================
# 日付パース（一覧表示から）
# =========================
def parse_list_date_text(text: str) -> Optional[datetime]:
    t = (text or "").strip()

    # 例：2026年2月6日 5:10 AM
    m = re.search(r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日\s*(\d{1,2}):(\d{2})\s*([AP]M)", t, re.I)
    if m:
        y, mo, d, hh, mm, ap = m.groups()
        y, mo, d, hh, mm = int(y), int(mo), int(d), int(hh), int(mm)
        ap = ap.lower()
        if ap == "pm" and hh != 12:
            hh += 12
        if ap == "am" and hh == 12:
            hh = 0
        return datetime(y, mo, d, hh, mm)

    # 例：2026年2月6日 16:10
    m = re.search(r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日\s*(\d{1,2}):(\d{2})", t)
    if m:
        y, mo, d, hh, mm = map(int, m.groups())
        return datetime(y, mo, d, hh, mm)

    # 例：2026-02-06 16:10
    m = re.search(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2}).*?(\d{1,2}):(\d{2})", t)
    if m:
        y, mo, d, hh, mm = map(int, m.groups())
        return datetime(y, mo, d, hh, mm)

    return None


# =========================
# 時刻ユーティリティ
# =========================
def safe_now() -> datetime:
    return datetime.now().replace(second=0, microsecond=0)

def guard_now() -> datetime:
    return safe_now() + timedelta(minutes=FUTURE_GUARD_MINUTES)

def align_to_minute(dt: datetime, minute: int) -> datetime:
    """
    dt を minute に揃える。
    すでに minute を過ぎていたら次の時間へ繰り上げ。
    """
    dt = dt.replace(second=0, microsecond=0)
    if dt.minute > minute:
        dt = (dt + timedelta(hours=1)).replace(minute=minute)
    elif dt.minute < minute:
        dt = dt.replace(minute=minute)
    else:
        dt = dt.replace(minute=minute)
    return dt

def is_safely_future(dt: datetime) -> bool:
    return dt >= guard_now()


# =========================
# 一覧ページ操作
# =========================
def goto_page_number(page, list_url: str, page_no: int) -> None:
    if page_no <= 1:
        url = list_url
    else:
        sep = "&" if "?" in list_url else "?"
        url = f"{list_url}{sep}paged={page_no}"
    page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    page.wait_for_timeout(250)

def has_next_page(page) -> bool:
    next_btn = page.query_selector("a.next-page, a[aria-label='Next page']")
    if not next_btn:
        return False
    if next_btn.get_attribute("aria-disabled") == "true":
        return False
    cls = (next_btn.get_attribute("class") or "")
    if "disabled" in cls:
        return False
    return True


# =========================
# future一覧を全スキャン
# =========================
# items: (post_id, datetime, page_no)
def scan_future_from_list(page, list_url: str, max_pages: int) -> List[Tuple[str, datetime, int]]:
    items: List[Tuple[str, datetime, int]] = []

    goto_page_number(page, list_url, 1)

    page_no = 1
    for _ in range(max_pages):
        page.wait_for_timeout(200)

        rows = page.query_selector_all("table.wp-list-table tbody tr")
        for r in rows:
            cb = r.query_selector("th.check-column input[type='checkbox']")
            post_id = (cb.get_attribute("value") if cb else "") or ""
            post_id = post_id.strip()
            if not post_id.isdigit():
                continue

            date_td = r.query_selector("td.date")
            date_text = (date_td.inner_text() if date_td else "") or ""
            dt = parse_list_date_text(date_text)
            if not dt:
                dt = parse_list_date_text(r.inner_text() or "")
            if not dt:
                print(f"[WARN] 日付が読めません post={post_id} (page={page_no})")
                continue

            items.append((post_id, dt, page_no))

        if not has_next_page(page):
            break

        try:
            page_no += 1
            goto_page_number(page, list_url, page_no)
        except PWTimeout:
            break

    # post_idの重複排除（安全）
    seen = set()
    uniq = []
    for pid, dt, pn in items:
        if pid not in seen:
            uniq.append((pid, dt, pn))
            seen.add(pid)
    return uniq


# =========================
# JSクリック補助（viewport外対策）
# =========================
def js_click(page, el) -> None:
    page.evaluate("e => e.scrollIntoView({block:'center', inline:'center'})", el)
    page.wait_for_timeout(80)
    page.evaluate("e => e.click()", el)


# =========================
# クイック編集（JSクリック版）
# =========================
def quick_edit_set_datetime_on_current_page(page, post_id: str, when: datetime) -> None:
    row_sel = f"tr#post-{post_id}"
    row = page.query_selector(row_sel)
    if not row:
        raise RuntimeError(f"行が見つかりません: {row_sel}")

    qe = (
        row.query_selector("a.editinline")
        or row.query_selector("button.editinline")
        or row.query_selector("span.inline a.editinline")
        or row.query_selector("span.inline button.editinline")
        or row.query_selector("div.row-actions a.editinline")
        or row.query_selector("div.row-actions button.editinline")
        or row.query_selector("a[aria-label*='クイック編集']")
        or row.query_selector("button[aria-label*='クイック編集']")
        or row.query_selector("a[aria-label*='Quick']")
        or row.query_selector("button[aria-label*='Quick']")
        or row.query_selector("a:has-text('クイック編集')")
        or row.query_selector("button:has-text('クイック編集')")
        or row.query_selector("a:has-text('Quick Edit')")
        or row.query_selector("button:has-text('Quick Edit')")
    )

    if not qe:
        snippet = (row.inner_html() or "")[:900].replace("\n", " ")
        raise RuntimeError(f"クイック編集が見つかりません post={post_id} row_html_head={snippet}")

    js_click(page, qe)
    page.wait_for_timeout(250)

    inline_sel = f"tr#edit-{post_id}"
    inline = page.query_selector(inline_sel)
    if not inline:
        raise RuntimeError(f"inline editorが開けません: {inline_sel}")

    def q(sel: str):
        return inline.query_selector(sel)

    def require_one(*sels: str):
        for s in sels:
            el = q(s)
            if el:
                return el
        raise RuntimeError(f"クイック編集入力が見つかりません: {sels}")

    def set_val(el, val: str):
        tag = el.evaluate("e => e.tagName.toLowerCase()")
        if tag == "select":
            try:
                el.select_option(val)
            except Exception:
                el.select_option(str(int(val)))
        else:
            el.fill(val)

    aa = require_one("input[name='aa']", "select[name='aa']")
    mm = require_one("select[name='mm']", "input[name='mm']")
    jj = require_one("input[name='jj']", "select[name='jj']")
    hh = require_one("input[name='hh']", "select[name='hh']")
    mn = require_one("input[name='mn']", "select[name='mn']")

    set_val(aa, f"{when.year:04d}")
    set_val(mm, f"{when.month:02d}")
    set_val(jj, f"{when.day:02d}")
    set_val(hh, f"{when.hour:02d}")
    set_val(mn, f"{when.minute:02d}")

    btn = (
        inline.query_selector("button.save")
        or inline.query_selector("button:has-text('更新')")
        or inline.query_selector("button:has-text('Update')")
        or inline.query_selector("input[type='submit']")
        or inline.query_selector("input[type='submit'].save")
    )
    if not btn:
        raise RuntimeError("クイック編集の更新ボタンが見つかりません")

    js_click(page, btn)

    # インラインが閉じる/更新反映を少し待つ
    page.wait_for_timeout(AFTER_SAVE_WAIT_MS)
    try:
        page.wait_for_selector(f"tr#edit-{post_id}", state="detached", timeout=8_000)
    except Exception:
        # detachされないテーマでもOK（次の読み取りで確認）
        pass


def read_row_datetime_on_current_page(page, post_id: str) -> Optional[datetime]:
    row = page.query_selector(f"tr#post-{post_id}")
    if not row:
        return None
    date_td = row.query_selector("td.date")
    date_text = (date_td.inner_text() if date_td else "") or ""
    dt = parse_list_date_text(date_text)
    if dt:
        return dt
    return parse_list_date_text(row.inner_text() or "")


# =========================
# post_id を確実に探してページを開く
# =========================
def goto_page_that_has_post(page, list_url: str, post_id: str, hint_page: Optional[int] = None) -> Optional[int]:
    # まずヒントページ（元のpage_no）を試す
    if hint_page and hint_page >= 1:
        try:
            goto_page_number(page, list_url, hint_page)
            if page.query_selector(f"tr#post-{post_id}"):
                return hint_page
        except Exception:
            pass

    # だめなら1ページ目からスキャン
    for pn in range(1, FIND_POST_MAX_PAGES + 1):
        goto_page_number(page, list_url, pn)
        if page.query_selector(f"tr#post-{post_id}"):
            return pn
        if pn >= 2 and not has_next_page(page):
            break
    return None


# =========================
# Aモード：完全詰め計画
# =========================
# actions: (post_id, old_dt, hint_page, new_dt)
def build_compact_plan_A(items: List[Tuple[str, datetime, int]], minute: int):
    if not items:
        return []

    # 時系列で安定化（同時刻はpidで安定）
    items_sorted = sorted(items, key=lambda x: (x[1], int(x[0])))

    earliest = items_sorted[0][1].replace(second=0, microsecond=0)

    # 基準時刻：いちばん早いfuture と 現在(ガード付き) の遅い方
    base = earliest
    gnow = guard_now()
    if base < gnow:
        base = gnow

    # minuteに揃えて、必要なら次の時間へ
    base = align_to_minute(base, minute)

    # 念のため未来保証（minute調整で過去化しないよう）
    if not is_safely_future(base):
        base = align_to_minute(guard_now(), minute)

    plan = []
    for i, (pid, old_dt, pn) in enumerate(items_sorted):
        new_dt = base + timedelta(hours=i)
        new_dt = new_dt.replace(minute=minute, second=0, microsecond=0)
        if old_dt.replace(second=0, microsecond=0) != new_dt:
            plan.append((pid, old_dt, pn, new_dt))
    return plan


# =========================
# メイン
# =========================
def main():
    minute = ask_site_rank_minute()
    print(f"[INFO] 予約分（minute） = :{minute:02d}")
    print("[INFO] モードA：完全詰め（1時間に1投稿、空きなし）")

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            PROFILE_DIR,
            headless=HEADLESS,
            channel="msedge",
            timeout=LAUNCH_TIMEOUT_MS,
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = ctx.new_page()
        page.goto(WP_ADMIN_HOME, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)

        for pass_no in range(1, MAX_PASSES + 1):
            print(f"\n========== PASS {pass_no}/{MAX_PASSES} ==========")

            items = scan_future_from_list(page, LIST_FUTURE, MAX_LIST_PAGES)
            print(f"[INFO] futureスキャン件数: {len(items)}")
            if not items:
                print("[DONE] futureが0件でした")
                break

            plan = build_compact_plan_A(items, minute)

            if not plan:
                print("[DONE] すでに完全詰め配置になっています（変更なし）。")
                break

            # 計画表示
            if VERBOSE_PLAN:
                print(f"[INFO] 変更予定: {len(plan)} 件")
                for pid, old_dt, pn, new_dt in plan[:60]:
                    print(f"  [PLAN] post={pid} p{pn} {old_dt.strftime('%Y-%m-%d %H:%M')} -> {new_dt.strftime('%Y-%m-%d %H:%M')}")
                if len(plan) > 60:
                    print(f"  ... ({len(plan)-60} 件省略)")

            # 実行
            success = 0
            for pid, old_dt, hint_page, new_dt in plan:
                print(f"[MOVE] {old_dt.strftime('%Y-%m-%d %H:%M')} -> {new_dt.strftime('%Y-%m-%d %H:%M')} | post={pid}")

                try:
                    pn = goto_page_that_has_post(page, LIST_FUTURE, pid, hint_page=hint_page)
                    if not pn:
                        print(f"[WARN] post={pid} が一覧から見つかりません（次PASSで再試行）")
                        continue

                    quick_edit_set_datetime_on_current_page(page, pid, new_dt)

                    actual = read_row_datetime_on_current_page(page, pid)
                    if not actual:
                        print(f"[WARN] 反映確認できず post={pid}（次PASSで再チェック）")
                        success += 1
                        continue

                    actual = actual.replace(second=0, microsecond=0)
                    want = new_dt.replace(second=0, microsecond=0)

                    if actual != want:
                        print(f"[WARN] 保存時刻ズレ: want={want.strftime('%Y-%m-%d %H:%M')} actual={actual.strftime('%Y-%m-%d %H:%M')} post={pid}")
                        # それでも変更は入っている可能性が高いので success 扱い
                        success += 1
                    else:
                        success += 1

                except Exception as e:
                    print(f"[ERROR] 移動失敗 post={pid} reason={e}")

            print(f"[INFO] PASS {pass_no} 変更成功扱い: {success}/{len(plan)} 件")

        ctx.close()


if __name__ == "__main__":
    main()