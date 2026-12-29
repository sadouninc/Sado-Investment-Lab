"""#1867 実証ページ: 差し込む数字がすべてそろっているか、個人の取引情報を出していないか。"""

from __future__ import annotations

import json
import re
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from build_pilot import PILOT_PAGES, build_daihen_data  # noqa: E402

REF = re.compile(r"\bd\.([a-z0-9_.]+)")
LOOP = re.compile(r"{%\s*for\s+\w+\s+in\s+d\.([a-z0-9_.]+)\s*%}")


def resolve(data: dict, path: str):
    node = data
    for part in path.split("."):
        node = node[part]
    return node


class PilotDataTest(unittest.TestCase):
    def setUp(self) -> None:
        self.data = build_daihen_data(date(2026, 12, 29))

    def test_every_reference_in_pages_resolves(self) -> None:
        pages = sorted(PILOT_PAGES.glob("*.md"))
        self.assertEqual(len(pages), 2)
        for page in pages:
            text = page.read_text(encoding="utf-8")
            for path in REF.findall(text):
                with self.subTest(page=page.name, path=path):
                    value = resolve(self.data, path)
                    self.assertNotIn(value, (None, ""))
            for path in LOOP.findall(text):
                self.assertTrue(resolve(self.data, path))

    def test_freshness_is_explicit(self) -> None:
        price = self.data["price"]["freshness"]
        self.assertEqual(price["as_of"], "2026-10-30")
        self.assertTrue(price["stale"])
        self.assertIn("日前", price["label"])

    def test_no_personal_trading_fields(self) -> None:
        text = json.dumps(self.data, ensure_ascii=False)
        for banned in ("quantity", "position", "pnl", "cash", "建玉", "保有"):
            self.assertNotIn(banned, text)


if __name__ == "__main__":
    unittest.main()
