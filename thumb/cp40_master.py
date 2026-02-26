# cp40_master.py
import os
import sys
import glob
import csv
import subprocess
from datetime import datetime
from urllib.parse import urlparse

import pandas as pd

# =========================
# 設定
# =========================
EXCEL_DIR = r"C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\➂admin_check_out"
OUT_CAP_DIR = r"C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\thumb\row_out"

THIS_DIR = os.path.dirname(os.path.abspath(__file__))
CAP_YOUJIZZ   = os.path.join(THIS_DIR, "cap_youjizz.py")
CAP_ANIPORN   = os.path.join(THIS_DIR, "cap_aniporn.py")
CAP_SPANKBANG = os.path.join(THIS_DIR, "cap_spankbang.py")

HEADLESS = False
CAPTURE_COUNT = 40

# ★ リトライ条件
RETRY_PASSES = 2           # まずは2周くらいで十分（0なら無効）
RETRY_MAX_PNG = 15         # 「この枚数以下ならリトライ」
RETRY_SITES = {"youjizz"}  # 例：YouJizzだけ救済したいなら {"youjizz"} / 全部なら {"youjizz","aniporn","spankbang"}

# =========================
# Helpers
# =========================
def ensure_dir(p: str):
    os.makedirs(p, exist_ok=True)

def sanitize(s: str) -> str:
    return "".join(ch if ch not in r'\/:*?"<>|' else "_" for ch in s)

def pick_latest_excel(excel_dir: str) -> str:
    files = glob.glob(os.path.join(excel_dir, "*.xlsx"))
    if not files:
        raise FileNotFoundError(f".xlsx が見つかりません: {excel_dir}")
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return files[0]

def find_url_column(df: pd.DataFrame) -> str:
    for c in df.columns:
        if str(c).strip() == "最終動画URL":
            return c
    for c in df.columns:
        s = str(c)
        if ("最終" in s) and ("URL" in s):
            return c
    for c in df.columns:
        s = str(c)
        if "URL" in s.upper() or "url" in s.lower():
            return c
    raise KeyError("URL列が見つかりません（ヘッダーに「最終動画URL」などが必要）")

def host_of(url: str) -> str:
    try:
        return urlparse(url).netloc.lower()
    except Exception:
        return ""

def site_of(url: str) -> str:
    h = host_of(url)
    if "youjizz.com" in h:
        return "youjizz"
    if "aniporn.com" in h:
        return "aniporn"
    if "spankbang.com" in h or "jp.spankbang.com" in h:
        return "spankbang"
    return "other"

def run_root_from_excel(excel_src_path: str, out_cap_dir: str) -> str:
    base = os.path.splitext(os.path.basename(excel_src_path))[0]
    base = sanitize(base)
    run_root = os.path.join(out_cap_dir, base)
    if os.path.exists(run_root):
        suffix = datetime.now().strftime("%H%M%S")
        run_root = os.path.join(out_cap_dir, f"{base}_{suffix}")
    return run_root

def write_jobs_csv(path: str, jobs: list[dict]):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["rownum", "url"])
        for j in jobs:
            w.writerow([j["rownum"], j["url"]])

def load_jobs_csv(path: str) -> list[dict]:
    jobs = []
    with open(path, "r", newline="", encoding="utf-8-sig") as f:
        r = csv.DictReader(f)
        for row in r:
            url = (row.get("url") or "").strip()
            if not url:
                continue
            try:
                rownum = int(float(row.get("rownum") or 0))
            except Exception:
                rownum = 0
            jobs.append({"rownum": rownum, "url": url})
    return jobs

def cap_path_of(site: str) -> str:
    if site == "youjizz":
        return CAP_YOUJIZZ
    if site == "aniporn":
        return CAP_ANIPORN
    if site == "spankbang":
        return CAP_SPANKBANG
    raise ValueError(site)

def call_cap(py_path: str, jobs_csv: str, run_root: str, site: str, run_stamp: str):
    if not os.path.exists(py_path):
        raise FileNotFoundError(py_path)
    cmd = [
        sys.executable, py_path,
        "--jobs", jobs_csv,
        "--out", run_root,
        "--count", str(CAPTURE_COUNT),
        "--stamp", run_stamp,          # ★全サイト統一stamp
    ]
    if HEADLESS:
        cmd.append("--headless")
    print(f"\n=== RUN {site} ===")
    print(" ".join(cmd))
    subprocess.run(cmd, check=False)

def parse_folder_info(folder_name: str):
    """
    フォルダ名: {stamp}_{rownum}_{site}_{tok}
    例: 20260223_123456_00012_youjizz_xxx
    """
    base = os.path.basename(folder_name)
    parts = base.split("_")
    if len(parts) < 4:
        return None, None, None
    # stamp = parts[0] + "_" + parts[1]
    rowtag = parts[2]
    site = parts[3].lower()
    try:
        rownum = int(rowtag)
    except Exception:
        rownum = None
    if site not in ("youjizz", "aniporn", "spankbang"):
        return None, None, None
    return rownum, site, base

def count_png(folder: str) -> int:
    try:
        return len(glob.glob(os.path.join(folder, "*.png")))
    except Exception:
        return 0

def collect_bad_folders(run_root: str, max_png: int, sites: set[str]) -> list[dict]:
    """
    run_root配下の動画フォルダを走査し、png枚数<=max_png を BAD とする
    戻り: [{"folder":..., "rownum":..., "site":..., "png":...}, ...]
    """
    bad = []
    if not os.path.isdir(run_root):
        return bad

    for name in os.listdir(run_root):
        p = os.path.join(run_root, name)
        if not os.path.isdir(p):
            continue
        rownum, site, _ = parse_folder_info(name)
        if not rownum or not site:
            continue
        if site not in sites:
            continue
        n = count_png(p)
        if n <= max_png:
            bad.append({"folder": p, "rownum": rownum, "site": site, "png": n})
    # row順で見やすく
    bad.sort(key=lambda x: (x["site"], x["rownum"]))
    return bad

def filter_jobs_for_retry(all_jobs: list[dict], bad_list: list[dict], site: str) -> list[dict]:
    need = set((b["rownum"] for b in bad_list if b["site"] == site))
    if not need:
        return []
    return [j for j in all_jobs if j["site"] == site and int(j["rownum"]) in need]

# =========================
# main
# =========================
def main():
    ensure_dir(OUT_CAP_DIR)

    excel_src = pick_latest_excel(EXCEL_DIR)
    df = pd.read_excel(excel_src, sheet_name=0)
    url_col = find_url_column(df)

    jobs = []
    for idx, row in df.iterrows():
        url = str(row.get(url_col, "")).strip()
        if not url or url.lower() in ("nan", "none"):
            continue
        site = site_of(url)
        if site == "other":
            continue
        jobs.append({"rownum": idx + 2, "url": url, "site": site})

    run_root = run_root_from_excel(excel_src, OUT_CAP_DIR)
    ensure_dir(run_root)

    # ★ これを全capで共通にする（フォルダ名/ファイル名が行順で揃う）
    run_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    print(f"[Excel] {excel_src}")
    print(f"[URL列] {url_col}")
    print(f"[出力] {run_root}")
    print(f"[shots] {CAPTURE_COUNT}")
    print(f"[run_stamp] {run_stamp}")
    print(f"[jobs] total={len(jobs)} (youjizz={sum(1 for j in jobs if j['site']=='youjizz')}, "
          f"aniporn={sum(1 for j in jobs if j['site']=='aniporn')}, "
          f"spankbang={sum(1 for j in jobs if j['site']=='spankbang')})")

    # 初回jobs csv
    you_csv = os.path.join(run_root, "jobs_youjizz.csv")
    ani_csv = os.path.join(run_root, "jobs_aniporn.csv")
    spb_csv = os.path.join(run_root, "jobs_spankbang.csv")

    write_jobs_csv(you_csv, [j for j in jobs if j["site"] == "youjizz"])
    write_jobs_csv(ani_csv, [j for j in jobs if j["site"] == "aniporn"])
    write_jobs_csv(spb_csv, [j for j in jobs if j["site"] == "spankbang"])

    # 初回実行（順番に。プロファイル衝突回避）
    if os.path.getsize(you_csv) > 0:
        call_cap(CAP_YOUJIZZ, you_csv, run_root, "youjizz", run_stamp)
    if os.path.getsize(ani_csv) > 0:
        call_cap(CAP_ANIPORN, ani_csv, run_root, "aniporn", run_stamp)
    if os.path.getsize(spb_csv) > 0:
        call_cap(CAP_SPANKBANG, spb_csv, run_root, "spankbang", run_stamp)

    # リトライ・パス（同じstampで同じフォルダに上書き）
    for pass_i in range(RETRY_PASSES):
        bad = collect_bad_folders(run_root, max_png=RETRY_MAX_PNG, sites=RETRY_SITES)
        if not bad:
            print(f"\n[retry] pass={pass_i+1} 対象なし（png<= {RETRY_MAX_PNG} のフォルダなし）")
            break

        print(f"\n[retry] pass={pass_i+1} 対象={len(bad)}（png<= {RETRY_MAX_PNG}）")
        for b in bad[:40]:
            print(f"  - {b['site']} row={b['rownum']} png={b['png']} folder={os.path.basename(b['folder'])}")
        if len(bad) > 40:
            print(f"  ... ({len(bad)-40} more)")

        # サイト別に必要なrowだけ抽出して再実行
        for site in sorted(RETRY_SITES):
            retry_jobs = filter_jobs_for_retry(jobs, bad, site)
            if not retry_jobs:
                continue
            retry_csv = os.path.join(run_root, f"retry_jobs_{site}_pass{pass_i+1}.csv")
            write_jobs_csv(retry_csv, retry_jobs)
            call_cap(cap_path_of(site), retry_csv, run_root, f"{site}(retry)", run_stamp)

    print("\nDone.")
    print(f"[run_root] {run_root}")

if __name__ == "__main__":
    main()