"""発掘台帳の note に裸のコメント ID が無いことを確かめる（#1795）。

note は購入前リスクチェックの 30 秒欄に「発掘の理由」としてそのまま出る。
GitHub のコメント ID（7 桁以上の数字の並び）は読み手に意味が薄く、
コメントへのリンクは 10 分欄の出典（origin_ref）が担うため、note には書かない。
"""

import json
import re
import unittest
from pathlib import Path

REGISTRY = Path(__file__).resolve().parents[1] / "data" / "research" / "discovery-registry.json"
LONG_DIGITS = re.compile(r"\d{7,}")


class DiscoveryRegistryNotesTest(unittest.TestCase):
    def test_no_note_contains_seven_or_more_digits(self):
        data = json.loads(REGISTRY.read_text(encoding="utf-8"))
        entries = [v for v in data.values() if isinstance(v, list)]
        self.assertTrue(entries, "台帳に行の配列が見つからない")
        offenders = [
            (row.get("code"), row["note"])
            for rows in entries
            for row in rows
            if isinstance(row, dict) and isinstance(row.get("note"), str) and LONG_DIGITS.search(row["note"])
        ]
        self.assertEqual(offenders, [], f"note に 7 桁以上の数字の並びがある: {offenders}")


if __name__ == "__main__":
    unittest.main()
