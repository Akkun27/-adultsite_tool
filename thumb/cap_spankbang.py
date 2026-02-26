# cap_spankbang.py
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

EDGE_ARGS = [
    "--mute-audio",
    "--autoplay-policy=no-user-gesture-required",
    "--disable-blink-features=AutomationControlled",
    "--disable-infobars",
    "--disable-features=Translate,TranslateUI",
    "--lang=ja-JP",
]

# “丁寧すぎて遅い”のを避ける：最低限の待ち
BETWEEN_SHOTS_MS = (250, 650)

# =========================
# Utils
# =========================
def ensure_dir(p: str):
    os.makedirs(p, exist_ok=True)

def sanitize(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", name)

def token_from_url(url: str) -> str:
    u = url.rstrip("/")
    m = re.search(r"spankbang\.com/([^/]+)/", u)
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

def spb_to_embed(url: str) -> str:
    u = url.rstrip("/")
    u = u.replace("/video/", "/embed/").replace("/video", "/embed")
    if not u.endswith("/"):
        u += "/"
    return u

def host_of(url: str) -> str:
    try:
        return urlparse(url).netloc.lower()
    except Exception:
        return ""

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

def spb_force_play(page):
    try:
        page.evaluate("""
        async () => {
          const v=document.querySelector('video');
          if(!v) return false;
          try{ v.muted=true; v.volume=0; }catch(e){}
          try{ const p=v.play(); if(p&&p.catch) await p.catch(()=>{}); }catch(e){}
          return true;
        }
        """)
    except Exception:
        pass

def spb_click_overlays(page):
    # 簡易：play/close/skip っぽいボタンをクリック
    try:
        page.evaluate("""
        () => {
          const texts = ["resume","continue","play","start","skip","close","×","x"];
          const sels = ["button","[role='button']",".vjs-big-play-button",".vjs-control"];
          const norm = (t)=> (t||"").toLowerCase().trim();
          let clicked = 0;
          const cand = [];
          sels.forEach(s=>document.querySelectorAll(s).forEach(el=>cand.push(el)));
          const uniq = Array.from(new Set(cand));
          for (const el of uniq) {
            try{
              const r = el.getBoundingClientRect();
              if(!r || r.width<10 || r.height<10) continue;
              const t = norm(el.innerText) || norm(el.getAttribute("aria-label")) || norm(el.value);
              const hit = texts.some(x=> t===x || t.includes(x));
              const hitClass = (el.className||"").toLowerCase().includes("play") || (el.className||"").toLowerCase().includes("close");
              if(!hit && !hitClass && !el.classList.contains("vjs-big-play-button")) continue;
              el.click(); clicked++;
            }catch(e){}
          }
          return clicked;
        }
        """)
    except Exception:
        pass

def spb_get_state(page):
    try:
        return page.evaluate("""
        () => {
          const v=document.querySelector('video');
          if(!v) return null;
          return {
            ct: Number.isFinite(v.currentTime) ? v.currentTime : null,
            dur: Number.isFinite(v.duration) ? v.duration : null,
            paused: !!v.paused,
            w: v.videoWidth||0, h: v.videoHeight||0
          };
        }
        """)
    except Exception:
        return None

def spb_wait_tick(page, timeout_ms: int, min_delta: float) -> bool:
    st = spb_get_state(page)
    if not st or st.get("ct") is None:
        return False
    t0 = float(st["ct"] or 0.0)
    t_start = time.time()
    while (time.time() - t_start) * 1000 < timeout_ms:
        spb_click_overlays(page)
        spb_force_play(page)
        time.sleep(0.25)
        st2 = spb_get_state(page)
        if st2 and st2.get("ct") is not None and float(st2["ct"] or 0.0) >= t0 + min_delta:
            return True
    return False

def spb_seek_soft(page, t: float) -> bool:
    try:
        return bool(page.evaluate("""
        ({t}) => {
          const v=document.querySelector('video');
          if(!v) return false;
          try{
            if(!v.seekable || v.seekable.length===0) return false;
            v.currentTime = t;
            return true;
          }catch(e){ return false; }
        }
        """, {"t": float(t)}))
    except Exception:
        return False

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
            tok = token_from_url(url)

            # ★時刻は master からの stamp で統一
            out_folder = os.path.join(run_root, sanitize(f"{stamp}_{rownum}_spankbang_{tok}"))
            ensure_dir(out_folder)

            # embed優先
            embed = spb_to_embed(url)

            try:
                # --- 外ドメイン誘導対策: jobごとに route で document をガード ---
                try:
                    page.unroute("**/*")
                except Exception:
                    pass

                allowed_hosts = {"spankbang.com", "jp.spankbang.com"}
                allowed_prefixes = [url.rstrip("/") + "/", embed.rstrip("/") + "/"]

                def route_handler(route, request):
                    try:
                        if request.is_navigation_request() and request.resource_type == "document":
                            ru = request.url
                            h = host_of(ru)
                            if h not in allowed_hosts:
                                return route.abort()
                            ok = any(ru.startswith(pfx) for pfx in allowed_prefixes)
                            if not ok:
                                return route.abort()
                    except Exception:
                        pass
                    return route.continue_()

                try:
                    page.route("**/*", route_handler)
                except Exception:
                    pass

                page.goto(embed, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
                page.wait_for_timeout(900)

                spb_click_overlays(page)
                spb_force_play(page)
                ok_tick = spb_wait_tick(page, timeout_ms=9000, min_delta=0.10)
                if not ok_tick:
                    # tick取れない場合でも撮れることはあるので続行
                    pass

                st = spb_get_state(page) or {}
                dur = st.get("dur") or 300.0
                dur = float(dur) if dur else 300.0

                pcts = make_pcts(count)
                vloc = page.locator("video").first
                if vloc.count() == 0:
                    continue

                import random
                for i, pct in enumerate(pcts):
                    tag = idx_to_tag(i)
                    t = max(0.8, min(dur - 0.8, dur * pct))
                    spb_seek_soft(page, t)
                    spb_force_play(page)

                    stabilize_before_shot(page, UI_HIDE_WAIT_MS)

                    # ★png名も stamp 統一
                    out_path = os.path.join(out_folder, f"{stamp}_{rownum}_{tag}.png")
                    try:
                        vloc.screenshot(path=out_path)
                    except Exception:
                        continue

                    if is_black_frame(out_path):
                        try:
                            os.remove(out_path)
                        except Exception:
                            pass

                    page.wait_for_timeout(int(random.uniform(*BETWEEN_SHOTS_MS)))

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
    ap.add_argument("--stamp", default="")  # ★追加：masterから統一スタンプを受け取る
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args()

    run_root = args.out
    ensure_dir(run_root)

    # ★stamp 未指定なら従来通り now
    stamp = (args.stamp or "").strip()
    if not stamp:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    jobs = load_jobs_csv(args.jobs)
    if not jobs:
        print("[spankbang] jobs=0")
        return

    wn = min(WORKERS, 4, len(jobs))
    buckets = split_round_robin(jobs, wn)

    mp.set_start_method("spawn", force=True)
    procs = []
    print(f"[spankbang] jobs={len(jobs)} workers={wn} headless={args.headless} stamp={stamp}")

    for i in range(wn):
        p = mp.Process(
            target=worker,
            args=(i, buckets[i], run_root, args.count, args.headless, stamp),
            daemon=False
        )
        p.start()
        procs.append(p)

    for p in procs:
        p.join()

    print("[spankbang] Done.")

if __name__ == "__main__":
    main()