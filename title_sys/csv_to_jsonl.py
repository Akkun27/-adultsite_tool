import csv, json, os

IN_CSV  = r"C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\title_sys\my_titles.csv"
OUT_JSONL = r"C:\Users\akkun\OneDrive\デスクトップ\naishoku_tool\title_sys\train.jsonl"

def pick_title_field(row: dict) -> str:
    # ありがちな列名を優先して探す（なければ先頭列）
    for k in ["title", "Title", "タイトル", "post_title", "postTitle"]:
        if k in row and row[k].strip():
            return row[k].strip()
    # fallback: 先頭の値
    for v in row.values():
        v = (v or "").strip()
        if v:
            return v
    return ""

def main():
    if not os.path.exists(IN_CSV):
        raise FileNotFoundError(f"CSVが見つかりません: {IN_CSV}")

    n_in, n_out, n_skip = 0, 0, 0
    seen = set()

    with open(IN_CSV, "r", encoding="utf-8-sig", newline="") as f, \
         open(OUT_JSONL, "w", encoding="utf-8") as w:
        reader = csv.DictReader(f)
        for row in reader:
            n_in += 1
            t = pick_title_field(row)
            if not t:
                n_skip += 1
                continue

            # ざっくり重複除去（完全一致）
            if t in seen:
                n_skip += 1
                continue
            seen.add(t)

            # 学習は「タイトル文そのもの」を学ばせる（文体学習）
            w.write(json.dumps({"text": t}, ensure_ascii=False) + "\n")
            n_out += 1

    print(f"IN={n_in} OUT={n_out} SKIP={n_skip}")
    print("Wrote:", OUT_JSONL)

if __name__ == "__main__":
    main()
