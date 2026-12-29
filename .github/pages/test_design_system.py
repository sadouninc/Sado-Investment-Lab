from __future__ import annotations

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CSS = ROOT / ".github" / "pages" / "design-system.css"
FIXTURE = ROOT / "06_Research" / "Architecture" / "Design_System_Fixture.md"
BUILDER = ROOT / ".github" / "pages" / "build_architecture.py"


WCAG_AA_NORMAL_TEXT = 4.5
STATUS_STATES = ("normal", "supportive", "challenging", "critical", "stale", "unavailable", "unknown")
INTERACTION_STATES = ("", ":hover", ":focus", ":focus-visible", ":active")
LIGHT_ROOT = ":root"
DARK_ROOT = ':root[data-theme="dark"]'


def _css_rules(css: str) -> list[tuple[str, dict[str, str]]]:
    """Return (selector, declarations) for every innermost rule, in source order (incl. inside @media)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules = []
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        selector = " ".join(match.group(1).split())
        declarations = {}
        for item in match.group(2).split(";"):
            if ":" in item:
                name, value = item.split(":", 1)
                declarations[name.strip()] = value.strip()
        rules.append((selector, declarations))
    return rules


def _tokens(rules, theme: str) -> dict[str, str]:
    tokens = {}
    roots = (LIGHT_ROOT,) if theme == "light" else (LIGHT_ROOT, DARK_ROOT)
    for root in roots:
        for selector, declarations in rules:
            if selector == root:
                tokens.update({k: v for k, v in declarations.items() if k.startswith("--")})
    return tokens


def _resolve(value: str, tokens: dict[str, str]) -> str:
    for _ in range(10):
        match = re.fullmatch(r"var\((--[\w-]+)\)", value.strip())
        if not match:
            break
        if match.group(1) not in tokens:
            raise AssertionError(f"unresolved CSS variable: {match.group(1)!r}")
        value = tokens[match.group(1)]
    value = value.strip().lower()
    if value in ("#fff", "white"):
        return "#ffffff"
    if re.fullmatch(r"#[0-9a-f]{3}", value):
        return "#" + "".join(ch * 2 for ch in value[1:])
    if not re.fullmatch(r"#[0-9a-f]{6}", value):
        raise AssertionError(f"unsupported color value for contrast check: {value!r}")
    return value


def _luminance(hex_color: str) -> float:
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _specificity(selector: str) -> tuple[int, int]:
    classes = len(re.findall(r"\.[\w-]+|\[[^\]]+\]|:(?!:)[\w-]+", selector))
    elements = len(re.findall(r"(?:^|[\s>+~])[a-z][\w-]*", selector))
    return classes, elements


def _primary_action_colors(rules, theme: str, state: str) -> tuple[str, str]:
    """Cascade color/background for a.codex-action.codex-action--primary in the given theme and pseudo state."""
    tokens = _tokens(rules, theme)
    winners: dict[str, tuple[tuple[int, int], int, str]] = {}
    for order, (selector_list, declarations) in enumerate(rules):
        for selector in selector_list.split(","):
            selector = selector.strip()
            if not re.search(r"\.codex-action(?:--primary)?(?![\w-])", selector):
                continue
            if re.search(r"\.codex-action--(?!primary)[\w-]+", selector):
                continue
            if 'data-theme="dark"' in selector and theme != "dark":
                continue
            if 'data-theme="light"' in selector and theme != "light":
                continue
            target = re.split(r"\s+|>", selector)[-1]
            pseudos = set(re.findall(r":(?!:)[\w-]+", target))
            if pseudos - ({state} if state else set()):
                continue
            for prop in ("color", "background", "background-color"):
                if prop in declarations:
                    key = "background" if prop.startswith("background") else "color"
                    rank = (_specificity(selector), order, declarations[prop])
                    if key not in winners or rank[:2] >= winners[key][:2]:
                        winners[key] = rank
    for key in ("color", "background"):
        if key not in winners:
            raise AssertionError(f"no {key} rule matched .codex-action--primary ({theme}, {state or 'default'})")
    return _resolve(winners["color"][2], tokens), _resolve(winners["background"][2], tokens)


class DesignSystemContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.css = CSS.read_text(encoding="utf-8")
        cls.fixture = FIXTURE.read_text(encoding="utf-8")
        cls.builder = BUILDER.read_text(encoding="utf-8")

    def test_required_semantic_tokens_exist(self):
        for token in (
            "--codex-surface-canvas",
            "--codex-surface-panel",
            "--codex-text-primary",
            "--codex-text-muted",
            "--codex-border-subtle",
            "--codex-border-emphasis",
            "--codex-accent-primary",
            "--codex-accent-brass",
            "--codex-state-supportive",
            "--codex-state-challenging",
            "--codex-state-critical",
            "--codex-state-stale",
            "--codex-state-unavailable",
            "--codex-state-unknown",
        ):
            self.assertIn(token, self.css)

    def test_scenario_namespace_is_separate_from_system_state(self):
        for token in (
            "--codex-scenario-bear",
            "--codex-scenario-base",
            "--codex-scenario-bull",
        ):
            self.assertIn(token, self.css)
        self.assertNotIn("--codex-state-bull", self.css)
        self.assertNotIn("--codex-state-bear", self.css)

    def test_required_primitives_exist(self):
        for primitive in (
            ".codex-page-shell",
            ".codex-page-header",
            ".codex-summary-card",
            ".codex-kpi",
            ".codex-delta",
            ".codex-status-chip",
            ".codex-alert",
            ".codex-action",
            ".codex-scenario-card",
            ".codex-evidence",
            ".codex-disclosure",
            ".codex-instrument-icon",
        ):
            self.assertIn(primitive, self.css)

    def test_status_fixture_uses_human_readable_japanese_labels(self):
        for label in ("通常", "追い風", "要確認", "重要警告", "更新が古い", "現在取得できません", "まだ判断できません"):
            self.assertIn(label, self.fixture)
        for state in ("normal", "supportive", "challenging", "critical", "stale", "unavailable", "unknown"):
            self.assertIn(f'data-state="{state}"', self.fixture)

    def test_fixture_covers_scenarios_delta_and_evidence(self):
        for scenario in ("bear", "base", "bull"):
            self.assertIn(f'data-scenario="{scenario}"', self.fixture)
        self.assertIn("前回 11,500円", self.fixture)
        self.assertIn("現在 12,480円", self.fixture)
        self.assertIn("根拠を詳しく見る", self.fixture)
        self.assertIn("Canonical mutationなし", self.fixture)

    def test_asset_is_published_by_architecture_builder(self):
        self.assertIn('PAGES / "design-system.css"', self.builder)
        self.assertIn('SITE_ROOT / "assets" / "design-system.css"', self.builder)
        self.assertIn("shutil.copy2(DESIGN_SYSTEM_CSS, destination)", self.builder)
        self.assertIn("'/assets/design-system.css' | relative_url", self.fixture)

    def test_mobile_and_focus_contracts_are_present(self):
        self.assertIn("@media (max-width: 640px)", self.css)
        self.assertIn(":focus-visible", self.css)
        self.assertIn("prefers-reduced-motion", self.css)

    def test_primary_action_text_meets_wcag_aa_in_both_themes_and_states(self):
        """#1187: dark accent is light green; white text was 2.92. Every state must stay >= 4.5."""
        rules = _css_rules(self.css)
        for theme in ("light", "dark"):
            for state in INTERACTION_STATES:
                with self.subTest(theme=theme, state=state or "default"):
                    color, background = _primary_action_colors(rules, theme, state)
                    self.assertGreaterEqual(contrast_ratio(color, background), WCAG_AA_NORMAL_TEXT)

    def test_dark_primary_action_uses_canvas_text(self):
        self.assertIn(':root[data-theme="dark"] .codex-action--primary { color: var(--codex-surface-canvas); }', self.css)
        color, _ = _primary_action_colors(_css_rules(self.css), "dark", "")
        self.assertEqual(color, _resolve("var(--codex-surface-canvas)", _tokens(_css_rules(self.css), "dark")))

    def test_status_chip_text_meets_wcag_aa_on_canvas_and_panel(self):
        """#1187: status chip text color is the state token; it must read on both surfaces in both themes."""
        rules = _css_rules(self.css)
        chip_colors = {}
        for selector, declarations in rules:
            match = re.fullmatch(r'\.codex-status-chip\[data-state="(\w+)"\]', selector)
            if match and "color" in declarations:
                chip_colors[match.group(1)] = declarations["color"]
        self.assertEqual(set(STATUS_STATES), set(chip_colors))
        for theme in ("light", "dark"):
            tokens = _tokens(rules, theme)
            for state in STATUS_STATES:
                text = _resolve(chip_colors[state], tokens)
                for surface in ("--codex-surface-canvas", "--codex-surface-panel"):
                    with self.subTest(theme=theme, state=state, surface=surface):
                        self.assertGreaterEqual(
                            contrast_ratio(text, _resolve(tokens[surface], tokens)), WCAG_AA_NORMAL_TEXT
                        )

    def test_alert_has_a_border_rule_for_every_status_state(self):
        """#950 F1: every alert state gets its own left-border color, using the same token as the status chip."""
        rules = _css_rules(self.css)
        alert_borders, chip_colors = {}, {}
        for selector, declarations in rules:
            alert = re.fullmatch(r'\.codex-alert\[data-state="(\w+)"\]', selector)
            if alert and "border-left-color" in declarations:
                alert_borders[alert.group(1)] = declarations["border-left-color"]
            chip = re.fullmatch(r'\.codex-status-chip\[data-state="(\w+)"\]', selector)
            if chip and "color" in declarations:
                chip_colors[chip.group(1)] = declarations["color"]
        self.assertEqual(set(STATUS_STATES), set(alert_borders))
        for state in STATUS_STATES:
            with self.subTest(state=state):
                self.assertEqual(alert_borders[state], chip_colors[state])
                self.assertRegex(alert_borders[state], r"^var\(--codex-[\w-]+\)$")  # existing tokens only
        for theme in ("light", "dark"):
            tokens = _tokens(rules, theme)
            for state in STATUS_STATES:
                _resolve(alert_borders[state], tokens)  # resolves to a color in both themes

    def test_alert_states_in_generators_are_design_tokens(self):
        """#950 F1: no generator or source page emits an alert state the CSS does not define (e.g. warning)."""
        sources = sorted((ROOT / ".github" / "pages").glob("*.py")) + sorted(
            (ROOT / "06_Research" / "Architecture").glob("*.md"))
        pattern = re.compile(r'codex-alert[^>]*?data-state="([^"{}]*)"')
        # Inline conditionals: both literal branches ("x" if ... else "y"). A variable branch cannot be
        # resolved statically; C03 (scripts/pages_static_ux_checks.py) checks those values on the built site.
        expression = re.compile(r'codex-alert[^>]*?data-state="\{"(\w+)" if [^{}"]*(?:"[^"{}]*"[^{}"]*)*?else (?:"(\w+)")?')
        found = {}
        for path in sources:
            if path.name.startswith("test_"):
                continue
            text = path.read_text(encoding="utf-8")
            for match in [*pattern.finditer(text), *expression.finditer(text)]:
                for value in match.groups():
                    if value is not None:
                        found.setdefault(value, set()).add(path.name)
        self.assertNotIn("warning", found)
        self.assertLessEqual(set(found), set(STATUS_STATES), found)

    def test_light_brass_text_meets_wcag_aa_on_canvas_and_panel(self):
        """#1256: light brass is used as text (Home stage number, instrument icon); was 4.07 / 4.44."""
        tokens = _tokens(_css_rules(self.css), "light")
        brass = _resolve(tokens["--codex-accent-brass"], tokens)
        for surface in ("--codex-surface-canvas", "--codex-surface-panel"):
            with self.subTest(surface=surface):
                self.assertGreaterEqual(
                    contrast_ratio(brass, _resolve(tokens[surface], tokens)), WCAG_AA_NORMAL_TEXT
                )

    def test_shared_focus_outline_is_opaque_and_meets_3_to_1(self):
        """#1868: the shared focus ring was brass at 55% (2.15-2.91); WCAG 1.4.11 needs >= 3:1 on every surface."""
        rules = _css_rules(self.css)
        expected = {
            ".codex-action:focus-visible",
            ".codex-evidence a:focus-visible",
            ".codex-disclosure summary:focus-visible",
            ".codex-nav-item:focus-visible",
            ".codex-global-breadcrumb a:focus-visible",
        }
        outlines = {}
        for selector_list, declarations in rules:
            for selector in selector_list.split(","):
                if selector.strip() in expected and "outline" in declarations:
                    outlines[selector.strip()] = declarations["outline"]
        self.assertEqual(expected, set(outlines))
        for selector, outline in outlines.items():
            match = re.fullmatch(r"3px solid (var\(--codex-[\w-]+\))", outline)
            self.assertIsNotNone(match, f"{selector}: focus outline must be an opaque token, got {outline!r}")
            for theme in ("light", "dark"):
                tokens = _tokens(rules, theme)
                ring = _resolve(match.group(1), tokens)
                for surface in ("--codex-surface-canvas", "--codex-surface-panel", "--codex-surface-raised"):
                    with self.subTest(selector=selector, theme=theme, surface=surface):
                        self.assertGreaterEqual(
                            contrast_ratio(ring, _resolve(tokens[surface], tokens)), 3.0
                        )

    def test_contrast_helper_matches_known_wcag_values(self):
        self.assertAlmostEqual(contrast_ratio("#ffffff", "#000000"), 21.0, places=2)
        self.assertAlmostEqual(contrast_ratio("#ffffff", "#78a08a"), 2.92, places=2)
        self.assertAlmostEqual(contrast_ratio("#171713", "#78a08a"), 6.16, places=2)


if __name__ == "__main__":
    unittest.main()
