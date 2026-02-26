import os
import glob
import cv2
import numpy as np
from PIL import Image

# =========================
# パス
# =========================
IN_ROOT = r"C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\thumb\thumb_in"
OUT_DIR = r"C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\thumb\thumb_out"

OUT_W, OUT_H = 400, 300

# =========================
# 分類フォルダ名（確定）
# =========================
F_NONE   = "01_文字なし"
F_BOTTOM = "02_下に文字あり"
F_TOP    = "03_上に文字あり"
F_BOTH   = "04_上下に文字あり"
FOLDERS = [F_NONE, F_BOTTOM, F_TOP, F_BOTH]

# =========================
# 文字カット率（必要ならここだけ微調整）
# =========================
CUT_BOTTOM = 0.18
CUT_TOP = 0.16
CUT_TOP_BOTH = 0.14
CUT_BOTTOM_BOTH = 0.20
MIN_KEEP_H = 0.60

# =========================
# 黒縁除去（暗さ＋均一＋のっぺり）
# =========================
MAX_SCAN_RATIO = 0.45
MAX_LOOSE_CROP_RATIO = 0.18

SURE_MEAN = 22
SURE_STD  = 12
LOOSE_MEAN = 38
LOOSE_STD  = 20

EDGE_THR_SURE  = 6
EDGE_THR_LOOSE = 10

# 画像の拡張子
EXTS = ("*.png", "*.jpg", "*.jpeg", "*.webp")


# =========================
# 日本語パス対応読み込み
# =========================
def imread_unicode(path: str):
    data = np.fromfile(path, dtype=np.uint8)
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


# =========================
# 黒縁除去（cv2.absを使わない版）
# =========================
def trim_borders_texture_aware(bgr: np.ndarray):
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    # Sobel勾配（absはconvertScaleAbsで取る）
    sx = cv2.Sobel(gray, cv2.CV_16S, 1, 0, ksize=3)
    sy = cv2.Sobel(gray, cv2.CV_16S, 0, 1, ksize=3)
    sx_abs = cv2.convertScaleAbs(sx)
    sy_abs = cv2.convertScaleAbs(sy)
    grad = cv2.addWeighted(sx_abs, 0.5, sy_abs, 0.5, 0.0)

    max_x = int(w * MAX_SCAN_RATIO)
    max_y = int(h * MAX_SCAN_RATIO)

    def classify_strip(arr_gray, arr_grad) -> int:
        m = float(arr_gray.mean())
        s = float(arr_gray.std())
        e = float(arr_grad.mean())

        # 1) 暗い＆均一
        if m <= SURE_MEAN and s <= SURE_STD:
            return 2
        if m <= LOOSE_MEAN and s <= LOOSE_STD:
            return 1

        # 2) 黒くなくても“のっぺり”（エッジが少ない）
        if s <= SURE_STD and e <= EDGE_THR_SURE:
            return 2
        if s <= LOOSE_STD and e <= EDGE_THR_LOOSE:
            return 1

        return 0

    def scan_axis(get_gray, get_grad, length):
        run2 = run1 = 0
        for i in range(length):
            c = classify_strip(get_gray(i), get_grad(i))
            if c == 2:
                run2 += 1
                run1 += 1
            elif c == 1:
                run1 += 1
                run2 = 0
            else:
                break
        return run2, run1

    l2, l1 = scan_axis(lambda i: gray[:, i],       lambda i: grad[:, i],       max_x)
    r2, r1 = scan_axis(lambda i: gray[:, w-1-i],   lambda i: grad[:, w-1-i],   max_x)
    t2, t1 = scan_axis(lambda i: gray[i, :],       lambda i: grad[i, :],       max_y)
    b2, b1 = scan_axis(lambda i: gray[h-1-i, :],   lambda i: grad[h-1-i, :],   max_y)

    def choose(th2, th1, base_len):
        if th2 > 0:
            return th1
        if (th1 / float(base_len)) > MAX_LOOSE_CROP_RATIO:
            return 0
        return th1

    left   = choose(l2, l1, w)
    right  = choose(r2, r1, w)
    top    = choose(t2, t1, h)
    bottom = choose(b2, b1, h)

    x1, x2 = left, w - right
    y1, y2 = top,  h - bottom

    if x1 <= 1 and (w - x2) <= 1 and y1 <= 1 and (h - y2) <= 1:
        return bgr

    if (x2 - x1) < int(w * 0.55) or (y2 - y1) < int(h * 0.55):
        return bgr

    return bgr[y1:y2, x1:x2]


# =========================
# 文字カット（固定率）
# =========================
def crop_bottom_fixed(bgr: np.ndarray, ratio: float):
    h = bgr.shape[0]
    y2 = int(round(h * (1.0 - ratio)))
    min_h = int(h * MIN_KEEP_H)
    y2 = max(y2, min_h)
    return bgr[:y2, :]

def crop_top_fixed(bgr: np.ndarray, ratio: float):
    h = bgr.shape[0]
    y1 = int(round(h * ratio))
    max_y1 = int(h * (1.0 - MIN_KEEP_H))
    y1 = min(y1, max_y1)
    return bgr[y1:, :]

def crop_top_bottom_fixed(bgr: np.ndarray, top_ratio: float, bottom_ratio: float):
    h = bgr.shape[0]
    y1 = int(round(h * top_ratio))
    y2 = int(round(h * (1.0 - bottom_ratio)))
    min_h = int(h * MIN_KEEP_H)
    if (y2 - y1) < min_h:
        y2 = min(h, y1 + min_h)
    return bgr[y1:y2, :]


# =========================
# 最終：迫力優先（歪み許容）400×300
# =========================
def resize_squash_400x300(bgr: np.ndarray):
    return cv2.resize(bgr, (OUT_W, OUT_H), interpolation=cv2.INTER_AREA)


# =========================
# 出力名：元名 + _thumb.jpg
# =========================
def make_out_name(in_path: str):
    base = os.path.splitext(os.path.basename(in_path))[0]
    return f"{base}_thumb.jpg"


# =========================
# メイン：フォルダごと一括
# =========================
def main():
    os.makedirs(OUT_DIR, exist_ok=True)

    total = 0
    ok = 0

    for folder in FOLDERS:
        in_dir = os.path.join(IN_ROOT, folder)
        if not os.path.isdir(in_dir):
            print(f"[WARN] フォルダなし: {in_dir}")
            continue

        files = []
        for ext in EXTS:
            files.extend(glob.glob(os.path.join(in_dir, ext)))
        files = sorted(files)

        if not files:
            continue

        print(f"\n=== {folder} ({len(files)} files) ===")

        for path in files:
            total += 1

            bgr = imread_unicode(path)
            if bgr is None:
                print(f"[SKIP] 読み込み失敗: {path}")
                continue

            try:
                # 1) 黒縁除去
                bgr = trim_borders_texture_aware(bgr)

                # 2) フォルダ別：文字カット
                if folder == F_BOTTOM:
                    bgr = crop_bottom_fixed(bgr, CUT_BOTTOM)
                elif folder == F_TOP:
                    bgr = crop_top_fixed(bgr, CUT_TOP)
                elif folder == F_BOTH:
                    bgr = crop_top_bottom_fixed(bgr, CUT_TOP_BOTH, CUT_BOTTOM_BOTH)

                # 3) 迫力優先リサイズ（潰し）
                out_bgr = resize_squash_400x300(bgr)

                # 4) 保存
                out_path = os.path.join(OUT_DIR, make_out_name(path))
                rgb = cv2.cvtColor(out_bgr, cv2.COLOR_BGR2RGB)
                Image.fromarray(rgb).save(out_path, quality=92)

                ok += 1
                print(f"[OK] {os.path.basename(path)} -> {os.path.basename(out_path)}")

            except Exception as e:
                print(f"[NG] {os.path.basename(path)}  reason={e}")

    print(f"\n[DONE] {ok}/{total} files processed. Output: {OUT_DIR}")


if __name__ == "__main__":
    main()


