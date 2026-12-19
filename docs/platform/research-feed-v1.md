# 研究速報の記録形式 v1（`research-feed-v1`）

Work Contract: #1656（#1647 研究速報フィードの最初の slice「S0 データ契約と read model」）。
実装: `scripts/research_feed.py`。テスト: `tests/test_research_feed.py`（合成データのみ）。

研究の新着を、PR・レビュー・配備を待たずに確認できるようにするための**速報1件の形**と、それを検証・重複排除・訂正反映して新着順に並べる read model を決める。速報と正式成果は区別し、未レビューの仮説を確定情報として扱わない。

この slice で決めないこと: どのコメントを速報に載せてよいかの印（運用契約の変更、🎐リンが #1647 で扱う）、Issue コメントからの収集、Pages の画面、workflow。

投資判断・売買推奨ではない。

## 1. 1件の項目

すべて必須（値が無いときの書き方は「無いとき」の列）。ここに無い項目は受け付けない（黙って通さない）。

| 項目 | 型 | 内容 | 無いとき |
|---|---|---|---|
| `research_id` | 文字列 | 研究の ID。英数字で始まり、英数字と `.` `_` `-` だけ。64字まで | 不可 |
| `revision` | 整数 | 1 以上。同じ `research_id` の版。訂正・棄却も新しい版として出す | 不可 |
| `tickers` | 文字列の配列 | 関係する銘柄コード（4桁の英数字・大文字、例 `7011`・`278A`）。重複なし、20件まで | 空配列 |
| `theme` | 文字列 | テーマ。80字まで | 不可 |
| `author` | 文字列 | 書いた担当。40字まで | 不可 |
| `source_url` | 文字列 | 記録の出どころ。`https://` だけ（`http://` は不可）。500字まで、空白なし | 不可 |
| `event_as_of` | 日時 | 内容が指す時点 | 不可 |
| `recorded_at` | 日時 | 担当が記録した時刻 | 不可 |
| `feed_published_at` | 日時 | フィードに載った時刻。`recorded_at` より前にはしない | 不可 |
| `status` | 列挙 | 下の §2 | 不可 |
| `importance` | 列挙 | `high`（高）/ `normal`（通常）/ `low`（低） | 不可 |
| `summary` | 文字列 | 要約（平文）。400字まで | 不可 |
| `hypothesis_impact` | 文字列 | 投資仮説への影響（平文）。400字まで | `null` |
| `open_questions` | 文字列の配列 | 未確認事項（平文）。1件200字・10件まで | 空配列 |
| `formal_links` | 文字列の配列 | 正式成果へのリンク。§4 の形だけ。10件まで | 空配列 |

日時はすべて**タイムゾーン付きの ISO 8601**（例 `2026-12-19T09:00:00+09:00`、`2026-12-19T00:00:00Z`）。日付だけ・タイムゾーンなしは不可。

### 取り込まない項目

個人の取引・保有を思わせる項目は、未知の項目とは別の理由で拒否する: `quantity`・`qty`・`shares`・`cash`・`pnl`・`profit_loss`・`account`・`account_id`・`holding`・`holdings`・`position`・`positions`・`price_paid`・`average_cost`・`cost_basis`・`balance`・`buying_power`・`margin`・`order`・`orders`・`execution`・`executions`。秘密・非公開原本・契約データ・公開許可のない数理実験の数値も載せない（#1647）。これらを本文に書かないことは記録する側の責務で、この形式では項目名で止める。

## 2. 状態（`status`）

| 値 | 意味 |
|---|---|
| `flash` | 速報。担当の第一報 |
| `investigating` | 調査中 |
| `review_waiting` | レビュー待ち |
| `verified` | 検証済み。**正式証跡（§4）が1件以上あるときだけ** |
| `corrected` | 訂正。前の版を置き換える |
| `retracted` | 棄却。前の版を置き換える |

## 3. 平文の扱い

`summary`・`hypothesis_impact`・`open_questions`・`theme` は平文として扱い、HTML として解釈しない。画面に出すときの無害化（`html.escape` 相当）は画面 slice の責務。read model は、HTML タグらしい文字列を含む記録を除外はせず、`warnings` に注意を残す。

## 4. 正式証跡（`formal_links`）

次のどちらかの形だけを受け付ける。

- このリポジトリの PR: `https://github.com/sadouninc/Sado-Investment-Lab/pull/<番号>`
- リポジトリ内の相対パス（例 `data/research/hypotheses/h-001.json`）。`/` で始まるもの、`..`、URL は不可

`verified` は上のどちらかが1件以上必要。PR が merge 済みかは、ネットワークを使わないこの slice では形だけを確かめる。`validate_entry` / `build_feed` に `merged_prs`（merge 済み PR 番号の集合）を渡すと、PR リンクは merge 済みのものだけを正式証跡として数える。収集 slice では取り込み側が merge 済みの番号を渡す。

## 5. read model（`research-feed-read-model-v1`）

`build_feed(entries, now)` が作る。入力の順番には依存しない。

- 検証に通らない記録は表に出さず、`rejected` に `research_id`・`revision`・理由（日本語）を残す。
- 同じ `research_id`・同じ `revision` で**内容が同じ**記録は1件にまとめる（まとめた件数を内容ごとに `counts.duplicates` に数える）。**内容が違う**ときはどれが正しいか決められないので、その版を内容ごとに1件ずつ全部 `rejected` にする（例: 内容 A が2件と B が1件なら、重複1件・除外2件。入力の順番によらない）。
- 大きい `revision` の `feed_published_at` が小さい `revision` より前のときは**巻き戻り**として、その版を `rejected` にする。
- 表に出すのは各 `research_id` の最大の `revision`。それより前の版は `history`（新しい順、`revision`・`status`・`feed_published_at`・`summary`）に残す。
- 最新版が `corrected` / `retracted` で前の版があるときは `supersedes` に**直前の版**（受け付けた版のうち、最新版の1つ前の `revision`）の `revision` と `status` を付ける。それ以外は `null`。`flash → corrected → retracted` のように置き換えが続いたときも直前の版（この例では `corrected`）を指す。最初の版までさかのぼるときは `history` を使う。
- 表に出した版より大きい `revision` が除外されたときは、その item の `warnings` に「revision N が除外されている」を付ける（取り下げや訂正の版が形式の誤りで落ちたときに、古い版が注意なしに最新として見えないようにする）。
- `age_days` は `now` と `event_as_of` の差の日数（切り捨て）。`event_as_of` が `now` より未来なら `null` にして `warnings` に残す。
- 並びは `feed_published_at` の新しい順（同時刻は `research_id` の逆順）。
- `counts` に入力件数・表示件数・除外件数・重複件数を出す。
- 値を推測で埋めない。

```json
{
  "schema": "research-feed-read-model-v1",
  "entry_schema": "research-feed-v1",
  "doc": "docs/platform/research-feed-v1.md",
  "generated_at": "2026-12-19T12:00:00+09:00",
  "counts": {"input": 5, "items": 2, "rejected": 1, "duplicates": 1},
  "items": [{"research_id": "…", "revision": 2, "…": "…", "age_days": 3, "history": [], "supersedes": null, "warnings": []}],
  "rejected": [{"research_id": "…", "revision": 1, "reasons": ["…"]}]
}
```

コマンドラインでは `python3 scripts/research_feed.py <記録.json>… --now 2026-12-19T12:00:00+09:00 [--output <出力>]`（記録のファイルは1件のオブジェクトか配列）。
