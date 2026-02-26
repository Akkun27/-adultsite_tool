# cap_aniporn.py
import os
import re
import csv
import time
import argparse
import multiprocessing as mp
from datetime import datetime
from urllib.parse import urlparse

from PIL import Image, ImageStat
from playwright.sync_api import sync_playwright

# =========================
# 設定
# =========================
PROFILE_W = [
    r"C:\naishoku_edge_profile_w1",
    r"C:\naishoku_edge_profile_w2",
    r"C:\naishoku_edge_profile_w3",
    r"C:\naishoku_edge_profile_w4",
]
WORKERS = 4

NAV_TIMEOUT_MS = 60000

UI_HIDE_WAIT_MS = 280
BLACK_MEAN_THRESH = 8.0

TICK_TIMEOUT_MS = 6000
TICK_MIN_DELTA = 0.10

EDGE_ARGS = [
    "--mute-audio",
    "--autoplay-policy=no-user-gesture-required",
    "--disable-blink-features=AutomationControlled",
    "--disable-infobars",
    "--disable-features=Translate,TranslateUI",
    "--lang=ja-JP",
]

# AniPorn: “毎回復活するcookie”対策（ここが肝）
COOKIE_SCAN_EVERY_SHOT = True
COOKIE_WAIT_AFTER_CLICK_MS = 200

# 並びを安定させる
ROWNUM_PAD = 5  # 00001〜

# =========================
# Utils
# =========================
def ensure_dir(p: str):
    os.makedirs(p, exist_ok=True)

def sanitize(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", name)

def token_from_url(url: str) -> str:
    u = url.rstrip("/")
    m = re.search(r"/video/([^/?#]+)", u)
    if m:
        return sanitize(m.group(1))[:32]
    last = u.split("/")[-1]
    return sanitize(last)[:32] if last else "video"

def idx_to_tag(i: int) -> str:
    return f"tag{i+1:02d}"

def is_black_frame(path: str, mean_thresh: float = BLACK_MEAN_THRESH) -> bool:
    try:
        img = Image.open(path).convert("L")
        m = ImageStat.Stat(img).mean[0]
        return m < mean_thresh
    except Exception:
        return False

def make_pcts(n: int) -> list[float]:
    if n <= 1:
        return [0.5]
    n_front = max(1, round(n * 8 / 40))
    n_mid   = max(1, round(n * 24 / 40))
    n_back  = max(1, n - n_front - n_mid)
    while n_front + n_mid + n_back < n:
        n_mid += 1
    while n_front + n_mid + n_back > n:
        if n_mid > 1: n_mid -= 1
        elif n_back > 1: n_back -= 1
        else: n_front -= 1

    def lin(a, b, k):
        if k <= 1:
            return [(a + b) / 2]
        step = (b - a) / (k - 1)
        return [a + step * i for i in range(k)]

    p = []
    p += lin(0.05, 0.22, n_front)
    p += lin(0.30, 0.78, n_mid)
    p += lin(0.82, 0.95, n_back)
    p = [min(0.98, max(0.02, float(x))) for x in p]
    return p[:n]

# =========================
# Page helpers
# =========================
def init_mute_all(page):
    try:
        page.add_init_script("""
        () => {
          const muteAll = () => {
            document.querySelectorAll('video,audio').forEach(v=>{
              try { v.muted=true; v.volume=0; } catch(e){}
            });
          };
          muteAll();
          new MutationObserver(muteAll).observe(document.documentElement,{childList:true,subtree:true});
        }
        """)
    except Exception:
        pass

def stabilize_before_shot(page, wait_ms: int):
    try:
        page.evaluate("""
        () => {
          if (!document.getElementById('__cap_hide_controls__')) {
            const s = document.createElement('style');
            s.id = '__cap_hide_controls__';
            s.textContent = `
              video::-webkit-media-controls { display:none !important; }
              video::-webkit-media-controls-enclosure { display:none !important; }
              video::-webkit-media-controls-panel { display:none !important; }
              .vjs-control-bar, .vjs-big-play-button, .jw-controls, .jw-overlays,
              .plyr__controls, .plyr__control--overlaid { display:none !important; }
            `;
            document.head.appendChild(s);
          }
          const v = document.querySelector('video');
          if (v) { try { v.controls=false; } catch(e){} }
        }
        """)
    except Exception:
        pass
    try:
        page.mouse.move(5, 5)
    except Exception:
        pass
    page.wait_for_timeout(wait_ms)

def click_play(page) -> bool:
    sels = [
        ".vjs-big-play-button",
        ".jw-display-icon-container",
        ".plyr__control--overlaid",
        "button[aria-label*='Play']",
        "button:has-text('Play')",
        "text=/play/i",
    ]
    for sel in sels:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0:
                loc.click(timeout=800)
                return True
        except Exception:
            pass
    try:
        v = page.locator("video").first
        if v.count() > 0:
            box = v.bounding_box()
            if box:
                page.mouse.click(box["x"] + box["width"]*0.5, box["y"] + box["height"]*0.5, timeout=800)
                return True
    except Exception:
        pass
    return False

def get_video_state(page):
    js = r"""
    () => {
      const v = document.querySelector('video');
      if (!v) return null;
      return {
        ct: Number.isFinite(v.currentTime) ? v.currentTime : 0,
        dur: Number.isFinite(v.duration) ? v.duration : null,
        w: v.videoWidth || 0,
        h: v.videoHeight || 0,
        paused: !!v.paused
      };
    }
    """
    try:
        return page.evaluate(js)
    except Exception:
        return None

def wait_tick(page, timeout_ms: int, min_delta: float) -> bool:
    st = get_video_state(page)
    if not st:
        return False
    t0 = float(st["ct"] or 0.0)
    t_start = time.time()
    while (time.time() - t_start) * 1000 < timeout_ms:
        try:
            click_play(page)
        except Exception:
            pass
        page.wait_for_timeout(250)
        st2 = get_video_state(page)
        if st2 and float(st2["ct"] or 0.0) >= t0 + min_delta:
            return True
    return False

def cookie_kill_every_time(page):
    """
    AniPornの右下cookieが「復活する」タイプに備えて：
    1) Acceptクリックを探索
    2) 見つからない/間に合わない場合も CSS で強制非表示
    """
    sels = [
        "button:has-text('Accept')",
        "button:has-text('I agree')",
        "button:has-text('AGREE')",
        "button:has-text('OK')",
        "text=/accept/i",
        "text=/agree/i",
        "button[aria-label*='accept']",
    ]
    for sel in sels:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0:
                loc.click(timeout=700)
                page.wait_for_timeout(COOKIE_WAIT_AFTER_CLICK_MS)
                break
        except Exception:
            pass

    try:
        page.evaluate("""
        () => {
          if (document.getElementById('__cookie_kill__')) return;
          const s = document.createElement('style');
          s.id = '__cookie_kill__';
          s.textContent = `
            [id*="cookie"], [class*="cookie"],
            [id*="consent"], [class*="consent"],
            [class*="gdpr"], [id*="gdpr"],
            [class*="privacy"], [id*="privacy"],
            [class*="banner"], [id*="banner"],
            [class*="qc-cmp2"], [id*="qc-cmp2"],
            .fc-consent-root, .fc-dialog, .fc-overlay,
            .osano-cm-window, .osano-cm-dialog,
            .cc-window, .cookie-banner, .cookie-consent
            { display:none !important; visibility:hidden !important; opacity:0 !important; pointer-events:none !important; }
          `;
          document.head.appendChild(s);
        }
        """)
    except Exception:
        pass

# =========================
# Worker
# =========================
def split_round_robin(items, k):
    buckets = [[] for _ in range(k)]
    for i, it in enumerate(items):
        buckets[i % k].append(it)
    return buckets

def worker(worker_idx: int, jobs: list[dict], run_root: str, count: int, headless: bool, stamp: str):
    profile_dir = PROFILE_W[worker_idx]

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=profile_dir,
            channel="msedge",
            headless=headless,
            viewport={"width": 1280, "height": 720},
            args=EDGE_ARGS,
        )
        page = ctx.new_page()
        init_mute_all(page)

        for job in jobs:
            url = job["url"]
            rownum = job["rownum"]
            rowtag = f"{int(rownum):0{ROWNUM_PAD}d}"
            tok = token_from_url(url)

            out_folder = os.path.join(run_root, sanitize(f"{stamp}_{rowtag}_aniporn_{tok}"))
            ensure_dir(out_folder)

            try:
                page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
                page.wait_for_timeout(800)

                v = page.locator("video").first
                if v.count() == 0:
                    page.wait_for_timeout(1200)
                    v = page.locator("video").first
                if v.count() == 0:
                    continue

                click_play(page)
                wait_tick(page, TICK_TIMEOUT_MS, TICK_MIN_DELTA)

                st = get_video_state(page) or {}
                dur = st.get("dur") or 300.0
                dur = float(dur) if dur else 300.0

                pcts = make_pcts(count)

                for i, pct in enumerate(pcts):
                    tag = idx_to_tag(i)
                    t = max(0.8, min(dur - 0.8, dur * pct))

                    # seek
                    try:
                        page.evaluate(
                            """({t}) => {
                                const v=document.querySelector('video');
                                if(!v) return false;
                                try { v.currentTime = t; return true; } catch(e){ return false; }
                            }""",
                            {"t": float(t)},
                        )
                    except Exception:
                        pass

                    if COOKIE_SCAN_EVERY_SHOT:
                        cookie_kill_every_time(page)

                    stabilize_before_shot(page, UI_HIDE_WAIT_MS)

                    out_path = os.path.join(out_folder, f"{stamp}_{rowtag}_{tag}.png")
                    try:
                        v.screenshot(path=out_path)
                    except Exception:
                        continue

                    if is_black_frame(out_path):
                        try:
                            os.remove(out_path)
                        except Exception:
                            pass

                    page.wait_for_timeout(250)

            except Exception:
                try:
                    page.keyboard.press("Escape")
                except Exception:
                    pass
                continue

        try:
            ctx.close()
        except Exception:
            pass

# =========================
# main
# =========================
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

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--count", type=int, default=40)
    ap.add_argument("--stamp", default="")  # ★追加（masterで統一）
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args()

    run_root = args.out
    ensure_dir(run_root)

    stamp = (args.stamp or "").strip()
    if not stamp:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    jobs = load_jobs_csv(args.jobs)
    if not jobs:
        print("[aniporn] jobs=0")
        return

    wn = min(WORKERS, 4, len(jobs))
    buckets = split_round_robin(jobs, wn)

    mp.set_start_method("spawn", force=True)
    procs = []
    print(f"[aniporn] jobs={len(jobs)} workers={wn} headless={args.headless} stamp={stamp}")
    for i in range(wn):
        p = mp.Process(target=worker, args=(i, buckets[i], run_root, args.count, args.headless, stamp), daemon=False)
        p.start()
        procs.append(p)
    for p in procs:
        p.join()

    print("[aniporn] Done.")

if __name__ == "__main__":
    main()