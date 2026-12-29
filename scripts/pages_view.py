"""公開 Pages を、github.io に届かない環境でも本番どおりに見るための道具（#1867）。

本番の公開と同じ中身の写しが `pages-previews` ブランチにある:
- `production/` … 本番に配備された最新のサイト
- `pr-<番号>/` … 各 PR の Preview

この道具は、写しを取り出して `/Sado-Investment-Lab/` の下に置き、ローカルで配信する
（本番と同じパスなので、CSS・画像・リンクがそのまま効く）。必要なら、
スマホ幅のスクリーンショットと本文のテキストも保存する。

使い方:
    python3 scripts/pages_view.py                         # production を取り出して配信（Ctrl+C で終了）
    python3 scripts/pages_view.py --pr 1867               # PR #1867 の Preview
    python3 scripts/pages_view.py --shot /decision-cockpit/daihen/ /companies/
                                                          # 配信せず、スクショと本文を保存して終わる
    python3 scripts/pages_view.py --text /                # 本文テキストだけ（ブラウザ不要）

スクリーンショットには Playwright と Chrome/Chromium が要る。なければ --text を使う。
"""

from __future__ import annotations

import argparse
import functools
import html
import http.server
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

BASE = "Sado-Investment-Lab"
BRANCH = "pages-previews"


def base_for(namespace: str) -> str:
    """配信するときの先頭の道。本番は /Sado-Investment-Lab/、PR の写しは作るときの baseurl に合わせる。"""
    if namespace == "production":
        return BASE
    return f"sadouninc/{BASE}/{BRANCH}/{namespace}"


def root_url(port: int, base: str) -> str:
    """配信の先頭ページの URL（http://127.0.0.1:<port>/<base>/）。URL の形はここだけで決める。"""
    return f"http://127.0.0.1:{port}/{base}/"


def page_url(port: int, base: str, route: str) -> str:
    """route（例 / や /companies/）のページの URL。先頭は root_url に揃える。"""
    r = route.strip("/")
    return root_url(port, base) + (f"{r}/" if r else "")


def route_name(route: str) -> str:
    """route から出力ファイル名（拡張子なし）を作る。/ と空は home、/a/b/ は a_b。名前の作り方はここだけで決める。"""
    return route.strip("/").replace("/", "_") or "home"


def serve_url(port: int, namespace: str) -> str:
    """配信だけのときに案内する URL。取り出した先の道（base_for）に合わせる。"""
    return root_url(port, base_for(namespace))


def extract(namespace: str, dest: Path) -> Path:
    """pages-previews/<namespace> を dest/<base_for(namespace)> に取り出す。"""
    subprocess.run(
        ["git", "fetch", "-q", "--depth=1", "origin", f"+refs/heads/{BRANCH}:refs/remotes/origin/{BRANCH}"],
        check=True,
    )
    tmp = dest / "_x"
    tmp.mkdir(parents=True, exist_ok=True)
    arc = subprocess.run(["git", "archive", f"origin/{BRANCH}", namespace], check=True, capture_output=True)
    subprocess.run(["tar", "-x", "-C", str(tmp)], input=arc.stdout, check=True)
    root = dest / base_for(namespace)
    if root.exists():
        shutil.rmtree(root)
    root.parent.mkdir(parents=True, exist_ok=True)
    (tmp / namespace).rename(root)
    shutil.rmtree(tmp)
    return root


def page_text(root: Path, route: str) -> str:
    """ページの本文テキスト（script・style を除く）。"""
    f = root / route.strip("/") / "index.html" if route.strip("/") else root / "index.html"
    t = f.read_text(encoding="utf-8", errors="ignore")
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", t, flags=re.S)
    t = re.sub(r"<br\s*/?>|</(p|div|li|h\d|tr)>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return "\n".join(line.strip() for line in t.splitlines() if line.strip())


def serve(top: Path, port: int) -> http.server.ThreadingHTTPServer:
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(top))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def find_chrome() -> str | None:
    for c in ("google-chrome", "chromium", "chromium-browser"):
        p = shutil.which(c)
        if p:
            return p
    return None


def screenshots(port: int, routes: list[str], outdir: Path, width: int, full: bool, base: str = BASE) -> None:
    from playwright.sync_api import sync_playwright  # 遅延 import（なければ ImportError）

    exe = find_chrome()
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=exe, args=["--no-sandbox"]) if exe else p.chromium.launch()
        pg = b.new_page(viewport={"width": width, "height": 844})
        for r in routes:
            url = page_url(port, base, r)
            pg.goto(url, wait_until="load", timeout=30000)
            name = route_name(r)
            out = outdir / f"{name}.png"
            pg.screenshot(path=str(out), full_page=full)
            print(f"screenshot: {out}")
        b.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="公開 Pages の写しを本番どおりに見る")
    ap.add_argument("--pr", type=int, help="PR 番号（省略時は production）")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--dir", help="取り出し先（省略時は一時ディレクトリ）")
    ap.add_argument("--shot", nargs="*", metavar="ROUTE", help="スクショを撮るページ（例 / /companies/）")
    ap.add_argument("--full", action="store_true", help="ページ全体を撮る（既定は最初の画面）")
    ap.add_argument("--width", type=int, default=390, help="画面の幅（既定はスマホ幅 390）")
    ap.add_argument("--text", nargs="*", metavar="ROUTE", help="本文テキストを書き出すページ")
    ap.add_argument("--out", default="pages-view-out", help="スクショ・テキストの保存先")
    a = ap.parse_args(argv)

    ns = f"pr-{a.pr}" if a.pr else "production"
    top = Path(a.dir) if a.dir else Path(tempfile.mkdtemp(prefix="pages-view-"))
    root = extract(ns, top)
    print(f"取り出し: origin/{BRANCH}:{ns} → {root}")
    out = Path(a.out)

    if a.text is not None:
        out.mkdir(parents=True, exist_ok=True)
        for r in a.text or ["/"]:
            name = route_name(r)
            (out / f"{name}.txt").write_text(page_text(root, r), encoding="utf-8")
            print(f"text: {out / (name + '.txt')}")

    if a.shot is not None:
        out.mkdir(parents=True, exist_ok=True)
        srv = serve(top, a.port)
        try:
            screenshots(a.port, a.shot or ["/"], out, a.width, a.full, base_for(ns))
        except ImportError:
            print("Playwright がないのでスクリーンショットは撮れません。--text を使ってください。", file=sys.stderr)
            return 2
        finally:
            srv.shutdown()

    if a.text is None and a.shot is None:
        serve(top, a.port)
        print(f"配信中: {serve_url(a.port, ns)}  （Ctrl+C で終了）")
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
