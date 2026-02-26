# admin_check_links.py
import os
import glob
import re
import random
from urllib.parse import quote
from datetime import datetime

from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font
from playwright.sync_api import sync_playwright

# ====== 設定 ======
PROFILE_DIR = r"C:\naishoku_edge_profile"

# ★ 新しい管理ページ（http）
ADMIN_HOME = "http://anime.eroterest.net/site_admin/"
# ★ duplication も http に統一（ここが修正点）
ADMIN_BASE = "http://anime.eroterest.net/site_admin/duplication/?url="

# ★ フォルダ名変更（ここだけ変更）
INPUT_FOLDER = r"C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\➁admin_check_in"
OUT_FOLDER   = r"C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\➂admin_check_out"

# ====== タグ抽出（ピンクタグ）設定 ======
MAX_TAGS = 12
MAX_VISITS = 10
MAX_CANDIDATE_PAGES = 300
SEL_PINK_TAGS = "div.pageDetail div.itemTag a"

# ====== 速度モード ======
BLOCK_RESOURCE_TYPES = {"image", "media", "font"}  # CSSは止めない

# ====== age判定 ======
AGE_TEXT_RE = re.compile(r"\d+\s*(?:分前|時間前|日前|週前|ヶ月前|か月前|ヶ月以上前|年以上前|年前)")
OK_TOKENS = ("週前", "ヶ月前", "か月前", "年前", "ヶ月以上前", "年以上前")
NG_TOKENS = ("日前", "時間前", "分前")

START_MARKERS = (
    "youJizz リンク", "youJizz 埋め込み",
    "spankbang", "SpankBang",
    "aniporn", "AniPorn",
)

# ====== 入力Excel選択（全件） ======
def pick_all_excels(folder: str) -> list[str]:
    files = glob.glob(os.path.join(folder, "*.xlsx"))
    if not files:
        raise FileNotFoundError("xlsxが見つかりません")
    # 更新日時の新しい順（挙動安定）
    files.sort(key=os.path.getmtime, reverse=True)
    return files

# ====== Playwright ======
def enable_speed_mode(page):
    page.route(
        "**/*",
        lambda r, req: r.abort() if req.resource_type in BLOCK_RESOURCE_TYPES else r.continue_()
    )

def get_body_text(page) -> str:
    return page.evaluate("() => document.body?.innerText || ''")

# ====== age抽出 ======
def extract_latest_age_text(body_text: str):
    lines = [l.strip() for l in body_text.splitlines() if l.strip()]
    in_result = False
    in_block = False

    for ln in lines:
        if ln == "検索結果":
            in_result = True
            continue
        if not in_result:
            continue

        if any(ln.startswith(m) for m in START_MARKERS):
            in_block = True
            continue
        if not in_block:
            continue

        m = AGE_TEXT_RE.search(ln)
        if m:
            return m.group(0)
    return None

def okng_from_age_text(age_text):
    if not age_text:
        return "UNKNOWN"
    if any(t in age_text for t in OK_TOKENS):
        return "OK"
    if any(t in age_text for t in NG_TOKENS):
        return "NG"
    return "UNKNOWN"

# ====== タグ抽出 ======
def extract_pink_tags(page):
    tags = []
    loc = page.locator(SEL_PINK_TAGS)
    cnt = loc.count()
    for i in range(cnt):
        try:
            t = loc.nth(i).inner_text().strip()
            if t:
                tags.append(t)
        except Exception:
            pass
    return tags

def parse_page_urls(page):
    urls = []
    loc = page.locator("a[href*='/page/']")
    cnt = loc.count()
    for i in range(min(cnt, MAX_CANDIDATE_PAGES)):
        href = loc.nth(i).get_attribute("href")
        if href and href.startswith("https://anime.eroterest.net/page/"):
            urls.append(href)
    # 重複除去（順序保持）
    return list(dict.fromkeys(urls))

def collect_tags(page, urls):
    random.shuffle(urls)
    picked, seen = [], set()
    visited = 0

    for u in urls:
        if visited >= MAX_VISITS or len(picked) >= MAX_TAGS:
            break
        visited += 1

        page.goto(u, timeout=60000)
        page.wait_for_load_state("domcontentloaded")

        for t in extract_pink_tags(page):
            if t not in seen:
                seen.add(t)
                picked.append(t)
                if len(picked) >= MAX_TAGS:
                    break

    return ", ".join(picked), len(picked), visited

# ====== ヘッダーから列番号取得 ======
def find_col(headers: list[str], *candidates: str) -> int:
    """
    headers: 1行目の文字列配列
    candidates: あり得る列名（優先順）
    return: 1-based column index
    """
    for name in candidates:
        if name in headers:
            return headers.index(name) + 1
    raise ValueError(f"列が見つかりません: {candidates}")

# ====== main ======
def main():
    os.makedirs(OUT_FOLDER, exist_ok=True)

    in_excels = pick_all_excels(INPUT_FOLDER)

    # 出力ヘッダー（最後に手入力用の動画タイトル列）
    out_headers = [
        "最終動画URL",
        "管理ページ_URL",
        "管理ページ_最新_age_text",
        "管理ページ_OKNG",
        "管理ページ_status",
        f"管理ページ_抽出タグ_{MAX_TAGS}",
        "管理ページ_採用タグ数",
        "管理ページ_実遷移数",
        "動画タイトル",  # 手入力用
    ]

    wb_out = Workbook()
    ws_ok = wb_out.active
    ws_ok.title = "1週前以上"
    ws_ng = wb_out.create_sheet("6日以内")
    ws_ok.append(out_headers)
    ws_ng.append(out_headers)

    link_font = Font(color="0000FF", underline="single")

    # 全Excel横断で重複排除
    seen_urls = set()

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            PROFILE_DIR, channel="msedge", headless=False
        )
        page = ctx.new_page()
        enable_speed_mode(page)

        page.goto(ADMIN_HOME)
        page.wait_for_load_state("domcontentloaded")

        for in_xlsx in in_excels:
            try:
                wb_in = load_workbook(in_xlsx)
            except Exception as e:
                print(f"[SKIP] 読み込み失敗: {in_xlsx} ({type(e).__name__})")
                continue

            ws_in = wb_in["Sheet1"] if "Sheet1" in wb_in.sheetnames else wb_in.worksheets[0]

            headers = [
                str(ws_in.cell(1, c).value or "")
                for c in range(1, ws_in.max_column + 1)
            ]

            try:
                col_final = find_col(headers, "最終動画URL（正規化済み）", "最終動画URL")
                col_judge = find_col(headers, "判定")
            except Exception as e:
                print(f"[SKIP] 必須列なし: {in_xlsx} ({e})")
                continue

            for r in range(2, ws_in.max_row + 1):
                judge = str(ws_in.cell(r, col_judge).value or "").strip()
                final_url = str(ws_in.cell(r, col_final).value or "").strip()

                if judge != "OK" or not final_url:
                    continue

                # 重複URLは破棄
                if final_url in seen_urls:
                    continue
                seen_urls.add(final_url)

                admin_url = ADMIN_BASE + quote(final_url, safe="")

                age_text = None
                okng = "UNKNOWN"
                status = "SKIP"
                tags = ""
                tag_cnt = 0
                visited = 0

                try:
                    page.goto(admin_url, timeout=60000)
                    page.wait_for_load_state("domcontentloaded")

                    body = get_body_text(page)
                    if "検索結果" in body:
                        age_text = extract_latest_age_text(body)
                        okng = okng_from_age_text(age_text)
                        status = "OK" if age_text else "AGE_NOT_FOUND"

                        urls = parse_page_urls(page)
                        tags, tag_cnt, visited = collect_tags(page, urls)
                    else:
                        okng = "UNKNOWN"
                        status = "NO_RESULT_VIEW"

                except Exception as e:
                    okng = "UNKNOWN"
                    status = f"ERROR:{type(e).__name__}"

                row = [
                    final_url,
                    admin_url,
                    age_text,
                    okng,
                    status,
                    tags,
                    tag_cnt,
                    visited,
                    "",  # 動画タイトル（手入力用）
                ]

                target = ws_ok if okng == "OK" else ws_ng
                target.append(row)

                # ハイパーリンク化（最終動画URL / 管理ページ_URL）
                r_idx = target.max_row
                for c in (1, 2):
                    cell = target.cell(r_idx, c)
                    cell.hyperlink = cell.value
                    cell.font = link_font

        ctx.close()

    # ★ 出力ファイル名：チェック済みURL_生成日時.xlsx
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = os.path.join(OUT_FOLDER, f"チェック済みURL_{ts}.xlsx")
    wb_out.save(out_path)
    print("SAVED:", out_path)

if __name__ == "__main__":
    main()
