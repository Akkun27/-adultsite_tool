# cap_youjizz.py
import os
import re
import csv
import time
import argparse
import multiprocessing as mp
from datetime import datetime
from urllib.parse import urlparse

from PIL import Image, ImageStat, ImageChops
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
UI_HIDE_WAIT_MS = 220
BLACK_MEAN_THRESH = 8.0

# YouJizz spinner待ち：短く（要望どおり3秒）
SPINNER_WAIT_MAX_SEC = 3.0
SPINNER_STABLE_EXTRA_MS = 180

# tick確認（軽め）
TICK_TIMEOUT_MS = 4500
TICK_MIN_DELTA = 0.10

EDGE_ARGS = [
    "--mute-audio",
    "--autoplay-policy=no-user-gesture-required",
    "--disable-blink-features=AutomationControlled",
    "--disable-infobars",
    "--disable-features=Translate,TranslateUI",
    "--lang=ja-JP",
]

# フレーム更新検証（再生バーだけ動く問題の対策）
FRAME_CHECK_ENABLE = True
FRAME_CHECK_ROUNDS = 2          # 2回確認（軽い）
FRAME_CHECK_WAIT_MS = 320       # 0.32秒待って差分を見る
FRAME_DIFF_MEAN_THRESH = 1.2    # これ以下だと「更新してない」扱い（小さすぎると誤判定増える）

# =========================
# Utils
# =========================
def ensure_dir(p: str):
    os.makedirs(p, exist_ok=True)

def sanitize(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", name)

def token_from_url(url: str) -> str:
    u = url.rstrip("/")
    m = re.search(r"/videos/([^/?#]+)", u)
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
    # video中央クリック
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

def press_space(page):
    # YouJizzはスペースで再生開始が効くことがある
    try:
        page.keyboard.press("Space")
        return True
    except Exception:
        return False

def force_play_js(page):
    try:
        page.evaluate("""
        async () => {
          const v=document.querySelector('video');
          if(!v) return false;
          try{ v.muted=true; v.volume=0; }catch(e){}
          try{
            const p=v.play && v.play();
            if(p && p.catch) await p.catch(()=>{});
          }catch(e){}
          return true;
        }
        """)
    except Exception:
        pass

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
        # YouJizz優先順：Space → click → JS play
        press_space(page)
        click_play(page)
        force_play_js(page)
        page.wait_for_timeout(250)
        st2 = get_video_state(page)
        if st2 and float(st2["ct"] or 0.0) >= t0 + min_delta:
            return True
    return False

def wait_spinner_gone(page, max_sec: float) -> bool:
    js = r"""
    () => {
      const isVisible = (el) => {
        if (!el) return false;
        const r = el.getBoundingClientRect();
        if (!r || r.width < 12 || r.height < 12) return false;
        if (r.bottom < 0 || r.top > innerHeight) return false;
        const st = getComputedStyle(el);
        if (st.display === 'none' || st.visibility === 'hidden' || Number(st.opacity) === 0) return false;
        return true;
      };
      const candSel = [
        '[class*="spinner"]','[class*="loading"]','[class*="loader"]','[id*="spinner"]',
        '.spinner','.loading','.loader',
        'svg[class*="spin"]','svg[class*="spinner"]',
        '[aria-label*="loading"]','[role="progressbar"]'
      ];
      const cands = [];
      candSel.forEach(sel => document.querySelectorAll(sel).forEach(el => cands.push(el)));

      const cx = innerWidth / 2;
      const cy = innerHeight / 2;
      for (const el of cands) {
        if (!isVisible(el)) continue;
        const r = el.getBoundingClientRect();
        const mx = r.x + r.width/2;
        const my = r.y + r.height/2;
        const dist = Math.hypot(mx - cx, my - cy);
        if (dist < Math.min(innerWidth, innerHeight) * 0.25) {
          return {has: true};
        }
      }
      // big overlay
      const overlays = document.querySelectorAll('[class*="overlay"],[class*="modal"],[class*="backdrop"]');
      for (const el of overlays) {
        if (!isVisible(el)) continue;
        const r = el.getBoundingClientRect();
        if (r.width > innerWidth*0.6 && r.height > innerHeight*0.6) {
          return {has: true};
        }
      }
      return {has:false};
    }
    """
    t0 = time.time()
    while time.time() - t0 < max_sec:
        try:
            res = page.evaluate(js)
            if res and not res.get("has"):
                page.wait_for_timeout(SPINNER_STABLE_EXTRA_MS)
                return True
        except Exception:
            pass
        page.wait_for_timeout(220)
    return False

def accept_cookies_once(page):
    sels = [
        "button:has-text('Accept')",
        "button:has-text('I agree')",
        "button:has-text('OK')",
        "text=/accept/i",
        "text=/agree/i",
        "text=/got it/i",
        "button[aria-label*='accept']",
    ]
    for sel in sels:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0:
                loc.click(timeout=800)
                page.wait_for_timeout(250)
                return
        except Exception:
            pass

def frame_updated(page, vloc) -> bool:
    """
    videoのスクショを小さくして差分を見る
    （再生バーだけ動いて映像が止まる事故を弾く）
    """
    if not FRAME_CHECK_ENABLE:
        return True
    try:
        b1 = vloc.screenshot()
        page.wait_for_timeout(FRAME_CHECK_WAIT_MS)
        b2 = vloc.screenshot()
        i1 = Image.open(io_bytes(b1)).convert("L").resize((160, 90))
        i2 = Image.open(io_bytes(b2)).convert("L").resize((160, 90))
        diff = ImageChops.difference(i1, i2)
        mean = ImageStat.Stat(diff).mean[0]
        return mean >= FRAME_DIFF_MEAN_THRESH
    except Exception:
        # 判定不能は「更新してる扱い」にして撮りは継続
        return True

def io_bytes(b: bytes):
    # PILのopen用
    import io
    return io.BytesIO(b)

def try_make_playing(page):
    # YouJizzはSpaceが効くパターンがある
    press_space(page)
    click_play(page)
    force_play_js(page)

# =========================
# Worker
# =========================
def split_round_robin(items, k):
    buckets = [[] for _ in range(k)]
    for i, it in enumerate(items):
        buckets[i % k].append(it)
    return buckets

def worker(worker_idx: int, jobs: list[dict], run_root: str, count: int, headless: bool, run_stamp: str):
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

        pcts = make_pcts(count)

        for job in jobs:
            url = job["url"]
            rownum = int(job["rownum"])
            tok = token_from_url(url)

            # ★ stampはmasterから渡された共通値を使う
            stamp = run_stamp

            # ★ row順に並ぶよう rownum はゼロ埋め固定（見た目が整う）
            rowtag = f"{rownum:05d}"

            out_folder = os.path.join(run_root, sanitize(f"{stamp}_{rowtag}_youjizz_{tok}"))
            ensure_dir(out_folder)

            try:
                page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
                page.wait_for_timeout(650)

                accept_cookies_once(page)

                v = page.locator("video").first
                if v.count() == 0:
                    page.wait_for_timeout(1100)
                    v = page.locator("video").first
                if v.count() == 0:
                    continue

                # 再生開始を強めに
                try_make_playing(page)
                wait_tick(page, TICK_TIMEOUT_MS, TICK_MIN_DELTA)

                st = get_video_state(page) or {}
                dur = st.get("dur") or 300.0
                dur = float(dur) if dur else 300.0

                for i, pct in enumerate(pcts):
                    tag = idx_to_tag(i)
                    t = max(0.8, min(dur - 0.8, dur * pct))

                    # seek（失敗しても撮りは続行）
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

                    # まず spinner を短く待つ（3秒）
                    wait_spinner_gone(page, SPINNER_WAIT_MAX_SEC)

                    # ここで「映像更新」を確認。止まってたら再生を起こして再確認
                    for _ in range(FRAME_CHECK_ROUNDS):
                        stabilize_before_shot(page, UI_HIDE_WAIT_MS)
                        if frame_updated(page, v):
                            break
                        # 更新してない → 再生を起こす（Space優先）
                        try_make_playing(page)
                        page.wait_for_timeout(180)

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

                    page.wait_for_timeout(220)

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
    ap.add_argument("--stamp", default="")          # ★ masterから受け取る共通stamp
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args()

    run_root = args.out
    ensure_dir(run_root)

    jobs = load_jobs_csv(args.jobs)
    if not jobs:
        print("[youjizz] jobs=0")
        return

    # stampが指定されなければ今まで通り
    run_stamp = args.stamp.strip() or datetime.now().strftime("%Y%m%d_%H%M%S")

    wn = min(WORKERS, 4, len(jobs))
    buckets = split_round_robin(jobs, wn)

    mp.set_start_method("spawn", force=True)
    procs = []
    print(f"[youjizz] jobs={len(jobs)} workers={wn} headless={args.headless} stamp={run_stamp}")
    for i in range(wn):
        p = mp.Process(target=worker, args=(i, buckets[i], run_root, args.count, args.headless, run_stamp), daemon=False)
        p.start()
        procs.append(p)
    for p in procs:
        p.join()

    print("[youjizz] Done.")

if __name__ == "__main__":
    main()