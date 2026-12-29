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
| `summary` | 文字列 | 要約（平文）。400字まで。書き方（先頭に何が起きたか）は §1.1 | 不可 |
| `hypothesis_impact` | 文字列 | 投資仮説への影響（平文）。400字まで | `null` |
| `open_questions` | 文字列の配列 | 未確認事項（平文）。1件200字・10件まで | 空配列 |
| `formal_links` | 文字列の配列 | 正式成果へのリンク。§4 の形だけ。10件まで | 空配列 |

日時はすべて**タイムゾーン付きの ISO 8601**（例 `2026-12-19T09:00:00+09:00`、`2026-12-19T00:00:00Z`）。日付だけ・タイムゾーンなしは不可。

### 1.1 `summary` の書き方（#1872）

画面は要約の冒頭だけを先に見せる（購入前リスクチェックは先頭120文字の中の最後の「。」まで、§9）。冒頭が出典の説明や URL で終わると、読み手は開閉を開くまで何が起きたか分からない。そのため要約は次の順に書く。形式の検査（§1〜§4）は変えず、新しく書く記録から適用する（既存の記録は書き直さない）。

1. **先頭は区分だけを短く**書く。「一次。」「二次。」「見出しのみ。」など、10文字程度まで。出典の名前・URL・読んだ run はここに書かない。
2. そのすぐ後に、**何が起きたか**を1文で書く（いつ・誰が・何を決めた／発表した。数値があれば数値も）。この文の「。」が**先頭120文字の中に入る**ようにする。
3. 出典の詳しい説明・読んだ run・再掲の元の記録の URL は、**事実の文の後ろ**に置く。元の記録へのリンクは `source_url` にあるので、要約に URL を書かなくてよい。
4. 400字まで・平文・HTML として解釈しない（§1・§3）は今までどおり。

例（どちらも合成。実在の会社・数値ではない）:

- 手本: `一次。2026-12-25 の取締役会で、A社が国内新工場（投資額 300億円、2028年稼働予定）の建設を決定した。出典は会社の適時開示（12/26 の run で読んだ）。前回の記録（12/19）からの変更点は投資額と稼働時期で、元の記録は https://example.com/issues/1/comments/1 。`
  - 先頭の区分（3文字）の直後に事実の文があり、その「。」は先頭120文字の中にある。120文字を超えるので出典の説明の後半は開閉に入るが、閉じた状態でも何が起きたかまで見える。
- 悪い例: `一次（会社IRトップ https://example.com/ir/news/2026/1225/index.html の『次回予告』、12/26 run で読んだ。前回の記録は https://example.com/issues/1/comments/1 を参照）。A社が国内新工場の建設を決定した。`
  - 先頭が出典の説明と長い URL で、事実の文が120文字より後ろにある。閉じた状態では出典の説明しか見えない。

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
- 同じ `research_id` に、表に出した版と**同じ revision** の除外、または **revision を読めない**除外があるときも、`warnings` に注意を付ける（#1658 仕様7。同じ版の別の記録が落ちたときに、表の版が注意なしに確かなものとして見えないようにする）。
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

## 6. コメントからの抽出（`scripts/research_feed_collect.py`、#1658）

Issue コメントの本文に埋め込んだ記録を取り出して §5 の read model に渡す。入力は GitHub REST `issues/{n}/comments` の応答を**保存した JSON ファイル**だけで、ネットワークは使わない。

### 入力

- `--comments <file>…`: コメントの配列（ページごとのファイルを複数渡してよい）。使うのは各要素の `id`・`html_url`・`issue_url`・`created_at`・`updated_at`・`body`。
- `--allow <file>`: 許可リスト `{"issues": [整数…], "from_markers": ["[RUNTIME_ID]"…]}`。**省略・空なら0件**として正常終了する（`collect.skipped_not_allowed` に飛ばした数）。形が違えばエラー（終了コード 2）。
- `--now`: 基準時刻（タイムゾーン付き ISO 8601）。
- `--merged-prs <file>`（任意）: merge 済み PR 番号の配列。`verified` の PR リンクは、これに入っている番号だけを正式証跡として数える（§4）。

### 対象の判定

次の両方を満たすコメントだけを読む。満たさないコメントは中身を読まずに飛ばし、数だけ数える。

1. `issue_url` の末尾の番号が `issues` に入っている。
2. 本文の**最初の空でない行**が `From: ` で始まり、`from_markers` のどれかを含む。

`From:` 行は**名乗りであって認証ではない**（だれでも同じ行を書ける）。対象 Issue と組み合わせた運用上の絞り込みにすぎず、書き手の確認にはならない。

### 取り出し

- 情報文字列が**ちょうど** `research-feed-v1` のバッククォートのフェンス付きコードブロック（```` ```research-feed-v1 ````、3個以上、閉じは同じ数以上。CommonMark と同じく行頭の字下げは3文字まで認め、4文字以上はフェンスとして扱わない）の中身を JSON オブジェクト1件として読む。`json` など他の情報文字列、チルダのフェンス、ほかのフェンス（字下げしたものを含む）の中に書かれたものは拾わない。
- 1コメントに複数あってよい。上限5件。
- 抽出器が埋める項目: `source_url` = コメントの `html_url`（元の記録へのリンク）、`feed_published_at` = コメントの `created_at`。
- 同じコメント ID が複数のファイルに同じ内容で入っていれば1件として扱う。
- 同じ記録（同じ `research_id`・`revision`）を2つのコメントに書かない。`source_url` が違うので §5 の「同じ revision に内容の違う記録」として両方除外される。直すときは新しい revision を出す。

### 除外（`collect.blocks_rejected`）

除外は推測で直さない。各行は `comment_id`・`comment_url`・`reason`（日本語）を持ち、ブロック単位の除外は `block`（コメント内の0始まりの番号）と、読めた場合は `research_id`・`revision` も持つ。

| 理由 | 単位 |
|---|---|
| コメントの形が違う（`id`・`html_url`・`issue_url`・日時・`body`） | コメント |
| 同じコメント ID で内容の違うものが入力にある（どれか1つの版でも対象なら、対象の判定より先にこの理由で残す） | コメント |
| 本文が 64KB を超える | コメント |
| 閉じていない `research-feed-v1` のブロック（それより前のブロックは読む） | コメント |
| 1コメントのブロックが上限5件を超えた（6件目以降） | ブロック |
| 編集されたコメント（`updated_at` が `created_at` と違う）。訂正は新しい revision を新しいコメントで出す。黙って最新の本文を使わない | ブロック |
| JSON として読めない／JSON オブジェクトではない | ブロック |
| 抽出器が埋める項目（`source_url`・`feed_published_at`）が記録に書かれている | ブロック |

1件の形式の誤り（§1〜§4）は、これまでどおり read model の `rejected` に入る。抽出の段階で落ちたブロックに `research_id`・`revision` があれば、表に出した版にも §5 と同じ注意を付ける（参照先は `collect.blocks_rejected`）。

### 出力

`build_feed(entries, now, merged_prs=…)` の結果（§5）に `collect` を足した JSON。入力の順番に依存しない（コメント ID の順に処理し、除外行は `comment_id`・`comment_url`・`block`・理由の順に並べる）。

```json
"collect": {"comments_seen": 12, "skipped_not_allowed": 10, "blocks_found": 3, "blocks_rejected": [{"comment_id": 1, "comment_url": "https://…", "block": 0, "reason": "…", "research_id": "…", "revision": 2}]}
```

コマンド例: `python3 -m scripts.research_feed_collect --comments page1.json page2.json --allow allow.json --now 2026-12-19T12:00:00+09:00 [--merged-prs merged.json] [--output feed.json]`

### この slice で決めないこと

許可リストの中身（どの Issue・どの印を載せてよいか。運用契約の変更として🎐リンが #1647 で決める）、GitHub API からの取得と収集の実行、workflow、Pages の画面、💰ユメへの入力、通知。平文の無害化は画面 slice の責務のまま（§3）。

### 公開での取得（`scripts/research_feed_fetch.py`、#1816）

publish-site の build job が公開のたびに1回呼ぶ。上の「この slice で決めないこと」のうち、取得と収集の実行・workflow・許可リストはここで決めた。

- **許可リスト** `data/config/research-feed-allow.json`: `{"issues": [1815], "from_markers": ["[REI_CLAUDE_SCHEDULED]", "[ASAHI_SCHEDULED]", "[KAEDE_SCHEDULED]"]}`。中身を変えるのは🎐リンの運用契約（#1647）。
- **取得**: 許可リストの Issue だけ、GitHub REST `issues/{n}/comments` を `per_page=100` で全ページ読む（`GITHUB_TOKEN`、build job だけ `issues: read`）。1ページでも失敗した・50ページを超えた・応答が JSON の配列でないときは失敗にする（途中で切れたまま「全件」として出さない）。
- **書き手の確認**（❤️レイ P1-1）: `From:` の名乗りは認証ではないため、`author_association` が `OWNER`・`MEMBER`・`COLLABORATOR` のコメントだけを `collect` に渡す。外部の書き手のコメントは、名乗りが一致しても載せない（件数だけ実行ログの `untrusted_skipped`）。起動の条件にも同じ集合を使う（外部のコメントでは publish-site を起動しない）。集合を変えるのは🎐リンの運用契約（#1647）。
- **抽出と画面**: `collect`（§6）で read model を作り、workspace の一時ファイル（`$RUNNER_TEMP/research-feed/read-model.json`）に書いて、§7 の `build` で `/research-feed/` を作る。**read model はコミットしない**（公開の成果物だけに入る）。`--merged-prs` は渡さない（`verified` は形だけの判定のまま）。
- **失敗のとき**: build は落とさない（終了コード 0）。read model は作らず、画面は §7 の「速報を読み込めませんでした（理由）」にする。理由は取得の失敗の内容（例: 「#1815 のコメントを取得できない（HTTP 403）」）。前の実行の read model は使い回さない。
- **起動**: 既存の起動に加えて `issue_comment: types: [created]`。build job の `if:` で `#1815` かつ本文に `research-feed-v1` を含み、書き手が上の集合のコメントだけに絞る。対象外のコメントの run は concurrency の group を run ごとに分け、本番の公開（main の group）を取り消さない。コメント本文は `run:` に展開しない。
- **生成時刻**: 画面の「生成」はこの実行の時刻（失敗のときも出す）。Pages への反映時刻の目安で、正確な公開時刻は Actions の run で測る（S4）。

コマンド例: `GH_TOKEN=… GITHUB_REPOSITORY=sadouninc/Sado-Investment-Lab python3 scripts/research_feed_fetch.py --output /tmp/read-model.json --site-dir site-src/research-feed [--now 2026-12-27T16:00:00+09:00]`

## 7. 画面（`.github/pages/build_research_feed.py`、#1662）

§5 の read model（§6 の抽出器の出力でもよい）を Pages の1ページ `/research-feed/` に描く生成スクリプト。テスト: `.github/pages/test_build_research_feed.py`（合成データのみ。read model は `build_feed` で作る）。

### 入力

- `--feed <file>`: read model の JSON。**既定のパスは `data/research/feed/read-model.json`**（この slice ではまだ作らない）。
- `--site-dir <dir>`: 出力先。既定 `site-src/research-feed`。出力は `index.md`（`permalink: /research-feed/`）。permalink が無ければ止まる（終了）。

コマンド例: `python3 .github/pages/build_research_feed.py --feed feed.json --site-dir site-src/research-feed`

### 空のとき・読めないとき

| 入力 | 表示 |
|---|---|
| ファイルが無い | 「掲載元がまだ決まっていないため、速報はありません」（空の状態） |
| JSON として読めない・`schema` が `research-feed-read-model-v1` でない・表示に使う項目の形が違う（1件でも） | 「速報を読み込めませんでした（理由）。速報が無いという意味ではありません」だけ。**中身は一切出さない** |
| 読めたが `items` が0件 | 「表示できる速報はありません」と件数 |

ファイルが無いとき・読めたときは「速報は担当の第一報で、レビュー前の内容を含みます。正式な成果は『正式証跡』のリンク先です。投資判断・売買推奨ではありません」を出す（読めたときは先頭）。読めないときは中身を出さないので、この枠も出さない（#1816、⭐️ミナ P3）。

### 1件のカード

read model の並び（`feed_published_at` の新しい順）のまま出し、並べ替えない。要約は通常の太さで出す（#1816、⭐️ミナ P2-1）。出すもの: 状態（§2 を日本語で: 速報／調査中／レビュー待ち／検証済み／訂正／棄却）、重要度（高のときだけ目立たせる）、`research_id`・版（`revision` を「版 N」と書く、#1691）、要約、`warnings`（あれば注意の枠）、`supersedes`（「版 N（状態）を置き換えた版です」、#1691）、銘柄、テーマ、担当、時刻の3つ（#1816 仕様 6。以前の発見の再掲を新着に見せないため分けて出す）: 原発表（`event_as_of`、JST）と経過日数（`age_days`、`null` は「不明」）、発見・記録（`recorded_at`、JST）、速報に登録（`feed_published_at`、JST）、投資仮説への影響、未確認事項、元の記録へのリンク（`source_url`）、正式証跡、`history`（折りたたみ、各行も「版 N」）。

- 状態の色は Design System（#320）の既存の `data-state` だけ: 速報・調査中・レビュー待ち＝`unknown`、検証済み＝`normal`、訂正＝`challenging`、棄却＝`unavailable`（灰。文字「棄却」で示し、銘柄の悪材料と読ませない、#1691）。`critical` は重要度・高の表示（状態の札と左罫線）にだけ使う。表に無い状態はコードを「不明（…）」で出す。
- 正式証跡: このリポジトリの PR は「PR #番号」のリンク、リポジトリ内の相対パスは GitHub 上のファイル（`blob/main/…`）へのリンク。それ以外は文字。
- 末尾に `counts`（入力・表示・除外・重複）。`rejected` の中身は出さない（件数だけ）。

### 無害化

画面に出す文字列はすべて HTML と Liquid（`{{` / `{%`）の両方で文字のまま出す（§3 の平文を含む）。リンクは `https://` で始まり、空白・引用符・山かっこ・バッククォート・制御文字を含まないものだけ `href` にする。`http://`・`javascript:`・`data:` などは文字としてだけ出す。read model に無い値を他から計算しない（日時の JST への表記変換だけをする）。

### この slice で決めないこと

workflow への組み込みと公開、実データの収集、掲載元の許可リスト（公開範囲に関わるため🎐リンが #1647 で決め、merge 前に👑Owner へ報告）、ナビへの追加、`collect`（§6）の表示。

#1816 で、workflow への組み込み・実データの収集・許可リスト（§6「公開での取得」）と、ナビへの追加（`navigation-v1.json` の `/research-feed/`、「研究速報」）、ホームの「今日見る」の導線（`home-os-map-template.md` に「研究速報を開く」のリンク1つ。件数・最新時刻はホームの生成時に read model が無いため出さない）を決めた。`collect`（§6）の表示はまだ決めていない。

## 8. 配備までの時間の測り方（`scripts/research_feed_latency.py`、#1842）

#1247 D5 の「投稿 → 配備完了」を、保存した JSON だけから集計する（ネットワークは使わない）。入力は `issues/1815/comments`（ページを連結した配列）と `actions/workflows/publish-site.yml/runs` の `workflow_runs`。採否は §6 の `collect()` の結果をそのまま使う。

- 行: 記録ごとに `accepted`（表の版）・`superseded`（後の版がある採用版）・`rejected`（§6・§5 の除外。理由つき）。どれも行として残す。`deployed_at` は投稿以後に作成された run のうち `success` の最初の run の `updated_at`（`pull_request` の run は本番へ配備しないので数えない）。無ければ `null`（未配備）。
- 再掲: 本文の先頭6行のうち最初のコードフェンスより前に「再掲」がある、または `recorded_at` が投稿より10分以上前。
- 要約: `accepted` かつ再掲でない配備済みの行を主な分母に、件数・p50・p95（最近順位法。n<20 は参考）・最大・300秒以内（分子/分母）。再掲・superseded・rejected・未配備は別に数える。発見時刻は未計測、配備完了はブラウザで見えた時刻ではない（CDN の反映を含まない）。

コマンド例: `python3 scripts/research_feed_latency.py --comments c1815.json --runs runs.json --output latency.json --markdown latency.md [--since 2026-12-27T00:00:00+09:00]`

## 9. 購入前リスクチェックへの表示（#1860、#1647 S4）

`/risk-check/` で銘柄を入れたときに、その銘柄の研究速報を「レビュー前の情報」として同じ画面に出す。速報は**根拠として数えない**。

### index への埋め込み（`scripts/risk_check/build_security_risk_index.py`）

- 任意の引数 `--research-feed <read-model.json>`（§5 の read model）。publish-site では「Publish research feed」の step を「Generate security risk index」より前に置き、同じ一時ファイル（`${RUNNER_TEMP}/research-feed/read-model.json`）を渡す。read model はコミットしない。
- 各銘柄の `research_feed`: `items` のうち `tickers` にその銘柄コードを含むものを、read model の並び（`feed_published_at` の新しい順）のまま最大5件。各件は `research_id`・`revision`・`status`・`importance`・`summary`・`event_as_of`・`recorded_at`・`feed_published_at`・`source_url`・`hypothesis_impact`・`open_questions` を**そのまま写す**（作り直さない・要約しない）。同じ銘柄コードが `tickers` に2回あっても1件。
- トップレベルの `research_feed_source`: `{"status", "generated_at", "reason"}`。

| 入力 | `status` | 各銘柄の `research_feed` |
|---|---|---|
| 引数なし | `NOT_PROVIDED` | `null` |
| ファイルが無い・JSON でない・`schema` が `research-feed-read-model-v1` でない・`items` が配列でない・項目の形が違う（1件でも） | `UNAVAILABLE`（`reason` に理由。パスは出さない。build は落とさない） | `null` |
| 読めた | `OK`（`generated_at` は read model の値） | 配列（0件は `[]`） |

読めなかったことを「速報 0件」と見せないため、`OK` 以外は `[]` ではなく `null` にする。

- 変えないもの: `direct`・`indirect`・`upcoming`・`coverage`・`research_scope`・`hypotheses`・要約の件数・鮮度の判定・銘柄の集合（速報だけに出てくる銘柄は index に足さない）。
- テスト: `tests/test_security_risk_index.py`（合成の read model のみ）。

### 画面（`.github/pages/build_risk_check.py`）

- 「次に決まること」の後・「織り込み」の前に「研究速報（レビュー前）（N件）」の欄を1つ。`NOT_PROVIDED`（または index に `research_feed_source` が無い）なら欄を出さない。
- 読めたとき: 欄の先頭に「研究員の速報で、正式なレビュー前の情報です。根拠の件数には含めていません。」を1回。0件なら「この銘柄の研究速報はありません（リスクがないという意味ではありません）。」。
- `UNAVAILABLE`（または状態と銘柄の項目が食い違う）: 「研究速報を読み込めませんでした（<理由>）。速報が無いという意味ではありません。」だけ（上の注意の文は出さない。`/research-feed/` の読めないときの文とそろえる）。`reason` はそのまま出さず、利用者の言葉に置き換える（#1862。index の `reason` の値は変えない）:

  | index の `reason` | 画面の理由 |
  |---|---|
  | ファイルが無い | 研究速報のデータが作られていません |
  | JSON でない・形式（`schema`・`items`・項目の形）が違う | 研究速報のデータの形式を確認できません |
  | それ以外の読めない理由・理由なし・未知の値 | 理由を確認できません |
  | （状態は `OK` なのに銘柄の項目が配列でない） | 根拠データの研究速報の項目が読み込みの状態と一致しません |

- 1件: 状態（§7 と同じ言葉と `data-state`。表に無い値は「不明（…）」）、要約（文字として。太字にしない）、原発表の日付（`event_as_of` を JST の日付に）、速報に登録（`feed_published_at`、JST）、元の記録へのリンク（`https://` だけ。それ以外は「リンクなし」）。リンクの見た目の文字は「研究員の記録を開く」のまま、`aria-label` に状態と原発表の日付を足す（例「研究員の記録を開く（速報・2026-12-25）」。日付が無いときは状態だけ）。欄の末尾に `/research-feed/` へのリンク（`../research-feed/`）を1つ。カード内のリンクと同じ規則（`.codex-evidence a` と同じ太さ・`--codex-accent-primary`）で描く。
- 長い要約（#1865、⭐️ミナ #1861 Design Gate P3-4）: 要約が120文字（コードポイントで数える。`RESEARCH_FEED_SUMMARY_LIMIT`）を超えるときは、冒頭だけを本文として出し、続きを既存の開閉 `codex-disclosure`（見出し「要約の続きを読む」）に入れて**閉じた状態**で出す。冒頭は、先頭120文字の中に「。」があれば最後の「。」まで、無ければ120文字で切って末尾に「…」を付ける。冒頭（「…」を除く）＋続き＝元の要約で、文字を削らない。120文字以下は開閉なしで全文。しきい値と文言は⭐️ミナの Design Gate で変えてよい。
- ページの通信は今までどおり `security-risk-index.json` の `fetch` 1つだけ。
- テスト: `.github/pages/test_build_risk_check.py`（合成データのみ）。
