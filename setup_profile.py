# setup_profile.py
from __future__ import annotations

from playwright.sync_api import sync_playwright

PROFILE_DIR = r"C:\naishoku_edge_profile"

# ★新しいURLに更新
EROTEREST_ADMIN = "http://anime.eroterest.net/site_admin/"
WP_ADMIN = "https://mmmeeeccc.com/wp-admin/index.php"

NAV_TIMEOUT_MS = 90_000


def launch_ctx(p):
    return p.chromium.launch_persistent_context(
        user_data_dir=PROFILE_DIR,
        channel="msedge",
        headless=False,
        # 画面サイズは好み。ログイン操作しやすいよう広め
        viewport={"width": 1400, "height": 900},
    )


def safe_goto(page, url: str):
    page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)


def wait_user(msg: str):
    print("\n" + "=" * 55)
    print(msg)
    print("終わったら Enter")
    print("=" * 55)
    input()


def main():
    with sync_playwright() as p:
        ctx = launch_ctx(p)
        try:
            page = ctx.new_page()

            # =========================
            # ① エロタレスト管理画面
            # =========================
            safe_goto(page, EROTEREST_ADMIN)
            wait_user(
                "【エロタレスト】\n"
                "1) 必要ならログイン（ID/パス）\n"
                "2) ログイン維持されることを確認\n"
                "※ Edgeやタブは閉じないでください（このスクリプトが閉じます）"
            )

            # =========================
            # ② WordPress管理画面
            # =========================
            safe_goto(page, WP_ADMIN)
            wait_user(
                "【WordPress】\n"
                "1) 必要ならログイン\n"
                "2) wp-admin に入れた状態を確認\n"
                "3) 可能なら『ログイン状態を保存する』にチェック\n"
                "※ Edgeやタブは閉じないでください（このスクリプトが閉じます）"
            )

            print("\n[OK] ログイン作業が完了しました。プロファイルに保存されています。")

        finally:
            # ctx.close() がプロファイル保存の確実な終了点
            try:
                ctx.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()

