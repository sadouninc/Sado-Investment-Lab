"""#1536 / #1544: 760px 以下でテーマ切替ボタンが本文に重ならないことの CSS 契約。

実描画での確認（320 / 390 / 680 / 700 / 760 / 1280 × light / dark、本文の行の矩形との重なり件数）は PR に添付する。
ここでは、その結果を支える CSS の取り決めが崩れないことだけを固定する。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOOK_CSS = ROOT / ".github" / "pages" / "book.css"
DESIGN_CSS = ROOT / ".github" / "pages" / "design-system.css"
REM = 16.0


def media_block(css: str, query: str, start_at: int = 0) -> str:
    """`@media (<query>) {`（`print` は `@media print {`）の中身を波括弧の対応で切り出す。"""
    marker = f"@media {query} {{" if query == "print" else f"@media ({query}) {{"
    start = css.index(marker, start_at) + len(marker)
    depth = 1
    for i in range(start, len(css)):
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
            if depth == 0:
                return css[start:i]
    raise AssertionError(f"unterminated @media ({query})")


def rule(block: str, selector: str) -> str:
    m = re.search(r"(?m)^\s*" + re.escape(selector) + r"\s*\{([^}]*)\}", block)
    if not m:
        raise AssertionError(f"{selector} not found")
    return m.group(1)


def decl(body: str, prop: str) -> str:
    m = re.search(r"(?:^|;)\s*" + re.escape(prop) + r"\s*:\s*([^;]+)", body)
    if not m:
        raise AssertionError(f"{prop} not found in {body!r}")
    return m.group(1).strip()


def px(value: str) -> float:
    if value.endswith("rem"):
        return float(value[:-3]) * REM
    if value.endswith("px"):
        return float(value[:-2])
    if value == "0":
        return 0.0
    raise AssertionError(f"unsupported length {value!r}")


class ThemeToggleMobileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.book = BOOK_CSS.read_text(encoding="utf-8")
        cls.design = DESIGN_CSS.read_text(encoding="utf-8")
        # #1544: 共通ヘッダーがブランド行の右端を空ける幅（design-system.css の 760px 以下）にそろえる。
        cls.mobile = media_block(cls.book, "max-width: 760px")
        cls.toggle = rule(cls.mobile, ".theme-toggle")

    def test_mobile_toggle_sits_in_header_row_not_over_body(self):
        # 本文（main.book-shell）はヘッダーの下を流れる。ボタンを画面上端（ヘッダーのブランド行）に置く。
        self.assertEqual("0", decl(self.toggle, "top"))
        self.assertNotIn("108px", self.mobile)

    def test_toggle_breakpoint_matches_shared_header_reservation(self):
        # #1544: 641〜760px で従来位置（top: 78px）に残り、章ナビの下に潜っていた。
        # ボタンを動かす幅と、共通ヘッダーが場所を空ける幅を同じ 760px にする。
        self.assertIn("padding-right: 3.25rem", media_block(self.design, "max-width: 760px", self.design.index("@media (max-width: 760px) {") + 1))
        self.assertIn(".theme-toggle { top: 0; right: 10px; z-index: 16; }", self.mobile)
        # 640px 以下の共通ブロックで別の位置に上書きしない（帯域ごとに位置が割れないように）。
        self.assertNotIn(".theme-toggle", media_block(self.book, "max-width: 640px"))
        # 760px 以下の位置規則は基本の位置規則より後にある（カスケードで勝つ）。
        self.assertLess(
            self.book.index(".theme-toggle { top: 78px; font-size: 1.1rem; }"),
            self.book.index("@media (max-width: 760px) {"),
        )

    def test_mobile_toggle_is_above_sticky_header_and_below_progress(self):
        z = int(decl(self.toggle, "z-index"))
        header_z = int(decl(rule(self.design, ".codex-global-header"), "z-index"))
        progress_z = int(decl(rule(self.book, ".reading-progress"), "z-index"))
        self.assertGreater(z, header_z)
        self.assertLess(z, progress_z)

    def test_toggle_fits_in_space_reserved_by_shared_header(self):
        # design-system.css はブランド行の右端をボタン用に空けている（760px 以下）。
        narrow_header = media_block(self.design, "max-width: 760px")
        pad_inline = px(decl(rule(narrow_header, ".codex-global-header"), "padding-inline"))
        later = self.design.index("@media (max-width: 760px) {") + 1
        reserved = px(decl(rule(media_block(self.design, "max-width: 760px", later), ".codex-global-header__brand-row"), "padding-right"))
        right = px(decl(self.toggle, "right"))
        base = rule(self.book, ".theme-toggle, .back-to-top")
        width = px(decl(base, "width"))
        # #1728: 等号では文字がボタンの縁に接する。目で分かる隙間（8px 以上）を求める。
        min_gap = 8.0
        self.assertGreaterEqual(pad_inline + reserved - (right + width), min_gap)
        # 360px 以下の共通規則（right: 10px、40×40）でも 8px 以上空く。
        narrow = media_block(self.book, "max-width: 360px")
        self.assertIn("right: 10px", narrow)
        self.assertIn("width: 40px; height: 40px", narrow)
        # 360px 以下では同じセレクタの規則が2つある（right と width）。
        # decl() は最初に一致した値を返すので、後の規則（カスケードで勝つ側）が先に来るよう逆順につなぐ。
        narrow_toggle = ";".join(
            reversed(re.findall(r"(?m)^\s*\.theme-toggle, \.back-to-top\s*\{([^}]*)\}", narrow))
        )
        narrow_right = px(decl(narrow_toggle, "right"))
        narrow_width = px(decl(narrow_toggle, "width"))
        self.assertGreaterEqual(pad_inline + reserved - (narrow_right + narrow_width), min_gap)

    def test_narrow_brand_letter_spacing_lets_context_label_fit(self):
        # #1731: 360px 以下はブランド名の字間を詰めて「現在地」を全文出す（360px で最長、340px 以下はさらに 0）。
        # 実描画（代替フォント）: 360px で「現在地: 企業を理解する」、320px で「現在地: 判断する」が省略なし。結果は PR に添付する。
        def em(value: str) -> float:
            if value == "0":
                return 0.0
            self.assertTrue(value.endswith("em") and not value.endswith("rem"), value)
            return float(value[:-2])

        narrow_header = media_block(self.design, "max-width: 760px")
        base_ls = em(decl(rule(narrow_header, ".codex-global-brand"), "letter-spacing"))
        ls_360 = em(decl(rule(media_block(self.design, "max-width: 360px"), ".codex-global-brand"), "letter-spacing"))
        ls_340 = em(decl(rule(media_block(self.design, "max-width: 340px"), ".codex-global-brand"), "letter-spacing"))
        # 狭いほど詰める。ただし字間は 0 未満にしない。
        self.assertLess(ls_360, base_ls)
        self.assertLessEqual(ls_340, ls_360)
        self.assertGreaterEqual(ls_340, 0.0)
        self.assertLessEqual(ls_360, 0.015)
        self.assertEqual(0.0, ls_340)
        # #1731 Scope 追補（⭐️ミナ D-P2-1）: 本番相当フォントでも全文が入るよう、360px 以下はブランド名の字サイズも .68rem に下げる。
        # 実描画（本番相当フォント）: 360px「企業を理解する」・320px「判断する」が省略なし、ボタンとの隙間 10px。結果は PR に添付する。
        def rem(value: str) -> float:
            self.assertTrue(value.endswith("rem"), value)
            return float(value[:-3])

        base_fs = rem(decl(rule(narrow_header, ".codex-global-brand"), "font-size"))
        fs_360 = rem(decl(rule(media_block(self.design, "max-width: 360px"), ".codex-global-brand"), "font-size"))
        self.assertLess(fs_360, base_fs)
        self.assertEqual(0.68, fs_360)
        # 340px 以下では字サイズをさらに下げない（.65rem は AC 外）。
        with self.assertRaises(AssertionError):
            decl(rule(media_block(self.design, "max-width: 340px"), ".codex-global-brand"), "font-size")
        # 狭い幅の規則は 760px 以下の規則より後にある（カスケードで勝つ）。
        last_760 = self.design.rindex("@media (max-width: 760px) {")
        self.assertLess(last_760, self.design.index("@media (max-width: 360px) {"))
        self.assertLess(self.design.index("@media (max-width: 360px) {"), self.design.index("@media (max-width: 340px) {"))
        # 360px 以下の規則はブランド名の字間だけを変える（隙間・ボタン・「現在地」の max-width は触らない）。
        for query in ("max-width: 360px", "max-width: 340px"):
            block = re.sub(r"/\*.*?\*/", "", media_block(self.design, query), flags=re.DOTALL)
            self.assertNotIn("padding-right", block)
            self.assertNotIn("max-width", block)
            self.assertNotIn("theme-toggle", block)

    def test_book_css_comment_matches_reserved_width(self):
        # #1731（❤️レイ P3-2）: コメントの値を現在の予約幅にそろえる。
        self.assertNotIn("2.75rem", self.mobile)
        self.assertIn("padding-right: 3.25rem で空けている場所", self.mobile)

    def test_tap_area_is_at_least_40px(self):
        base = rule(self.book, ".theme-toggle, .back-to-top")
        self.assertGreaterEqual(px(decl(base, "width")), 40)
        self.assertGreaterEqual(px(decl(base, "height")), 40)
        narrow = media_block(self.book, "max-width: 360px")
        self.assertIn("width: 40px; height: 40px", narrow)

    def test_desktop_position_and_print_rule_are_unchanged(self):
        self.assertIn(".theme-toggle { top: 78px; font-size: 1.1rem; }", self.book)
        self.assertIn("right: 18px", rule(self.book, ".theme-toggle, .back-to-top"))
        self.assertIn(".theme-toggle, .back-to-top, .reading-progress { display: none; }", media_block(self.book, "print"))


if __name__ == "__main__":
    unittest.main()
