import os
import re
import time
import random
import csv
import argparse
import subprocess
from datetime import datetime
from urllib.parse import urlparse, urlunparse

import pandas as pd
from playwright.sync_api import sync_playwright

# =========================
# デフォルト設定
# =========================
DEFAULT_OUTDIR = r"C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\➀collect_movieURL"
DEFAULT_PROFILE_BASE = r"C:\naishoku_edge_profile"

LIST_BASE = "https://anime.eroterest.net/?word=&c=&page="

RANDOM_START_MIN = 150
RANDOM_START_MAX = 2000
MAX_PAGES_TO_SCAN = 120
PER_LIST_PAGE_LIMIT = 220

MIN_DAYS = 7
TARGET_OK_DEFAULT = 50

FINAL_DOMAINS = ["spankbang.com", "youjizz.com", "aniporn"]
HUB_DOMAINS = ["orangeroani.com"]
EXTERNAL_ALLOW = HUB_DOMAINS + FINAL_DOMAINS + ["triple-hhh.tokyo"]

SLEEP_LIST = 0.6
SLEEP_DETAIL = 0.6
SLEEP_HUB = 0.8

POPUP_TIMEOUT_MS = 6000
ITEMTIME_TIMEOUT_MS = 8000

SAVE_EVERY = 10               # workerがCSV flushする間隔
POLL_INTERVAL_SEC = 2.0       # master監視間隔
WORKER_START_STAGGER_SEC = 1.0  # worker起動のずらし


# =========================
# Excel保存
# =========================
def save_excel_two_sheets(path: str, ok_rows: list, fail_rows: list):
    df_ok = pd.DataFrame(ok_rows)
    df_fail = pd.DataFrame(fail_rows)
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        df_ok.to_excel(writer, sheet_name="Sheet1", index=False)
        df_fail.to_excel(writer, sheet_name="Sheet2", index=False)


# =========================
# URL正規化（あなたのルール）
# =========================
def normalize_final_url(url: str) -> str:
    if not url:
        return url

    if "youjizz.com" in url:
        return url

    if "aniporn.com" in url:
        parsed = urlparse(url)
        clean = parsed._replace(query="")
        return urlunparse(clean)

    if "spankbang.com" in url:
        m = re.match(r"(https?://[^/]+/[^/]+/video/)", url)
        if m:
            return m.group(1)
        return url

    return url


# =========================
# itemTime 解析（最大日数）
# =========================
def parse_single_age_to_days(text: str):
    if not text:
        return None
    t = text.strip().replace(" ", "")

    if re.fullmatch(r"\d+分前", t) or re.fullmatch(r"\d+時間前", t):
        return 0

    m = re.fullmatch(r"(\d+)日前", t)
    if m:
        return int(m.group(1))

    m = re.fullmatch(r"(\d+)(週前|週間前)", t)
    if m:
        return int(m.group(1)) * 7

    m = re.fullmatch(r"(\d+)(ヶ月前|か月前|ヵ月前|ケ月前)", t)
    if m:
        return int(m.group(1)) * 30

    return None


def get_detail_age_best(page):
    try:
        page.wait_for_selector("div.itemTime", timeout=ITEMTIME_TIMEOUT_MS)
    except Exception:
        pass

    texts = []
    try:
        texts = [t.strip() for t in page.locator("div.itemTime").all_inner_texts() if t.strip()]
    except Exception:
        texts = []

    if not texts:
        try:
            texts = [t.strip() for t in page.locator(".itemTime").all_inner_texts() if t.strip()]
        except Exception:
            texts = []

    pieces = []
    for t in texts:
        for p in re.split(r"[\/｜|・\s]+", t):
            p = p.strip()
            if p:
                pieces.append(p)

    best_text = ""
    best_days = None
    for p in pieces:
        d = parse_single_age_to_days(p)
        if d is None:
            continue
        if best_days is None or d > best_days:
            best_days = d
            best_text = p

    return best_text, best_days


# =========================
# 一覧→詳細URL抽出
# =========================
def extract_detail_hrefs_from_list(list_page):
    hrefs = list_page.eval_on_selector_all(
        "a[href*='/page/']",
        "els => els.map(e => e.href)"
    )
    uniq, seen = [], set()
    for h in hrefs:
        if not h:
            continue
        if re.search(r"/page/\d+/?$", h) is None:
            continue
        if h in seen:
            continue
        seen.add(h)
        uniq.append(h)
        if len(uniq) >= PER_LIST_PAGE_LIMIT:
            break
    return uniq


def first_href_contains(page, domains):
    for d in domains:
        loc = page.locator(f"a[href*='{d}']").first
        if loc.count() > 0:
            href = loc.get_attribute("href")
            if href:
                return href
    return None


# =========================
# 外部URL取得（href優先→無ければクリック）
# =========================
def get_external_url_from_detail(work_page):
    hub = first_href_contains(work_page, HUB_DOMAINS)
    if hub:
        return hub, "href"

    final = first_href_contains(work_page, FINAL_DOMAINS)
    if final:
        return final, "href"

    for d in EXTERNAL_ALLOW:
        loc = work_page.locator(f"a[href*='{d}']").first
        if loc.count() > 0:
            href = loc.get_attribute("href")
            if href:
                return href, "href"

    click_selectors = [
        "a[onclick*='cntup('][target='_blank']",
        "a[onclick*='cntup(']",
        "a[target='_blank'][onclick]",
    ]

    for sel in click_selectors:
        loc = work_page.locator(sel).first
        if loc.count() == 0:
            continue

        try:
            loc.scroll_into_view_if_needed(timeout=1500)
        except Exception:
            pass

        try:
            with work_page.expect_popup(timeout=POPUP_TIMEOUT_MS) as pop:
                loc.click(timeout=POPUP_TIMEOUT_MS, force=True)
            p = pop.value
            p.wait_for_load_state("domcontentloaded")
            url = p.url
            try:
                p.close()
            except Exception:
                pass
            if url:
                return url, "click"
        except Exception:
            try:
                before = work_page.url
                loc.click(timeout=POPUP_TIMEOUT_MS, force=True)
                work_page.wait_for_load_state("domcontentloaded", timeout=POPUP_TIMEOUT_MS)
                after = work_page.url
                if after and after != before:
                    return after, "click"
            except Exception:
                continue

    return "", ""


def resolve_final_url(work_page, detail_url: str):
    """
    外部URL/中継URLは同一扱い → 「中継URL」として返す
    戻り値: (relay_url, final_url, method)
    """
    work_page.goto(detail_url, wait_until="domcontentloaded")
    time.sleep(SLEEP_DETAIL)

    relay_url, method = get_external_url_from_detail(work_page)
    if not relay_url:
        return "", "", ""

    # すでに最終ドメインなら、そのまま最終URL扱い
    if any(d in relay_url for d in FINAL_DOMAINS):
        final = normalize_final_url(relay_url)
        return relay_url, final, method

    # ハブ（中継）へ移動して最終を抜く
    try:
        work_page.goto(relay_url, wait_until="domcontentloaded")
        time.sleep(SLEEP_HUB)
    except Exception:
        return relay_url, "", method

    final_url = first_href_contains(work_page, FINAL_DOMAINS)
    final_url = normalize_final_url(final_url or "")
    return relay_url, final_url, method


# =========================
# CSV（worker→master）
# =========================
# ★ 外部URL を廃止し、中継URLに統一
BASE_HEADER = [
    "取得日", "開始ページ", "一覧ページ", "エロタレスト詳細",
    "判定用itemTime（最大）", "日数換算", "itemTime判定",
    "中継URL", "最終動画URL", "外部取得方式",
    "worker", "pid", "profile",
    "判定"
]

OK_HEADER = BASE_HEADER
FAIL_HEADER = BASE_HEADER


def ensure_dir(p: str):
    os.makedirs(p, exist_ok=True)


def csv_write_header_if_needed(path: str, header: list[str]):
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return
    ensure_dir(os.path.dirname(path))
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)


def csv_append_rows(path: str, header: list[str], rows: list[dict]):
    if not rows:
        return
    csv_write_header_if_needed(path, header)
    with open(path, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        for r in rows:
            w.writerow([r.get(k, "") for k in header])


def stop_requested(stop_flag_path: str) -> bool:
    return os.path.exists(stop_flag_path)


# =========================
# worker本体：CSVに吐くだけ
# =========================
def run_worker(worker_tag: str, profile_dir: str, start_page: int, run_root: str, stop_flag_path: str, target_ok: int):
    pid = os.getpid()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    ok_csv = os.path.join(run_root, f"ok_{worker_tag}.csv")
    fail_csv = os.path.join(run_root, f"fail_{worker_tag}.csv")

    print(f"[{worker_tag}] profile={profile_dir}")
    print(f"[{worker_tag}] start_page={start_page}")
    print(f"[{worker_tag}] run_root={run_root}")
    print(f"[{worker_tag}] stop_flag={stop_flag_path}")

    ok_buf = []
    fail_buf = []
    processed_since_save = 0

    scanned = 0
    ok_count_local = 0
    external_fail = 0
    final_fail = 0
    age_pass = 0

    seen_detail = set()
    seen_final_local = set()

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=profile_dir,
            channel="msedge",
            headless=False,
        )

        try:
            list_page = ctx.new_page()
            work_page = ctx.new_page()

            for pno in range(start_page, start_page + MAX_PAGES_TO_SCAN):
                if stop_requested(stop_flag_path):
                    break

                list_url = LIST_BASE + str(pno)
                print(f"[{worker_tag}] OPEN LIST: {list_url}")

                try:
                    list_page.goto(list_url, wait_until="domcontentloaded")
                except Exception:
                    continue
                time.sleep(SLEEP_LIST)

                detail_urls = extract_detail_hrefs_from_list(list_page)

                for detail_url in detail_urls:
                    if stop_requested(stop_flag_path):
                        break

                    if detail_url in seen_detail:
                        continue
                    seen_detail.add(detail_url)

                    scanned += 1

                    try:
                        work_page.goto(detail_url, wait_until="domcontentloaded")
                        time.sleep(SLEEP_DETAIL)
                    except Exception:
                        continue

                    best_text, best_days = get_detail_age_best(work_page)

                    # ★ itemTime 判定（NGも Sheet2 へ残す）
                    if best_days is None:
                        item_judge = "NG"
                    else:
                        item_judge = "OK" if best_days >= MIN_DAYS else "NG"

                    # base_row（共通）
                    base_row = {
                        "取得日": now_str,
                        "開始ページ": start_page,
                        "一覧ページ": list_url,
                        "エロタレスト詳細": detail_url,
                        "判定用itemTime（最大）": best_text,
                        "日数換算": best_days if best_days is not None else "",
                        "itemTime判定": item_judge,
                        "中継URL": "",
                        "最終動画URL": "",
                        "外部取得方式": "",
                        "worker": worker_tag,
                        "pid": pid,
                        "profile": profile_dir,
                        "判定": "",
                    }

                    # itemTime NG はここでFAILへ
                    if item_judge == "NG":
                        r = dict(base_row)
                        r["判定"] = "itemTime条件NG"
                        fail_buf.append(r)
                        processed_since_save += 1
                        if processed_since_save >= SAVE_EVERY:
                            csv_append_rows(ok_csv, OK_HEADER, ok_buf)
                            csv_append_rows(fail_csv, FAIL_HEADER, fail_buf)
                            ok_buf.clear()
                            fail_buf.clear()
                            processed_since_save = 0
                        continue

                    age_pass += 1

                    relay_url, final_url, method = resolve_final_url(work_page, detail_url)

                    base_row.update({
                        "中継URL": relay_url,
                        "最終動画URL": final_url,
                        "外部取得方式": method,
                    })

                    if not relay_url:
                        external_fail += 1
                        r = dict(base_row)
                        r.update({
                            "中継URL": "",
                            "最終動画URL": "",
                            "外部取得方式": "",
                            "判定": "中継URL取得失敗",
                        })
                        fail_buf.append(r)

                    elif not final_url:
                        final_fail += 1
                        r = dict(base_row)
                        r["判定"] = "最終URL取得失敗"
                        fail_buf.append(r)

                    else:
                        if final_url in seen_final_local:
                            continue
                        seen_final_local.add(final_url)

                        ok_count_local += 1
                        r = dict(base_row)
                        r["判定"] = "OK"
                        ok_buf.append(r)
                        print(f"[{worker_tag}] OK_local={ok_count_local}  {final_url}")

                    processed_since_save += 1
                    if processed_since_save >= SAVE_EVERY:
                        csv_append_rows(ok_csv, OK_HEADER, ok_buf)
                        csv_append_rows(fail_csv, FAIL_HEADER, fail_buf)
                        ok_buf.clear()
                        fail_buf.clear()
                        processed_since_save = 0

        finally:
            try:
                csv_append_rows(ok_csv, OK_HEADER, ok_buf)
                csv_append_rows(fail_csv, FAIL_HEADER, fail_buf)
            except Exception:
                pass

            try:
                for pg in ctx.pages:
                    try:
                        pg.close()
                    except Exception:
                        pass
            except Exception:
                pass
            try:
                ctx.close()
            except Exception:
                pass

    print(f"[{worker_tag}] DONE. scanned={scanned}, age_pass={age_pass}, ok_local={ok_count_local}, external_fail={external_fail}, final_fail={final_fail}")


# =========================
# master：workerを起動し、CSVを監視して合計OK=targetで停止、Excelにまとめる
# =========================
def read_csv_as_dicts(path: str) -> list[dict]:
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return []
    rows = []
    try:
        with open(path, "r", newline="", encoding="utf-8-sig") as f:
            r = csv.DictReader(f)
            for row in r:
                if row:
                    rows.append(row)
    except Exception:
        return []
    return rows


def pick_profiles(profile_base: str, workers: int) -> list[str]:
    return [f"{profile_base}_w{i}" for i in range(1, workers + 1)]


def pick_start_pages(workers: int, base: int = 0) -> list[int]:
    if base and base > 0:
        return [base + 300 * i for i in range(workers)]
    seed = random.randint(RANDOM_START_MIN, RANDOM_START_MAX)
    return [seed + 300 * i for i in range(workers)]


def run_master(outdir: str, profile_base: str, workers: int, target_ok: int, start_page_base: int = 0):
    ensure_dir(outdir)

    run_ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_root = os.path.join(outdir, f"run_{run_ts}")
    ensure_dir(run_root)

    # ★bat側で削除できるように最後に参照するテキスト（毎回上書き）
    run_root_txt = os.path.join(outdir, "last_run_root.txt")
    with open(run_root_txt, "w", encoding="utf-8") as f:
        f.write(run_root)
    print(f"[master] wrote: {run_root_txt}")

    stop_flag_path = os.path.join(run_root, "STOP.flag")

    profiles = pick_profiles(profile_base, workers)
    starts = pick_start_pages(workers, base=start_page_base)

    python_exe = os.environ.get("PYTHON_EXE_OVERRIDE", "")
    if not python_exe:
        python_exe = os.path.abspath(os.sys.executable)

    print(f"[master] outdir={outdir}")
    print(f"[master] run_root={run_root}")
    print(f"[master] workers={workers} target_ok(total)={target_ok}")
    print(f"[master] python={python_exe}")

    procs = []
    for i in range(workers):
        wtag = f"w{i+1}"
        prof = profiles[i]
        sp = starts[i]

        cmd = [
            python_exe,
            os.path.abspath(__file__),
            "--mode", "worker",
            "--worker-tag", wtag,
            "--profile-dir", prof,
            "--run-root", run_root,
            "--stop-flag", stop_flag_path,
            "--start-page", str(sp),
            "--target-ok", str(target_ok),
        ]
        print(f"[master] start {wtag}: profile={prof} start_page={sp}")
        p = subprocess.Popen(cmd, creationflags=subprocess.CREATE_NEW_CONSOLE)
        procs.append(p)
        time.sleep(WORKER_START_STAGGER_SEC)

    last_report = -1

    try:
        while True:
            ok_all = []
            for i in range(workers):
                wtag = f"w{i+1}"
                ok_csv = os.path.join(run_root, f"ok_{wtag}.csv")
                ok_all.extend(read_csv_as_dicts(ok_csv))

            uniq_ok = []
            seen_final = set()
            for row in ok_all:
                fu = (row.get("最終動画URL") or "").strip()
                if not fu:
                    continue
                if fu in seen_final:
                    continue
                seen_final.add(fu)
                uniq_ok.append(row)
                if len(uniq_ok) >= target_ok:
                    break

            if len(uniq_ok) != last_report:
                print(f"[master] OK(total unique)={len(uniq_ok)}/{target_ok}")
                last_report = len(uniq_ok)

            if len(uniq_ok) >= target_ok:
                with open(stop_flag_path, "w", encoding="utf-8") as f:
                    f.write("STOP\n")
                print("[master] STOP flag written. waiting workers to exit...")

                time.sleep(6.0)
                for p in procs:
                    if p.poll() is None:
                        try:
                            p.terminate()
                        except Exception:
                            pass
                break

            time.sleep(POLL_INTERVAL_SEC)

    finally:
        for p in procs:
            try:
                p.wait(timeout=10)
            except Exception:
                pass

    ok_all = []
    fail_all = []
    for i in range(workers):
        wtag = f"w{i+1}"
        ok_all.extend(read_csv_as_dicts(os.path.join(run_root, f"ok_{wtag}.csv")))
        fail_all.extend(read_csv_as_dicts(os.path.join(run_root, f"fail_{wtag}.csv")))

    uniq_ok_rows = []
    seen = set()
    for row in ok_all:
        fu = (row.get("最終動画URL") or "").strip()
        if not fu:
            continue
        if fu in seen:
            continue
        seen.add(fu)
        uniq_ok_rows.append(row)
        if len(uniq_ok_rows) >= target_ok:
            break

    out_xlsx = os.path.join(outdir, f"エロタレストURL_{run_ts}.xlsx")
    save_excel_two_sheets(out_xlsx, [dict(r) for r in uniq_ok_rows], [dict(r) for r in fail_all])

    print(f"[master] DONE: {out_xlsx}")
    print(f"[master] run_root: {run_root}")
    print(f"[master] Sheet1(OK unique)={len(uniq_ok_rows)} / Sheet2(FAIL)={len(fail_all)}")
    print("[master] NOTE: run_root cleanup is handled by .bat after key press.")


# =========================
# CLI
# =========================
def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["master", "worker"], default="master")
    ap.add_argument("--outdir", default=DEFAULT_OUTDIR)
    ap.add_argument("--profile-base", default=DEFAULT_PROFILE_BASE)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--target-ok", type=int, default=TARGET_OK_DEFAULT)
    ap.add_argument("--start-page-base", type=int, default=0)

    ap.add_argument("--worker-tag", default="w1")
    ap.add_argument("--profile-dir", default=DEFAULT_PROFILE_BASE)
    ap.add_argument("--start-page", type=int, default=0)
    ap.add_argument("--run-root", default="")
    ap.add_argument("--stop-flag", default="")
    return ap.parse_args()


def main():
    args = parse_args()

    if args.mode == "master":
        run_master(
            outdir=args.outdir,
            profile_base=args.profile_base,
            workers=max(1, min(int(args.workers), 4)),
            target_ok=int(args.target_ok),
            start_page_base=int(args.start_page_base),
        )
        return

    run_root = args.run_root.strip()
    stop_flag = args.stop_flag.strip()
    if not run_root or not stop_flag:
        raise SystemExit("worker mode requires --run-root and --stop-flag")

    sp = int(args.start_page) if args.start_page and args.start_page > 0 else random.randint(RANDOM_START_MIN, RANDOM_START_MAX)

    run_worker(
        worker_tag=args.worker_tag,
        profile_dir=args.profile_dir,
        start_page=sp,
        run_root=run_root,
        stop_flag_path=stop_flag,
        target_ok=int(args.target_ok),
    )


if __name__ == "__main__":
    main()