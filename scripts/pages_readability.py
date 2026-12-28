"""公開 Pages の読みやすさチェック（#1867「Pages は読み物、研究記録は根拠」）。

生成済みのサイト（`_site` や `pages-previews` の写し）の各ページの本文から、
👑Owner が読む主役の欄に出てほしくないものを数える:

- status    … 状態コード（PARTIAL・STALE・UNKNOWN・NOT_RUN など）
- internal  … 内部 ID（`company-research:6622:…` のような形）や `xxx_not_supplied` のような機械の言葉
- negation  … 否定・言い訳の文（「〜ではありません」「〜しません。」「分かりません」など）
- section   … 「第N節」の参照

基準値（baseline）より**数が増えたページ**があれば失敗にする（減らす分には通す）。
status と negation は、データで毎日変わるページの揺れを見込んで、基準値の10%か3の大きい方まで増えてもよい。
internal と section は1つでも増えたら失敗。
基準値にない新しいページは、internal と section は 0、status と negation は各3まで。

使い方:
    python3 scripts/pages_readability.py check _site            # 基準値と比べる（増えたら exit 1）
    python3 scripts/pages_readability.py report _site           # 数の多い順に一覧
    python3 scripts/pages_readability.py update _site           # 基準値を今の数で書き直す（減らした PR で使う）
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

BASELINE = Path("data/quality/pages-readability-baseline.json")
CATEGORIES = ("status", "internal", "negation", "section")
TOLERANT = ("status", "negation")
NEW_PAGE_ALLOWANCE = {"status": 3, "internal": 0, "negation": 3, "section": 0}
LABELS = {"status": "状態コード", "internal": "内部ID", "negation": "否定・言い訳", "section": "節番号"}

PATTERNS = {
    "status": re.compile(r"\b(PARTIAL|STALE|UNKNOWN|NOT_RUN|UNDETERMINED|INTACT|UNCHANGED|NARROWED|PROVENANCE_REQUIRED)\b"),
    "internal": re.compile(r"\b[a-z][a-z-]+:\d{3,4}[A-Z]?:[\w:.\-]+|\b[a-z]+(?:_[a-z]+)*_not_[a-z_]+\b"),
    "negation": re.compile(r"ではありません|意味ではありません|しません。|分かりません|わかりません|作りません|断定しません|扱いません"),
    "section": re.compile(r"第\s*\d+\s*節"),
}


def page_text(path: Path) -> str:
    t = path.read_text(encoding="utf-8", errors="ignore")
    t = re.sub(r"<(script|style|template)[^>]*>.*?</\1>", " ", t, flags=re.S | re.I)
    t = re.sub(r"<!--.*?-->", " ", t, flags=re.S)
    return html.unescape(re.sub(r"<[^>]+>", " ", t))


def count_text(text: str) -> dict[str, int]:
    return {k: len(p.findall(text)) for k, p in PATTERNS.items()}


def scan(site: Path) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for f in sorted(site.rglob("index.html")):
        route = "/" + str(f.parent.relative_to(site)).replace("\\", "/").strip(".") + "/"
        route = re.sub(r"/+", "/", route)
        c = count_text(page_text(f))
        if any(c.values()):
            out[route] = c
    return out


def compare(current: dict, baseline: dict) -> list[tuple[str, str, int, int]]:
    """(route, category, baseline, current) — 基準より増えたものだけ。"""
    bad = []
    for route, c in current.items():
        base = baseline.get(route)
        for k in CATEGORIES:
            if base is None:
                limit = NEW_PAGE_ALLOWANCE[k]
            elif k in TOLERANT:
                limit = base.get(k, 0) + max(3, base.get(k, 0) // 10)
            else:
                limit = base.get(k, 0)
            if c.get(k, 0) > limit:
                bad.append((route, k, limit, c.get(k, 0)))
    return bad


def total(c: dict) -> int:
    return sum(c.get(k, 0) for k in CATEGORIES)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mode", choices=["check", "report", "update"])
    ap.add_argument("site", help="生成済みサイトのディレクトリ（_site など）")
    ap.add_argument("--baseline", default=str(BASELINE))
    a = ap.parse_args(argv)
    site, bpath = Path(a.site), Path(a.baseline)
    cur = scan(site)

    if a.mode == "update":
        bpath.parent.mkdir(parents=True, exist_ok=True)
        data = {"schema": "pages-readability-baseline-v1", "note": "#1867。数は減らす一方にする（check で増加を失敗にする）。", "pages": cur}
        bpath.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"基準値を更新: {bpath}（{len(cur)}ページ、合計 {sum(total(c) for c in cur.values())}）")
        return 0

    if a.mode == "report":
        rows = sorted(cur.items(), key=lambda kv: -total(kv[1]))
        print(f"該当 {len(rows)}ページ、合計 {sum(total(c) for _, c in rows)}")
        print("| ページ | 合計 | " + " | ".join(LABELS[k] for k in CATEGORIES) + " |")
        print("|---|---|" + "---|" * len(CATEGORIES))
        for r, c in rows[:40]:
            print(f"| {r} | {total(c)} | " + " | ".join(str(c.get(k, 0)) for k in CATEGORIES) + " |")
        return 0

    baseline = json.loads(bpath.read_text(encoding="utf-8"))["pages"] if bpath.exists() else {}
    bad = compare(cur, baseline)
    now_total = sum(total(c) for c in cur.values())
    base_total = sum(total(c) for c in baseline.values())
    print(f"読みやすさチェック: 合計 {now_total}（基準 {base_total}）")
    if bad:
        print("基準より増えた箇所（Pages は読み物。#1867 の原則を参照）:")
        for route, k, lim, n in bad:
            print(f"  {route}  {LABELS[k]}: {lim} → {n}")
        print("直し方: 状態コード・内部ID・否定や言い訳の文・節番号の参照を主役の欄から外し、必要なら折りたたみの「データの状態」へ。")
        return 1
    if now_total < base_total:
        print(f"基準より {base_total - now_total} 減った。`python3 scripts/pages_readability.py update <site>` で基準値を下げて、同じ PR に入れてよい。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
