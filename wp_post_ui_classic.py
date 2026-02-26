import re
import csv
import time
import random
from pathlib import Path
from datetime import datetime

from openpyxl import load_workbook
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

# =========================
# 設定
# =========================
# ★参照Excelフォルダ（あなた指定：④wp_post）
EXCEL_DIR = r"C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\④wp_post"

# ★サムネ出力フォルダ（あなたの運用：thumb\thumb_out）
THUMB_DIR = r"C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\thumb\thumb_out"

# ★新しいWPに更新
SITE_BASE     = "https://mmmeeeccc.com"
WP_ADMIN_HOME = f"{SITE_BASE}/wp-admin/index.php"
WP_NEW_POST   = f"{SITE_BASE}/wp-admin/post-new.php"

PROFILE_DIR = r"C:\naishoku_edge_profile"

CATEGORY_NAME = "エロアニメ"
SAVE_AS_DRAFT = True  # 下書き保存

COL_URL_CANDIDATES = ["最終動画URL（正規化済み）", "最終動画URL"]
COL_TAGS = "管理ページ_抽出タグ_12"

# 動画タイトル列（手入力済み）
COL_TITLE = "動画タイトル"

# 投稿済みチェック列
COL_POSTED = "投稿済み"
POSTED_MARK = "✓"

# =========================
# ★サムネファイル名対応（tag01形式対応）
# 例：
#   20260220_123456_12_tag01_thumb.jpg
#   20260131_190422_12_k_thumb.jpg
# どちらも拾えるようにする
# =========================
THUMB_PARSE_RE = re.compile(
    r"""
    _(?P<row>\d+)_                         # _12_
    (?P<tag>[^_]+)?                        # tag01 / k / 何か（任意）
    _?thumb\.(?P<ext>jpg|jpeg|png|webp)$    # _thumb.jpg
    """,
    re.IGNORECASE | re.VERBOSE
)

TAG_SPLIT_RE = re.compile(r"[,\s]+")

LOG_DIR = r"C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool"

# =========================
# 投稿本文
# =========================
def build_post_html(final_url: str, image_url: str) -> str:
    return f'''<div id="kabuse">
<div align="center"><a href="{final_url}" target="_blank" rel="noopener"><img src="{image_url}" /></a></div>
</div>
<p><center><span style="font-size: 10pt;">Xを押すと広告が消えます</span></center>
<center><span style="font-size: 10pt;">画像を押して動画を見る〈同時にFANZAが開きます〉</span></center></p>
'''

# =========================
# Excel
# =========================
def latest_xlsx():
    files = [f for f in Path(EXCEL_DIR).glob("*.xlsx") if not f.name.startswith("~$")]
    if not files:
        raise RuntimeError(f"④wp_post に xlsx が見つかりません: {EXCEL_DIR}")
    return max(files, key=lambda f: f.stat().st_mtime)

def find_col(ws, name: str):
    for c in range(1, ws.max_column + 1):
        v = ws.cell(1, c).value
        if isinstance(v, str) and v.strip() == name:
            return c
    return None

def pick_url_col(ws):
    for n in COL_URL_CANDIDATES:
        c = find_col(ws, n)
        if c:
            return c
    return None

def ensure_col(ws, col_name: str) -> int:
    c = find_col(ws, col_name)
    if c:
        return c
    new_c = ws.max_column + 1
    ws.cell(1, new_c).value = col_name
    return new_c

def parse_tags(value):
    if value is None:
        return []
    s = str(value).strip()
    if not s:
        return []
    return [p.strip() for p in TAG_SPLIT_RE.split(s) if p.strip()][:12]

# =========================
# サムネ探索（同一row複数はランダム1枚）
# =========================
def build_thumb_map():
    """
    rownum -> thumb Path を返す
    同一rowに複数あればランダムで1枚選ぶ
    """
    thumb_map = {}
    cand_map = {}  # rownum -> [Path, Path, ...]

    p = Path(THUMB_DIR)
    if not p.exists():
        print("[WARN] THUMB_DIR が存在しません:", THUMB_DIR)
        return thumb_map

    for f in p.iterdir():
        if not f.is_file():
            continue
        if f.suffix.lower() not in [".jpg", ".jpeg", ".png", ".webp"]:
            continue

        m = THUMB_PARSE_RE.search(f.name)
        if not m:
            continue

        rownum = int(m.group("row"))
        cand_map.setdefault(rownum, []).append(f)

    # ランダム選択
    for rownum, files in cand_map.items():
        thumb_map[rownum] = random.choice(files)

    print("[THUMB_ROW_LIST]", sorted(thumb_map.keys()))
    return thumb_map

# =========================
# Playwright（Classic Editor）
# =========================
def ensure_logged_in(page):
    page.goto(WP_ADMIN_HOME, wait_until="domcontentloaded")
    time.sleep(1.0)

    if page.locator("#wpadminbar").count() > 0:
        return

    print("\n[LOGIN] ログイン画面です。Edgeに手動ログインしてください。")
    print("        ★『ログイン状態を保存する』にチェック推奨")
    input("        ログイン完了したら Enter：")

    page.goto(WP_ADMIN_HOME, wait_until="domcontentloaded")
    time.sleep(1.0)

    if page.locator("#wpadminbar").count() == 0:
        raise RuntimeError("ログイン後も管理バーが見つかりません（ログイン未完了の可能性）")

def fill_title_classic(page, title: str):
    page.locator("#title").wait_for(timeout=15000)
    page.locator("#title").fill(title)

def fill_content_classic(page, html: str):
    if page.locator("#content-html").count() > 0:
        page.locator("#content-html").first.click()
        time.sleep(0.2)
    page.locator("#content").wait_for(timeout=15000)
    page.locator("#content").fill(html)

def set_tags_classic(page, tags):
    if not tags:
        return

    inp = page.locator("#new-tag-post_tag")
    if inp.count() == 0:
        inp = page.locator("input[name='newtag[post_tag]']")
    if inp.count() == 0:
        inp = page.locator("#tagsdiv-post_tag input[type='text']")

    if inp.count() == 0:
        return

    inp = inp.first
    inp.fill(", ".join(tags))

    btn_candidates = [
        "#new-tag-post_tag-submit",
        "#tagsdiv-post_tag .tagadd",
        "#tagsdiv-post_tag input.tagadd",
        "#tagsdiv-post_tag button.tagadd",
        "#tagsdiv-post_tag input.button",
        "#tagsdiv-post_tag button.button",
    ]
    for sel in btn_candidates:
        btn = page.locator(sel)
        if btn.count() > 0:
            btn.first.click(force=True)
            time.sleep(0.3)
            return

    inp.press("Enter")
    time.sleep(0.3)

def set_category_js(page, category_name: str):
    page.wait_for_selector("#categorydiv", timeout=20000)
    js = f"""
    (() => {{
      const norm = (s) => (s||'').replace(/\\s+/g,'').trim();
      const target = norm("{category_name}");
      const labels = document.querySelectorAll('#categorydiv label');
      for (const label of labels) {{
        if (norm(label.textContent) === target) {{
          let input = label.querySelector('input[type=checkbox]') || label.previousElementSibling || label.closest('li')?.querySelector('input[type=checkbox]');
          if (input && !input.checked) input.click();
          return true;
        }}
      }}
      return false;
    }})();
    """
    if not page.evaluate(js):
        raise RuntimeError(f"カテゴリ「{category_name}」をチェックできませんでした")

def save_draft(page):
    btn = page.locator("#save-post")
    if btn.count() == 0:
        btn = page.locator("input:has-text('下書き保存'), button:has-text('下書き保存')")
    if btn.count() == 0:
        raise RuntimeError("下書き保存ボタンが見つかりませんでした")

    btn.first.click(force=True)
    try:
        page.locator("#message, .notice, .updated").first.wait_for(timeout=8000)
    except PWTimeout:
        pass
    time.sleep(0.3)

def get_post_id_from_url(url: str) -> str:
    m = re.search(r"[?&]post=(\d+)", url)
    return m.group(1) if m else ""

def open_media_modal_from_featured(page):
    page.wait_for_selector("#postimagediv", timeout=20000)

    set_link = page.locator("#postimagediv a:has-text('アイキャッチ画像を設定')")
    if set_link.count() == 0:
        return False

    set_link.first.click()
    page.locator(".media-modal").wait_for(timeout=20000)
    return True

def media_search_select_first(page, filename: str):
    lib_tab = page.locator(".media-menu-item:has-text('メディアライブラリ')")
    if lib_tab.count() > 0:
        lib_tab.first.click()

    search = page.locator("input#media-search-input")
    if search.count() == 0:
        search = page.locator(".media-frame input[type='search']")
    if search.count() == 0:
        search = page.locator(".media-frame input[type='text'][placeholder]")
    if search.count() == 0:
        raise RuntimeError("メディアモーダルの検索欄が見つかりませんでした")

    search.first.fill(filename)
    time.sleep(1.0)

    items = page.locator(".attachments .attachment")
    if items.count() == 0:
        raise RuntimeError(f"メディア検索結果が0件です（検索={filename}）")

    items.first.click()
    time.sleep(0.3)

def get_media_copy_url_value(page) -> str:
    candidates = [
        "input.attachment-details-copy-link",
        "input.urlfield",
        ".attachment-details input[type='text']",
    ]
    for sel in candidates:
        loc = page.locator(sel)
        if loc.count() > 0:
            val = loc.first.input_value().strip()
            if val.startswith("http"):
                return val

    text = page.locator(".attachment-details").inner_text() if page.locator(".attachment-details").count() else ""
    m = re.search(r"https?://[^\s]+", text)
    if m:
        return m.group(0)
    raise RuntimeError("メディア詳細からURLを取得できませんでした")

def click_set_featured_confirm(page):
    btn = page.locator(".media-button-select:has-text('アイキャッチ画像を設定')")
    if btn.count() == 0:
        btn = page.locator(".media-button:has-text('アイキャッチ画像を設定')")
    if btn.count() == 0:
        btn = page.locator(".media-button-select, .media-button-primary")
    if btn.count() == 0:
        raise RuntimeError("アイキャッチ確定ボタンが見つかりませんでした")

    btn.first.click(force=True)

    try:
        page.locator(".media-modal").wait_for(state="hidden", timeout=20000)
    except PWTimeout:
        pass

def set_featured_and_get_canonical_url(page, filename: str) -> str:
    opened = open_media_modal_from_featured(page)
    if not opened:
        return ""

    last_err = None
    for _ in range(3):
        try:
            media_search_select_first(page, filename)
            canonical_url = get_media_copy_url_value(page)
            click_set_featured_confirm(page)
            return canonical_url
        except Exception as e:
            last_err = e
            time.sleep(0.8)

    raise RuntimeError(f"メディアURL取得に失敗: {filename} ({type(last_err).__name__})")

# =========================
# メイン
# =========================
def main():
    xlsx = latest_xlsx()
    print("[EXCEL]", xlsx)

    wb = load_workbook(xlsx, data_only=False)
    ws = wb.worksheets[0]

    url_col = pick_url_col(ws)
    if not url_col:
        raise RuntimeError(f"URL列が見つかりません。候補: {COL_URL_CANDIDATES}")

    tags_col = find_col(ws, COL_TAGS)
    title_col = find_col(ws, COL_TITLE)
    if not title_col:
        raise RuntimeError(f"動画タイトル列「{COL_TITLE}」が見つかりません")

    posted_col = ensure_col(ws, COL_POSTED)
    thumbs = build_thumb_map()

    try:
        target_count = int(input("何件投稿しますか？ 数字を入力してください：").strip())
    except Exception:
        print("[INFO] 数字として読み取れませんでした。0件として終了します。")
        return

    if target_count <= 0:
        print("[INFO] 0件指定なので終了します。")
        return

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = Path(LOG_DIR) / f"wp_ui_log_{Path(xlsx).stem}_{ts}.csv"

    posted_done = 0

    with open(log_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["row","final_url","title","thumb_file","post_id","edit_url","img_url_used","featured","result"])

        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                PROFILE_DIR, channel="msedge", headless=False, viewport={"width": 1400, "height": 900}
            )
            page = ctx.new_page()
            ensure_logged_in(page)

            for row in range(2, ws.max_row + 1):
                if posted_done >= target_count:
                    break

                final_url = ws.cell(row, url_col).value
                if not final_url or not isinstance(final_url, str):
                    continue
                final_url = final_url.strip()
                if not final_url:
                    continue

                posted_flag = ws.cell(row, posted_col).value
                if isinstance(posted_flag, str) and posted_flag.strip():
                    continue

                title = ws.cell(row, title_col).value
                title = str(title).strip() if title is not None else ""
                if not title:
                    writer.writerow([row, final_url, "", "", "", "", "", "", "skip_no_title"])
                    continue

                thumb = thumbs.get(row)
                if not thumb:
                    writer.writerow([row, final_url, title, "", "", "", "", "", "skip_no_thumb"])
                    continue

                try:
                    page.goto(WP_NEW_POST, wait_until="domcontentloaded")
                    time.sleep(1.0)

                    fill_title_classic(page, title)

                    media_url = set_featured_and_get_canonical_url(page, thumb.name)
                    if not media_url:
                        raise RuntimeError("アイキャッチURL（メディアURL）が空でした")

                    html = build_post_html(final_url, media_url)
                    fill_content_classic(page, html)

                    tags = parse_tags(ws.cell(row, tags_col).value) if tags_col else []
                    set_tags_classic(page, tags)
                    set_category_js(page, CATEGORY_NAME)

                    if SAVE_AS_DRAFT:
                        save_draft(page)

                    edit_url = page.url
                    post_id = get_post_id_from_url(edit_url)

                    ws.cell(row, posted_col).value = POSTED_MARK
                    wb.save(xlsx)

                    posted_done += 1
                    writer.writerow([row, final_url, title, thumb.name, post_id, edit_url, media_url, "set", "ok"])
                    print(f"[OK] {posted_done}/{target_count} row={row} post_id={post_id} thumb={thumb.name}")

                except Exception as e:
                    msg = str(e).replace("\n"," ")[:260]
                    writer.writerow([row, final_url, title, thumb.name, "", page.url, "", "", f"error: {msg}"])
                    print(f"[ERR] row={row} {msg}")

            ctx.close()

    if posted_done < target_count:
        print(f"\n[FINISH] 指定={target_count}件 / 投稿できた={posted_done}件")
        print("         未投稿行が足りない・タイトル無し・サムネ無し等で指定件数に達しませんでした。")
    else:
        print(f"\n[FINISH] 指定={target_count}件 / 投稿できた={posted_done}件（達成）")

    print("[LOG]", log_path)

if __name__ == "__main__":
    main()