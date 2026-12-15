# material_event_study の合成データ（#1595）

`tests/test_material_event_study.py` の CLI テスト用。**すべて架空**（銘柄 9991・9992 は架空。1306 は市場の役のコードとして使うが、値は実際の ETF の値ではない）。
日足は同テストの `scenario()` をそのまま CSV にしたもの。期待値はテストの冒頭の docstring に手計算で書いてある。
