import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SONY_COMPANY_LINK = ROOT / "03_Companies" / "AI" / "6758_Sony.md"
SONY_HANDOFF = ROOT / "docs" / "handoffs" / "sony-6758-investment-review.md"
SONY_VALUATION_CONSUMER = ROOT / "scripts" / "sony_canonical_valuation.py"


class SonyInvestmentReviewPublicationContractTest(unittest.TestCase):
    def test_company_source_reuses_canonical_handoff_without_copying_research(self):
        self.assertTrue(SONY_COMPANY_LINK.is_file())
        self.assertFalse(SONY_COMPANY_LINK.is_symlink())
        self.assertEqual(SONY_COMPANY_LINK.read_bytes(), SONY_HANDOFF.read_bytes())
        self.assertIn(SONY_COMPANY_LINK, list((ROOT / "03_Companies").glob("*/*.md")))

    def test_entry_review_and_fail_closed_valuation_survive_company_projection(self):
        text = SONY_COMPANY_LINK.read_text(encoding="utf-8")
        self.assertIn("STRONG WATCH / ENTRY REVIEW", text)
        self.assertIn("Bear EPS: `UNKNOWN`", text)
        self.assertIn("Base EPS: `UNKNOWN`", text)
        self.assertIn("Bull EPS: `UNKNOWN`", text)
        self.assertIn("Forward PER: `UNKNOWN`", text)
        self.assertIn("must not independently generate BUY/SELL", text)

    def test_owner_japanese_summary_layer_contracts(self):
        text = SONY_COMPANY_LINK.read_text(encoding="utf-8")
        self.assertIn("## Owner 30秒サマリー", text)
        self.assertIn("ソニー (6758)", text)
        self.assertIn("業績モメンタム", text)
        self.assertIn("投資仮説", text)
        self.assertIn("将来オプション（現在EPSへ未反映）", text)
        self.assertIn("本ページはBUY/SELL/HOLD判断、Entry Zone（買付目標価格）、ポジションサイズを自動生成しない", text)

    def test_current_valuation_is_bound_to_canonical_consumer_without_price_fallback(self):
        text = SONY_COMPANY_LINK.read_text(encoding="utf-8")
        self.assertTrue(SONY_VALUATION_CONSUMER.exists())
        self.assertIn("Canonical Current Valuation Consumer — #633 PR2", text)
        self.assertIn("scripts/sony_canonical_valuation.py", text)
        self.assertIn("same immutable valuation result", text)
        self.assertIn("never used as fallback", text)
        self.assertIn("`Fair Value Range != Entry Zone`", text)


# 実装契約として英語の本文を残す節（#1340）。見出しの直後に日本語の目的説明を置く。
CONTRACT_HEADINGS = (
    "## Valuation Contract",
    "### Canonical Current Valuation Consumer — #633 PR2",
    "## Scenario Contract",
    "## Board Presentation Contract",
)

# 投資家向けの節（#1340 で日本語化）。英語の旧見出しは残さない。
INVESTOR_HEADINGS = (
    "## いま注目する理由",
    "## 決算の要点（FY2026 第1四半期）",
    "## 会社の通期見通し（FY2026）",
    "## 利益の柱",
    "## 事実と推論の区別",
    "### 事実（決算資料で確認できること）",
    "### 推論・仮説",
    "## 株価を動かしうる材料（カタリスト）",
    "## 仮説が崩れる条件・リスク",
    "## 次に確認すること",
)

FORBIDDEN_ENGLISH_IN_INVESTOR_SECTIONS = (
    "Why Now",
    "Canonical Earnings Snapshot",
    "Authority:",
    "Company Outlook",
    "Risk flag",
    "Earnings Engine",
    "Observation",
    "Inference",
    "Consolidated sales",
    "Operating income",
    "Catalysts",
    "Invalidation / Risks",
    "Next Checkpoints",
    "billion JPY",
    "trillion JPY",
)


def _billion_jpy_to_oku(value: str) -> str:
    """billion JPY（10億円）→ 億円。1 billion = 10億円。"""
    oku = round(float(value) * 10)
    return f"{oku:,}億円"


def _trillion_jpy_to_cho(value: str) -> str:
    return f"{value}兆円"


def _investor_text(text: str) -> str:
    """Owner 30秒サマリー以降で、実装契約の節を除いた本文（見出しを含む）を返す。"""
    start = text.find("## いま注目する理由")
    if start == -1:
        raise AssertionError("投資家向けの節の先頭見出し '## いま注目する理由' が見つからない")
    lines = text[start:].splitlines()
    kept, skipping, skip_level = [], False, 0
    for line in lines:
        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            if line in CONTRACT_HEADINGS:
                # 契約節の中の入れ子の契約見出しで skip_level を深くしない
                if not skipping or level < skip_level:
                    skipping, skip_level = True, level
                continue
            if skipping and level <= skip_level:
                skipping = False
        if not skipping:
            kept.append(line)
    return "\n".join(kept)


class SonyInvestorSectionsJapaneseTest(unittest.TestCase):
    """#1340（#1336 S1）: 投資家向けの節を日本語で読めるようにする。内容は変えない。"""

    # 変更前（main 1fe8351）の値 → 変更後の表記
    BILLION_JPY = {
        "476.5": "4,765億円",   # 営業利益
        "512.7": "5,127億円",   # I&SS 売上高
        "122.2": "1,222億円",   # I&SS 営業利益
        "68.0": "680億円",      # I&SS の寄与
        "54.1": "541億円",      # G&NS の寄与
        "420": "4,200億円",     # I&SS 営業利益の通期見通し
        "400": "4,000億円",     # 修正前の見通し
    }
    TRILLION_JPY = {"2.84": "2.84兆円", "1.72": "1.72兆円", "1.21": "1.21兆円"}

    def setUp(self):
        self.text = SONY_COMPANY_LINK.read_text(encoding="utf-8")
        self.investor = _investor_text(self.text)

    def test_investor_headings_are_japanese(self):
        for heading in INVESTOR_HEADINGS:
            self.assertIn("\n" + heading + "\n", self.text, heading)

    def test_no_english_labels_remain_in_investor_sections(self):
        for label in FORBIDDEN_ENGLISH_IN_INVESTOR_SECTIONS:
            self.assertNotIn(label, self.investor, label)

    def test_contract_sections_stay_english_with_japanese_purpose_line(self):
        for heading in CONTRACT_HEADINGS:
            block = self.text.split("\n" + heading + "\n\n", 1)
            self.assertEqual(len(block), 2, heading)
            first = block[1].splitlines()[0]
            self.assertTrue(first.startswith("> この節の目的（日本語）: "), heading)
        self.assertIn("Fail closed until all basis fields align.", self.text)
        self.assertIn("Do **not** annualize Q1 diluted EPS 57.82 JPY by multiplying by four.", self.text)
        self.assertIn("The Board should display Sony as one existing Investment Review record", self.text)

    def test_unit_conversion_is_exact(self):
        for original, expected in self.BILLION_JPY.items():
            self.assertEqual(_billion_jpy_to_oku(original), expected, original)
        for original, expected in self.TRILLION_JPY.items():
            self.assertEqual(_trillion_jpy_to_cho(original), expected, original)

    def test_numbers_and_dates_are_preserved(self):
        for expected in [*self.BILLION_JPY.values(), *self.TRILLION_JPY.values()]:
            self.assertIn(expected, self.investor, expected)
        self.assertIn("営業利益: 4,765億円（前年同期比 +40%）", self.investor)
        self.assertIn("I&SS 営業利益: 1,222億円（前年同期比 +125%）", self.investor)
        self.assertIn("希薄化後EPS（第1四半期の実績）: 57.82円", self.investor)
        self.assertIn("約 +680億円", self.investor)
        self.assertIn("約 +541億円", self.investor)
        self.assertIn("4,200億円（4,000億円から修正）", self.investor)
        self.assertIn("出典: ソニーグループ FY2026 第1四半期 公式IR資料（2026-07-31）", self.investor)
        # 株式数の参考値は英語の実装契約節に残る
        self.assertIn("issued shares at 2026-06-30: 5,965,316,326", self.text)
        self.assertIn("treasury shares: approximately 92.86 million", self.text)

    def test_meaning_of_option_value_and_risk_is_kept(self):
        self.assertIn("Physical AI はオプション価値にすぎず、現在の利益として実現しているかのように示してはならない", self.investor)
        self.assertIn("根拠が示されない限り、現在実現している利益ではない", self.investor)
        self.assertIn("熊本地震の影響は、会社が業績予想に明示的に織り込まない限り、十分に反映済みとは扱わない", self.investor)
        self.assertIn("Physical AI の話題が、受注・売上・利益の証拠を伴わずに先行する", self.investor)
        for word in ("BUY", "SELL", "買い", "売り"):
            self.assertNotIn(word, self.investor, word)


class SonyPageHeadJapaneseTest(unittest.TestCase):
    """#1351（#1336 S1b）: ページ先頭の H1 と「レビューの状態」節を日本語で読めるようにする。値・権限は変えない。"""

    FORBIDDEN_ENGLISH_HEAD_LABELS = (
        "Investment Decision Board Handoff",
        "## Review State",
        "- Security:",
        "- Review state:",
        "- Final authority:",
        "- Position state:",
    )

    def setUp(self):
        self.text = SONY_COMPANY_LINK.read_text(encoding="utf-8")
        self.head = self.text.split("## Owner 30秒サマリー", 1)[0]

    def test_h1_is_japanese_and_keeps_security_code(self):
        h1 = self.text.splitlines()[0]
        self.assertTrue(h1.startswith("# ソニーグループ（6758）"), h1)
        self.assertNotRegex(h1, r"[A-Za-z]")

    def test_review_state_section_is_japanese(self):
        self.assertIn("\n## レビューの状態\n", self.head)
        for label in ("- 銘柄: ", "- レビュー状態: ", "- 最終判断者: ", "- 保有状況: "):
            self.assertIn("\n" + label, self.head, label)
        for label in self.FORBIDDEN_ENGLISH_HEAD_LABELS:
            self.assertNotIn(label, self.text, label)

    def test_review_state_values_and_authority_are_kept(self):
        self.assertIn("- レビュー状態: `STRONG WATCH / ENTRY REVIEW`", self.head)
        self.assertIn("- 最終判断者: 👑サド / Decision layer", self.head)
        self.assertIn("Research側では推測しない", self.head)
        for word in ("BUY", "SELL", "HOLD", "買い", "売り"):
            self.assertNotIn(word, self.head, word)

    def test_handoff_copy_stays_byte_identical(self):
        self.assertEqual(SONY_COMPANY_LINK.read_bytes(), SONY_HANDOFF.read_bytes())


if __name__ == "__main__":
    unittest.main()
