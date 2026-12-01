# AI Key Person Watch

AI主要人物の重要ニュース差分を月次Markdownへ時系列で追記します。

- 新しい記録の標準保存先は `06_Research/News/AI_Key_Person/YYYY/YYYY-MM.md`（#1199 で一本化。既存ファイルは移動しない）
- 記録は `## YYYY-MM-DD HH:MM JST` で始める（時刻・`JST`・後続の見出しテキストは任意。時刻が分からない場合は日付だけにし、時刻を補わない）
- 「追加情報なし」は保存しない
- 人物、関連企業・テーマ、変更点、投資上の意味、Sourceを明示する
- Pages表示は`.github/pages/build_site.py`が生成する。`AI_Key_Person_Watch/` と `AI_Key_Person/` の既存の保存場所（年フォルダなし・個別記録 `YYYY-MM-DD-*.md` を含む）もすべて読む
