# AI Key Person Watch 合成 fixture（#1199）

`.github/pages/test_ai_key_person_watch.py` が使う合成データ。実在の記録ではない。
URL は `example.com` / `example.org` のみ。

- `AI_Key_Person_Watch/` — 年フォルダなし。時刻なし・後続テキストつき見出し・必須項目なし・「追加情報なし」・重複を含む。
- `AI_Key_Person/2026/` — 年フォルダあり。必須3項目が揃った記録（従来形式）と、重複の片方。
- `AI_Key_Person/2026-09-16-*.md` — 個別記録（ファイル名の日付と `# ` 見出し）。内部に日付見出しの追記を1件含む。
