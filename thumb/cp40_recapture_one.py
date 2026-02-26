# cp40_recapture_one.py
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

# =========================
# helpers
# =========================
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

def ensure_dir(p: str):
    os.makedirs(p, exist_ok=True)

def run_root_from_excel(excel_src_path: str, out_cap_dir: str) -> str:
    base = os.path.splitext(os.path.basename(excel_src_path))[0]
    base = "".join(ch if ch not in r'\/:*?"<>|' else "_" for ch in base)
    run_root = os.path.join(out_cap_dir, base)
    if os.path.exists(run_root):
        suffix = datetime.now().strftime("%H%M%S")
        run_root = os.path.join(out_cap_dir, f"{base}_{suffix}")
    return run_root

def write_one_job_csv(run_root: str, rownum: int, url: str) -> str:
    path = os.path.join(run_root, f"job_row{rownum}.csv")
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["rownum", "url"])
        w.writerow([rownum, url])
    return path

def call_cap(py_path: str, jobs_csv: str, run_root: str, site: str):
    cmd = [
        sys.executable,
        py_path,
        "--jobs", jobs_csv,
        "--out", run_root,
        "--count", str(CAPTURE_COUNT),
    ]
    if HEADLESS:
        cmd.append("--headless")
    print(f"\n=== RECAPTURE {site} ===")
    print(" ".join(cmd))
    subprocess.run(cmd, check=False)

def cap_path_for_site(site: str) -> str | None:
    if site == "youjizz":
        return CAP_YOUJIZZ
    if site == "aniporn":
        return CAP_ANIPORN
    if site == "spankbang":
        return CAP_SPANKBANG
    return None

def main():
    ensure_dir(OUT_CAP_DIR)

    excel_src = pick_latest_excel(EXCEL_DIR)
    df = pd.read_excel(excel_src, sheet_name=0)
    url_col = find_url_column(df)

    print(f"[Excel] {excel_src}")
    print(f"[URL列] {url_col}")
    print()

    # どのrun_rootに吐くか（既存を使いたいことが多い）
    print("出力先 run_root を指定できます。空Enterなら新規作成。")
    print(f"例: {OUT_CAP_DIR}\\（既存フォルダ名）")
    run_root_in = input("run_root path > ").strip().strip('"')

    if run_root_in:
        run_root = run_root_in
    else:
        run_root = run_root_from_excel(excel_src, OUT_CAP_DIR)

    ensure_dir(run_root)
    print(f"[out] {run_root}")
    print()

    # 行番号を聞く
    s = input("何行目(rownum)を再キャプチャ？ (例: 25) > ").strip()
    try:
        rownum = int(s)
    except Exception:
        print("[ERR] rownum は整数で入力して")
        return

    # rownum は Excelの「表示行」基準（idx+2）なので idx = rownum-2
    idx = rownum - 2
    if idx < 0 or idx >= len(df):
        print(f"[ERR] rownum={rownum} は範囲外（2〜{len(df)+1}）")
        return

    url = str(df.loc[idx, url_col]).strip()
    if not url or url.lower() in ("nan", "none"):
        print(f"[ERR] rownum={rownum} のURLが空")
        return

    site = site_of(url)
    if site == "other":
        print(f"[ERR] rownum={rownum} は対象外ドメイン: {url}")
        return

    py_path = cap_path_for_site(site)
    if not py_path or not os.path.exists(py_path):
        print(f"[ERR] cap が見つからない: {py_path}")
        return

    one_csv = write_one_job_csv(run_root, rownum, url)
    call_cap(py_path, one_csv, run_root, site)

    print("\nDone.")
    print(f"[run_root] {run_root}")

if __name__ == "__main__":
    main()