from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
PAGES = ROOT / ".github" / "pages"
if str(PAGES) not in sys.path:
    sys.path.insert(0, str(PAGES))


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


navigation = load_module(PAGES / "navigation.py", "navigation_contract")
build_architecture = load_module(PAGES / "build_architecture.py", "build_architecture")


class GlobalNavigationShellTest(unittest.TestCase):
    def test_fixed_six_purpose_destinations_are_valid(self):
        payload = navigation.load_navigation(PAGES / "navigation-v1.json")
        groups = payload["navigation_groups"]
        self.assertEqual(["Home", "銘柄を探す", "企業を理解する", "判断する", "記録する", "振り返る"], [group["label_ja"] for group in groups])
        self.assertEqual(6, len(groups))
        self.assertNotIn("保有・売買", [group["label_ja"] for group in groups])
        self.assertNotIn("売買前確認", [group["label_ja"] for group in groups])
        self.assertTrue(all(group["primary_destination"].startswith("/") for group in groups))
        self.assertTrue(all(group["icon_ja"] for group in groups))

    def test_shell_uses_shared_navigation_data_and_non_color_current_semantics(self):
        shell = build_architecture.GLOBAL_NAVIGATION_SHELL
        self.assertIn("SADO INVESTMENT CODEX", shell)
        self.assertIn("site.data.navigation.navigation_groups", shell)
        self.assertIn("aria-current", shell)
        self.assertIn("data-current", shell)
        self.assertIn("現在地:", shell)
        self.assertNotIn("Investment OS", shell)

    def test_deep_link_resolution_prefers_longest_known_parent(self):
        payload = json.loads((PAGES / "navigation-v1.json").read_text(encoding="utf-8"))
        def group_for(path: str) -> str | None:
            candidates = [row for row in payload["routes"] if row["availability"] == "AVAILABLE" and row.get("route") and (path == row["route"] or (row["route"] != "/" and path.startswith(row["route"])))]
            candidates.sort(key=lambda row: len(row["route"]), reverse=True)
            return candidates[0]["primary_journey_stage"] if candidates else None
        self.assertEqual("understand", group_for("/companies/semiconductor/4063-shinetsu/"))
        self.assertEqual("record", group_for("/trade-journal/2026/08/2026-08-04/"))
        self.assertEqual("decide", group_for("/decision-cockpit/daihen/"))

    def test_breadcrumb_shell_uses_route_truth_and_fail_safe_semantics(self):
        shell = build_architecture.GLOBAL_NAVIGATION_SHELL
        self.assertIn('id="codex-global-breadcrumb"', shell)
        self.assertIn('aria-label="現在地"', shell)
        self.assertIn("matchedRoute.breadcrumb_segments_ja", shell)
        self.assertIn("matchedRoute.user_facing_label_ja", shell)
        self.assertIn("pageTitle", shell)
        self.assertIn("label: '未分類'", shell)
        self.assertIn("currentPath !== matchedRoute.route", shell)
        self.assertIn("span.setAttribute('aria-current', 'page')", shell)

    def test_shell_hides_only_page_breadcrumb_that_points_at_same_page(self):
        # #1736: 共通パンくずの最後の項目と、ページ側パンくずの最後の区切りが同じときだけ隠す。
        shell = build_architecture.GLOBAL_NAVIGATION_SHELL
        self.assertIn("document.querySelector('main .breadcrumb:not(#codex-global-breadcrumb)')", shell)
        self.assertIn("items[items.length - 1].label", shell)
        self.assertIn(".split(' / ')", shell)
        self.assertIn("const pageLastLabel = pageSegments[pageSegments.length - 1];", shell)
        self.assertIn("if (pageLastLabel !== sharedLastLabel) return;", shell)
        # ページ側に共通パンくずに無い親（例: Architecture / Themes）があれば残す。
        self.assertIn("if (!pageSegments.every((label) => sharedLabels.has(label))) return;", shell)
        self.assertIn("pageBreadcrumb.hidden = true;", shell)
        self.assertLess(shell.index("if (pageLastLabel !== sharedLastLabel) return;"), shell.index("pageBreadcrumb.hidden = true;"))
        # 判定は共通パンくずを表示した後だけ（currentPath === '/' では return 済み）。
        self.assertLess(shell.index("breadcrumb.hidden = false;"), shell.index("hideDuplicatePageBreadcrumb"))
        self.assertLess(shell.index("if (!breadcrumb || currentPath === '/') return;"), shell.index("hideDuplicatePageBreadcrumb"))
        # スクリプトは main より前にあるため、main の読み込み後に判定する。
        self.assertIn("document.addEventListener('DOMContentLoaded', hideDuplicatePageBreadcrumb, { once: true });", shell)
        # 要素は削除しない（hidden のみ）。
        self.assertNotIn("pageBreadcrumb.remove()", shell)

    def test_shell_judges_page_breadcrumb_while_loading_and_keeps_fallback(self):
        # #1744: 読み込み中は MutationObserver でページ側パンくずが読み終わった時点で判定し、
        # 1回判定したら、または DOMContentLoaded が来たら監視を止める。DOMContentLoaded の判定は保険として残す。
        shell = build_architecture.GLOBAL_NAVIGATION_SHELL
        loading_branch = shell[shell.index("if (document.readyState === 'loading') {"):shell.index("} else {\n        hideDuplicatePageBreadcrumb();")]
        self.assertIn("typeof MutationObserver === 'function'", loading_branch)
        self.assertIn("new MutationObserver(", loading_branch)
        self.assertIn("pageBreadcrumbObserver.observe(document.documentElement, { childList: true, subtree: true });", loading_branch)
        # 監視では、ページ側パンくずの後ろに次のノードが来た（中身を読み終えた）ときだけ判定する。
        self.assertIn("if (!pageBreadcrumb || !pageBreadcrumb.nextSibling) return;", loading_branch)
        self.assertIn("document.querySelector('main .breadcrumb:not(#codex-global-breadcrumb)')", loading_branch)
        # 判定の前に監視を止める（1回だけ）。
        self.assertLess(
            loading_branch.index("pageBreadcrumbObserver.disconnect();\n            hideDuplicatePageBreadcrumb();"),
            loading_branch.index("pageBreadcrumbObserver.observe("),
        )
        self.assertIn("document.addEventListener('DOMContentLoaded', () => pageBreadcrumbObserver.disconnect(), { once: true });", loading_branch)
        # 保険の DOMContentLoaded 判定は残る（MutationObserver が無い環境でも動く）。
        self.assertIn("document.addEventListener('DOMContentLoaded', hideDuplicatePageBreadcrumb, { once: true });", loading_branch)
        self.assertLess(
            loading_branch.index("if (typeof MutationObserver === 'function') {"),
            loading_branch.index("document.addEventListener('DOMContentLoaded', hideDuplicatePageBreadcrumb, { once: true });"),
        )
        # 判定の中身（隠す条件）は監視側で重複させない。
        self.assertNotIn("pageBreadcrumb.hidden", loading_branch)
        # 読み込み済みのときは今どおりすぐ判定する。
        self.assertIn("} else {\n        hideDuplicatePageBreadcrumb();\n      }", shell)

    def test_cockpit_has_explicit_japanese_breadcrumb_segments(self):
        payload = navigation.load_navigation(PAGES / "navigation-v1.json")
        cockpit = next(row for row in payload["routes"] if row.get("route") == "/decision-cockpit/daihen/")
        self.assertEqual(["投資判断コックピット", "ダイヘン"], cockpit["breadcrumb_segments_ja"])
        self.assertEqual("decide", cockpit["primary_journey_stage"])

    def test_mobile_accessibility_contract_uses_existing_shell(self):
        css = (PAGES / "design-system.css").read_text(encoding="utf-8")
        self.assertIn(".codex-global-nav", css)
        self.assertIn("overflow-x: auto", css)
        self.assertIn("scroll-snap-type: inline proximity", css)
        self.assertIn("mask-image: linear-gradient", css)
        self.assertIn(".codex-nav-item:focus-visible", css)
        self.assertIn(".codex-global-breadcrumb a:focus-visible", css)
        self.assertIn('.codex-global-breadcrumb [aria-current="page"]', css)
        self.assertIn("overflow-wrap: anywhere", css)
        self.assertIn("max-height: 3.1em", css)
        self.assertIn("@media (max-width: 760px)", css)
        self.assertIn("@media (max-width: 640px)", css)

    def test_publish_navigation_shell_is_idempotent(self):
        legacy = """<head>\n  <link rel=\"stylesheet\" href=\"{{ '/assets/book.css' | relative_url }}\">\n</head>\n<body>\n  <header class=\"site-header\">\n    <a>old</a>\n  </header>\n</body>\n"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site_root = root / "site-src"
            layout = site_root / "_layouts" / "site.html"
            layout.parent.mkdir(parents=True, exist_ok=True)
            layout.write_text(legacy, encoding="utf-8")
            navigation_source = root / "navigation-v1.json"
            navigation_source.write_text((PAGES / "navigation-v1.json").read_text(encoding="utf-8"), encoding="utf-8")
            old_root, old_layout, old_nav = build_architecture.SITE_ROOT, build_architecture.SITE_LAYOUT, build_architecture.NAVIGATION_SOURCE
            try:
                build_architecture.SITE_ROOT, build_architecture.SITE_LAYOUT, build_architecture.NAVIGATION_SOURCE = site_root, layout, navigation_source
                build_architecture.publish_navigation_shell()
                first = layout.read_text(encoding="utf-8")
                build_architecture.publish_navigation_shell()
                second = layout.read_text(encoding="utf-8")
            finally:
                build_architecture.SITE_ROOT, build_architecture.SITE_LAYOUT, build_architecture.NAVIGATION_SOURCE = old_root, old_layout, old_nav
            self.assertEqual(first, second)
            self.assertEqual(1, first.count('class="codex-global-header"'))
            self.assertEqual(1, first.count('id="codex-global-breadcrumb"'))
            self.assertEqual(1, first.count("/assets/design-system.css"))
            self.assertTrue((site_root / "_data" / "navigation.json").is_file())


if __name__ == "__main__":
    unittest.main()
