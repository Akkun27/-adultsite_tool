# wp_schedule_fix_full.py
# 目的：
# - 下書きを「1時間1本」で優先時間帯(21→)に予約投入
# - future の重複(同じ YYYY-mm-dd HH)を検出して自動修正
# - 失敗ログ（Execution context destroyed / fill timeout）を極力出さない
#
# 重要な改善点：
# - timestamp入力は locator.fill() をやめて「JSで value を直書き＋イベント発火」
#   → 要素が visible じゃない瞬間でも通るので Timeout が激減
# - timestampdiv は「クリック＋JS強制display」で必ず開く
# - publish は expect_navigation を使い、遷移有無どちらでも落ちにくくする
# - 成功判定で body 全文 inner_text を読まない（重くて固まりやすい）

import re
from datetime import datetime, timedelta
from typing import List, Optional, Tuple, Dict, Set
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout


# =========================
# 設定
# =========================
SITE_BASE = "https://mmmeeeccc.com"
WP_ADMIN_HOME = f"{SITE_BASE}/wp-admin/index.php"

POST_TYPE = "post"
LIST_DRAFT  = f"{SITE_BASE}/wp-admin/edit.php?post_status=draft&post_type={POST_TYPE}"
LIST_FUTURE = f"{SITE_BASE}/wp-admin/edit.php?post_status=future&post_type={POST_TYPE}&orderby=date&order=asc"

PROFILE_DIR = r"C:\naishoku_edge_profile"

HEADLESS = False
NAV_TIMEOUT_MS = 60_000
LAUNCH_TIMEOUT_MS = 120_000

MAX_LIST_PAGES = 200
MAX_SCHEDULE_DAYS = 30
MAX_POSTS_TO_SCHEDULE = 10_000

# 重複自動修正
FIX_DUP_PASSES = 6
FIX_DUP_SEARCH_DAYS = 120

# 時間枠優先（あなた指定）
PREF_HOURS_ORDER = [
    21, 22, 23, 0, 1, 2, 3, 4, 5,
    15, 16, 17, 18, 19, 20,
    6, 7, 8, 9, 10, 11, 12, 13, 14
]
PREF_POS = {h: i for i, h in enumerate(PREF_HOURS_ORDER)}

# 予約処理の堅牢化
PUBLISH_RETRY = 2
POST_SAVE_VERIFY_TIMEOUT_MS = 12_000


def ask_site_rank_minute() -> int:
    while True:
        s = input("エロアニメタレスト ぺぺろんちの のサイトランクはいくつですか？ (1/2/3): ").strip()
        if s in {"1", "2"}:
            return 10
        if s == "3":
            return 26
        print("入力が不正です。1 / 2 / 3 を入力してください。")


# =========================
# 日付パース
# =========================
def parse_wp_date_text(text: str) -> Optional[datetime]:
    t = (text or "").strip()

    m = re.search(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2}).*?(\d{1,2}):(\d{2})", t)
    if m:
        y, mo, d, hh, mm = map(int, m.groups())
        return datetime(y, mo, d, hh, mm)

    m = re.search(r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日.*?(\d{1,2}):(\d{2})", t)
    if m:
        y, mo, d, hh, mm = map(int, m.groups())
        return datetime(y, mo, d, hh, mm)

    m = re.search(
        r"([A-Za-z]{3,9})\s+(\d{1,2}),\s*(\d{4}).*?(\d{1,2}):(\d{2})\s*([ap]m)",
        t,
        re.I
    )
    if m:
        mon_s, day, year, hh, mm, ap = m.groups()
        month_map = {
            "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
            "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
            "aug": 8, "august": 8, "sep": 9, "september": 9, "oct": 10, "october": 10,
            "nov": 11, "november": 11, "dec": 12, "december": 12
        }
        mo = month_map.get(mon_s.lower())
        if mo:
            year = int(year)
            day = int(day)
            hh = int(hh)
            mm = int(mm)
            if ap.lower() == "pm" and hh != 12:
                hh += 12
            if ap.lower() == "am" and hh == 12:
                hh = 0
            return datetime(year, mo, day, hh, mm)

    return None


def parse_list_date_text(text: str) -> Optional[datetime]:
    t = (text or "").strip()

    # 例：2026年2月8日 4:18 AM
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

    # 例：2026年2月8日 16:10
    m = re.search(r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日\s*(\d{1,2}):(\d{2})", t)
    if m:
        y, mo, d, hh, mm = map(int, m.groups())
        return datetime(y, mo, d, hh, mm)

    # 例：2026-02-08 16:10
    m = re.search(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2}).*?(\d{1,2}):(\d{2})", t)
    if m:
        y, mo, d, hh, mm = map(int, m.groups())
        return datetime(y, mo, d, hh, mm)

    return None


# =========================
# 時間枠
# =========================
def cycle_start_21(dt: datetime) -> datetime:
    if dt.hour >= 21:
        return dt.replace(hour=21, minute=0, second=0, microsecond=0)
    prev = dt - timedelta(days=1)
    return prev.replace(hour=21, minute=0, second=0, microsecond=0)


def candidate_sort_key(dt: datetime):
    cs = cycle_start_21(dt)
    pos = PREF_POS.get(dt.hour, 10_000)
    return (cs, pos, dt)


def hour_key(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H")


def build_candidate_slots(base: datetime, minute: int, occupied_hours: Set[str], days: int) -> List[datetime]:
    start = base.replace(second=0, microsecond=0)
    if start.minute >= minute:
        start = (start + timedelta(hours=1)).replace(minute=minute)
    else:
        start = start.replace(minute=minute)

    end = start + timedelta(days=days)

    candidates: List[datetime] = []
    cur = start
    while cur < end:
        if hour_key(cur) not in occupied_hours:
            candidates.append(cur)
        cur += timedelta(hours=1)

    candidates.sort(key=candidate_sort_key)
    return candidates


# =========================
# Playwright補助
# =========================
def safe_wait_dom(page) -> None:
    try:
        page.wait_for_load_state("domcontentloaded", timeout=NAV_TIMEOUT_MS)
    except Exception:
        pass


def safe_goto(page, url: str, tries: int = 2) -> None:
    last = None
    for _ in range(tries + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
            return
        except Exception as e:
            last = e
            try:
                page.wait_for_timeout(200)
            except Exception:
                pass
    raise RuntimeError(f"goto failed: {url} reason={last}")


# =========================
# 一覧から edit_url 収集（draft/future用）
# =========================
def collect_edit_urls_from_list(page, list_url: str, max_pages: int) -> List[str]:
    urls: List[str] = []
    safe_goto(page, list_url)

    for _ in range(max_pages):
        page.wait_for_timeout(150)

        rows = page.query_selector_all("table.wp-list-table tbody tr")
        for r in rows:
            a = r.query_selector("a.row-title")
            if a:
                href = a.get_attribute("href")
                if href:
                    urls.append(urljoin(SITE_BASE, href))

        # 次ページ
        next_sel = "a.next-page, a[aria-label='Next page']"
        next_loc = page.locator(next_sel).first
        try:
            if next_loc.count() == 0:
                break
            aria_disabled = next_loc.get_attribute("aria-disabled") or ""
            cls = next_loc.get_attribute("class") or ""
            if aria_disabled == "true" or "disabled" in cls:
                break

            # 遷移するので expect_navigation で吸収
            try:
                with page.expect_navigation(wait_until="domcontentloaded", timeout=POST_SAVE_VERIFY_TIMEOUT_MS):
                    next_loc.click(timeout=8000, force=True)
            except Exception:
                # paged のURL構造が違うケースでも落ちないように
                next_loc.click(timeout=8000, force=True)
                safe_wait_dom(page)

        except Exception:
            break

    # uniq
    seen = set()
    uniq = []
    for u in urls:
        if u not in seen:
            uniq.append(u)
            seen.add(u)
    return uniq


# =========================
# 編集画面：日時UI
# =========================
def open_timestamp_editor(page) -> None:
    """
    timestampdiv を「確実に開いた状態」にする。
    - クリックが効かない/反映が遅い時は JS で強制表示も使う
    """
    if page.locator("#timestampdiv").count() == 0:
        return

    for _ in range(6):
        try:
            if page.locator("#timestampdiv").first.is_visible(timeout=800):
                return
        except Exception:
            pass

        try:
            if page.locator("#misc-publishing-actions a.edit-timestamp").count() > 0:
                page.locator("#misc-publishing-actions a.edit-timestamp").first.click(timeout=4000, force=True)
            elif page.locator("a.edit-timestamp").count() > 0:
                page.locator("a.edit-timestamp").first.click(timeout=4000, force=True)
        except Exception:
            pass

        try:
            page.locator("#timestampdiv").first.wait_for(state="visible", timeout=1800)
            return
        except Exception:
            pass

        # クリックが効かない時の保険：JSで display:block に寄せる
        try:
            page.evaluate(
                """() => {
                    const d = document.querySelector('#timestampdiv');
                    if (d) d.style.display = 'block';
                }"""
            )
        except Exception:
            pass

        page.wait_for_timeout(120)


def set_datetime_fields(page, when: datetime) -> None:
    open_timestamp_editor(page)

    def set_field_js(sel: str, value: str) -> None:
        loc = page.locator(sel).first
        loc.wait_for(state="attached", timeout=8000)

        # visible/editable待ちをしない（ここが最大の改善点）
        page.evaluate(
            """([selector, val]) => {
                const el = document.querySelector(selector);
                if (!el) throw new Error("not found: " + selector);
                el.value = val;
                el.dispatchEvent(new Event("input",  { bubbles: true }));
                el.dispatchEvent(new Event("change", { bubbles: true }));
                el.dispatchEvent(new Event("blur",   { bubbles: true }));
            }""",
            [sel, value]
        )

    set_field_js("#aa", f"{when.year:04d}")
    set_field_js("#mm", f"{when.month:02d}")
    set_field_js("#jj", f"{when.day:02d}")
    set_field_js("#hh", f"{when.hour:02d}")
    set_field_js("#mn", f"{when.minute:02d}")

    # OKボタン（forceで安定）
    ok_sel = "#timestampdiv .save-timestamp, #timestampdiv button.save-timestamp"
    if page.locator(ok_sel).count() > 0:
        page.locator(ok_sel).first.click(timeout=8000, force=True)
        page.wait_for_timeout(120)


def read_publish_datetime_from_edit(page) -> Optional[datetime]:
    def get_val(sel: str) -> Optional[str]:
        loc = page.locator(sel).first
        if loc.count() == 0:
            return None
        try:
            v = loc.get_attribute("value")
            if v is not None:
                return v.strip()
        except Exception:
            pass
        try:
            return (loc.evaluate("e => e.value") or "").strip()
        except Exception:
            return None

    open_timestamp_editor(page)

    y = get_val("#aa")
    mo = get_val("#mm")
    d = get_val("#jj")
    hh = get_val("#hh")
    mn = get_val("#mn")
    if not all([y, mo, d, hh, mn]):
        return None
    try:
        return datetime(int(y), int(mo), int(d), int(hh), int(mn))
    except Exception:
        return None


def ensure_visibility_public(page) -> None:
    # 既に public なら何もしない
    try:
        misc = page.locator("#misc-publishing-actions").first
        if misc.count() > 0:
            txt = misc.inner_text() or ""
            if ("公開" in txt and "非公開" not in txt) or ("Public" in txt and "Private" not in txt):
                return
    except Exception:
        pass

    try:
        if page.locator("#visibility a.edit-visibility").count() > 0:
            page.locator("#visibility a.edit-visibility").first.click(timeout=8000, force=True)
        elif page.locator("a.edit-visibility").count() > 0:
            page.locator("a.edit-visibility").first.click(timeout=8000, force=True)
        page.wait_for_timeout(120)
    except Exception:
        pass

    try:
        if page.locator("input[name='visibility'][value='public']").count() > 0:
            page.locator("input[name='visibility'][value='public']").first.check()
        else:
            if page.locator("label:has-text('公開')").count() > 0:
                page.locator("label:has-text('公開')").first.click(timeout=6000, force=True)
            elif page.locator("label:has-text('Public')").count() > 0:
                page.locator("label:has-text('Public')").first.click(timeout=6000, force=True)
    except Exception:
        pass

    try:
        ok_sel = "#visibility .save-post-visibility, #visibility button.save-post-visibility"
        if page.locator(ok_sel).count() > 0:
            page.locator(ok_sel).first.click(timeout=8000, force=True)
            page.wait_for_timeout(120)
    except Exception:
        pass

    page.wait_for_timeout(80)


def read_modified_from_edit(page) -> Optional[datetime]:
    for sel in ["input#post_modified", "input[name='post_modified']"]:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0:
                val = (loc.get_attribute("value") or "").strip()
                dt = parse_wp_date_text(val)
                if dt:
                    return dt
        except Exception:
            pass

    try:
        info = page.locator("#post-status-info").first
        if info.count() > 0:
            dt = parse_wp_date_text(info.inner_text() or "")
            if dt:
                return dt
    except Exception:
        pass
    return None


def is_scheduled_or_future_like(page) -> bool:
    """
    “軽くて強い”成功判定（固まらないように body全文は読まない）
    """
    needles = ["予約済み", "予約", "Scheduled", "Publish on", "公開予定", "Future"]
    try:
        s = ""
        if page.locator("#misc-publishing-actions").count() > 0:
            s += page.locator("#misc-publishing-actions").first.inner_text() or ""
        if page.locator("#message").count() > 0:
            s += " " + (page.locator("#message").first.inner_text() or "")
        if page.locator("#post-status-display").count() > 0:
            s += " " + (page.locator("#post-status-display").first.inner_text() or "")
        return any(n in s for n in needles)
    except Exception:
        return False


def click_publish_and_wait(page) -> None:
    pub = page.locator("#publish").first
    pub.wait_for(state="attached", timeout=8000)
    try:
        pub.scroll_into_view_if_needed(timeout=8000)
    except Exception:
        pass

    # 遷移がある場合/ない場合両対応
    try:
        with page.expect_navigation(wait_until="domcontentloaded", timeout=POST_SAVE_VERIFY_TIMEOUT_MS):
            pub.click(timeout=8000, force=True)
    except Exception:
        try:
            pub.click(timeout=8000, force=True)
        except Exception:
            pass
        safe_wait_dom(page)

    page.wait_for_timeout(200)


def schedule_post(page, edit_url: str, when: datetime) -> datetime:
    """
    方針：
    - 例外が出ても「予約できたか確認」して、できてたら成功扱いで返す
    - timestamp入力は JS直書きで fill timeout を根絶
    """
    safe_goto(page, edit_url)

    ensure_visibility_public(page)

    # --- 日時セット（検証つき）---
    set_datetime_fields(page, when)

    check = read_publish_datetime_from_edit(page)
    if (not check) or (check.year, check.month, check.day, check.hour, check.minute) != (when.year, when.month, when.day, when.hour, when.minute):
        # 2回目の保険
        set_datetime_fields(page, when)
        check2 = read_publish_datetime_from_edit(page)
        if check2 and (check2.year, check2.month, check2.day, check2.hour, check2.minute) != (when.year, when.month, when.day, when.hour, when.minute):
            print(f"[WARN] timestamp反映が不安定: want={when.strftime('%Y-%m-%d %H:%M')} read={check2.strftime('%Y-%m-%d %H:%M')}")

    last_err = None

    for _ in range(PUBLISH_RETRY + 1):
        try:
            click_publish_and_wait(page)

            # 保存後の落ち着き待ち（詰まっても抜ける）
            try:
                page.wait_for_load_state("networkidle", timeout=POST_SAVE_VERIFY_TIMEOUT_MS)
            except Exception:
                pass

            # 成功判定
            if is_scheduled_or_future_like(page):
                actual = read_publish_datetime_from_edit(page)
                return actual or when

            # 念のためリロードして再判定
            try:
                page.reload(wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
            except Exception:
                safe_wait_dom(page)

            if is_scheduled_or_future_like(page):
                actual = read_publish_datetime_from_edit(page)
                return actual or when

        except Exception as e:
            last_err = e

            # Execution context destroyed などを吸収しつつ、成功してたら成功扱いにする
            try:
                page.wait_for_timeout(300)
                safe_wait_dom(page)
            except Exception:
                pass

            try:
                if is_scheduled_or_future_like(page):
                    actual = read_publish_datetime_from_edit(page)
                    return actual or when
            except Exception:
                pass

            # 次のリトライのために編集URLへ戻す
            try:
                safe_goto(page, edit_url, tries=1)
            except Exception:
                pass

    raise RuntimeError(f"publish failed: {last_err}")


# =========================
# future一覧：全スキャン（日時は一覧から取る）
# =========================
def goto_page_number(page, list_url: str, page_no: int) -> None:
    if page_no <= 1:
        url = list_url
    else:
        sep = "&" if "?" in list_url else "?"
        url = f"{list_url}{sep}paged={page_no}"
    safe_goto(page, url)
    page.wait_for_timeout(180)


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


def scan_future_from_list(page, list_url: str, max_pages: int) -> List[Tuple[str, datetime, int]]:
    items: List[Tuple[str, datetime, int]] = []
    goto_page_number(page, list_url, 1)

    page_no = 1
    for _ in range(max_pages):
        page.wait_for_timeout(120)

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
        except Exception:
            break

    seen = set()
    uniq = []
    for pid, dt, pn in items:
        if pid not in seen:
            uniq.append((pid, dt, pn))
            seen.add(pid)
    return uniq


# =========================
# future重複修正（編集画面方式）
# =========================
def edit_url_from_post_id(post_id: str) -> str:
    return f"{SITE_BASE}/wp-admin/post.php?post={post_id}&action=edit"


def move_future_post_via_edit(page, post_id: str, when: datetime) -> datetime:
    url = edit_url_from_post_id(post_id)
    actual = schedule_post(page, url, when)
    return actual


def build_move_plan(items: List[Tuple[str, datetime, int]]) -> Tuple[Dict[str, List[Tuple[str, datetime, int]]], List[Tuple[str, datetime, int]]]:
    by_hour: Dict[str, List[Tuple[str, datetime, int]]] = {}
    for pid, dt, pn in items:
        by_hour.setdefault(hour_key(dt), []).append((pid, dt, pn))

    dup_map = {hk: v for hk, v in by_hour.items() if len(v) >= 2}

    to_move: List[Tuple[str, datetime, int]] = []
    for hk, lst in dup_map.items():
        lst_sorted = sorted(lst, key=lambda x: (x[1], int(x[0])))
        for x in lst_sorted[1:]:
            to_move.append(x)

    to_move.sort(key=lambda x: x[1])
    return dup_map, to_move


def fix_future_duplicates_via_edit(page, minute: int) -> int:
    total_moved = 0

    for pass_no in range(1, FIX_DUP_PASSES + 1):
        print(f"\n========== FIX PASS {pass_no}/{FIX_DUP_PASSES} ==========")

        items = scan_future_from_list(page, LIST_FUTURE, MAX_LIST_PAGES)
        print(f"[INFO] futureスキャン件数: {len(items)}")
        if not items:
            print("[DONE] futureが0件")
            break

        dup_map, to_move = build_move_plan(items)
        print(f"[INFO] 重複時間帯数: {len(dup_map)} / 移動対象件数: {len(to_move)}")

        if dup_map:
            for hk in sorted(dup_map.keys()):
                lst = sorted(dup_map[hk], key=lambda x: (x[1], int(x[0])))
                pids = [x[0] for x in lst]
                print(f"  [DUP] {hk}: post_ids={pids}")

        if not dup_map:
            print("[DONE] 重複はゼロになりました。")
            break

        occupied_hours: Set[str] = set(hour_key(dt) for _, dt, _ in items)
        earliest = min(dt for _, dt, _ in items)
        base = datetime.now()
        if base < earliest:
            base = earliest

        candidates = build_candidate_slots(base, minute, occupied_hours, days=FIX_DUP_SEARCH_DAYS)
        cand_idx = 0
        print(f"[INFO] 候補スロット: {len(candidates)} (base={base.strftime('%Y-%m-%d %H:%M')})")

        moved_this_pass = 0

        for pid, old_dt, _old_page in to_move:
            while cand_idx >= len(candidates):
                base2 = candidates[-1] if candidates else (base + timedelta(hours=1))
                more = build_candidate_slots(base2, minute, occupied_hours, days=FIX_DUP_SEARCH_DAYS)
                existing_hours = {hour_key(x) for x in candidates}
                for d in more:
                    if hour_key(d) not in existing_hours:
                        candidates.append(d)
                candidates.sort(key=candidate_sort_key)

            new_dt = candidates[cand_idx]
            cand_idx += 1
            if hour_key(new_dt) in occupied_hours:
                continue

            print(f"[MOVE] {old_dt.strftime('%Y-%m-%d %H:%M')} -> {new_dt.strftime('%Y-%m-%d %H:%M')} | post={pid} (edit)")

            try:
                actual = move_future_post_via_edit(page, pid, new_dt)

                occupied_hours.add(hour_key(new_dt))
                occupied_hours.add(hour_key(actual))

                if hour_key(actual) != hour_key(new_dt) or actual.minute != new_dt.minute:
                    print(f"[WARN] 保存時刻ズレ: want={new_dt.strftime('%Y-%m-%d %H:%M')} actual={actual.strftime('%Y-%m-%d %H:%M')} post={pid}")

                moved_this_pass += 1
                total_moved += 1

            except Exception as e:
                print(f"[ERROR] 移動失敗 post={pid} reason={e}")

        print(f"[INFO] FIX PASS {pass_no} 移動成功扱い: {moved_this_pass} 件")

    return total_moved


# =========================
# メイン：予約投入 → 重複修正
# =========================
def main():
    minute = ask_site_rank_minute()

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            PROFILE_DIR,
            headless=HEADLESS,
            channel="msedge",
            timeout=LAUNCH_TIMEOUT_MS,
            args=["--disable-blink-features=AutomationControlled"],
        )
        page = ctx.new_page()
        safe_goto(page, WP_ADMIN_HOME)

        # -------------------------
        # 既存予約の占有枠
        # -------------------------
        future_edit_urls = collect_edit_urls_from_list(page, LIST_FUTURE, MAX_LIST_PAGES)

        occupied_hours: Set[str] = set()
        latest_future: Optional[datetime] = None
        missing_dt = 0

        for u in future_edit_urls:
            safe_goto(page, u)
            dt = read_publish_datetime_from_edit(page)
            if dt:
                occupied_hours.add(hour_key(dt))
                if latest_future is None or dt > latest_future:
                    latest_future = dt
            else:
                missing_dt += 1

        base = latest_future if latest_future else datetime.now()

        print(f"[INFO] 既存予約数: {len(future_edit_urls)} / 占有時間数(1時間1本): {len(occupied_hours)}")
        if missing_dt:
            print(f"[WARN] 予約日時が読めない投稿が {missing_dt} 件ありました（UI差分の可能性）")
        print(f"[INFO] 基準時刻: {base.strftime('%Y-%m-%d %H:%M')} 予約分=:{minute:02d}")

        # -------------------------
        # 下書き取得
        # -------------------------
        draft_edit_urls = collect_edit_urls_from_list(page, LIST_DRAFT, MAX_LIST_PAGES)

        enriched: List[Tuple[str, datetime]] = []
        for i, u in enumerate(draft_edit_urls):
            if i >= MAX_POSTS_TO_SCHEDULE:
                break
            safe_goto(page, u)
            mod = read_modified_from_edit(page)
            if not mod:
                dt_pub = read_publish_datetime_from_edit(page)
                mod = dt_pub if dt_pub else datetime(1970, 1, 1)
            enriched.append((u, mod))

        enriched.sort(key=lambda x: x[1])
        print(f"[INFO] 下書き投稿取得: {len(enriched)} 件（古い順に予約します）")

        # -------------------------
        # 予約投入
        # -------------------------
        candidates = build_candidate_slots(base, minute, occupied_hours, days=MAX_SCHEDULE_DAYS)
        cand_idx = 0
        scheduled_count = 0

        for edit_url, mod in enriched:
            while cand_idx >= len(candidates):
                base2 = candidates[-1] if candidates else (base + timedelta(hours=1))
                more = build_candidate_slots(base2, minute, occupied_hours, days=MAX_SCHEDULE_DAYS)
                existing_hours = {hour_key(x) for x in candidates}
                for d in more:
                    if hour_key(d) not in existing_hours:
                        candidates.append(d)
                candidates.sort(key=candidate_sort_key)

            when = candidates[cand_idx]
            cand_idx += 1

            hk = hour_key(when)
            if hk in occupied_hours:
                continue

            print(f"[SCHEDULE] {when.strftime('%Y-%m-%d %H:%M')} <- {edit_url} (modified={mod})")
            try:
                actual = schedule_post(page, edit_url, when)

                # 期待枠は必ず塞ぐ（ズレても衝突防止）
                occupied_hours.add(hk)
                occupied_hours.add(hour_key(actual))

                scheduled_count += 1
                if hour_key(actual) != hk or actual.minute != when.minute:
                    print(f"[WARN] 保存された予約時刻が想定とズレました: expected={when.strftime('%Y-%m-%d %H:%M')} actual={actual.strftime('%Y-%m-%d %H:%M')}")

            except Exception as e:
                print(f"[ERROR] 予約失敗: {edit_url} reason={e}")

        print(f"[DONE] 予約設定完了: {scheduled_count} 件")

        # -------------------------
        # 最後に future 全件スキャン → 重複があれば即自動修正
        # -------------------------
        print("\n=========================")
        print("[START] future重複チェック＆自動修正（編集画面方式）")
        moved = fix_future_duplicates_via_edit(page, minute)
        print(f"[DONE] future重複修正 合計移動件数: {moved} 件")
        print("=========================\n")

        ctx.close()


if __name__ == "__main__":
    main()



