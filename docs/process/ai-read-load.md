# Issue の読込負荷（ai-read-load）— 計算部分 v1

担当: 🪐ソラ（SORA_SCHEDULED）。Work Contract: #1687（親 #1677 計測案 4「AI 読込負荷」、🌙ルナ提案・👑Owner 承認）。
実装: `scripts/issue_read_load.py`、テスト: `tests/test_issue_read_load.py`（合成データのみ）。

#99・#738・#1311 のように、毎 run 末尾まで読む Issue が長くなると、取得ページ数と読み込む文字量（コンテキスト消費）が増え、取得失敗や truncate の原因になる。この文書は、どの Issue がどれだけ重いかを **保存済みのコメント一覧から機械的に数える** 計算部分だけの契約を書く。

GitHub API の呼び出し・取得の自動化、workflow・日次実行、通知、日報への組み込み、Actions の実行時間・LFS・課金の計測（計測案 3）、TEAM_RULES の照合手順の変更、要約・索引方式の導入は範囲外。

## 大事な前提

- **broadcast-head の完全照合（TEAM_RULES「Broadcast Read Verification Rule」）の代わりにはならない。** この計算は「どれだけ重いか」を数えるだけで、各 run が #99 を末尾まで実際に読んだことの証跡にはならない。`broadcast_head.status: FOUND` や `count_check: MATCH` が出ても、照合を省略してよいという意味ではない。
- **`estimated_tokens_approx` は概算で、実測のトークン数ではない。** 文字数を定数で割っただけの目安で、モデルやトークナイザで実際の値は変わる。実測と呼ばない。
- **非公開 repo の Issue に対して実行した結果を、公開側（Lab の Issue・PR・リポジトリ）に保存・コミットしない。** 件数や文字数だけでも非公開側の活動量を表すため。
- 本 slice では実データの出力ファイルを追加しない。

## 使い方

```bash
# 取得は gh api の読み取りだけ（例: #99。コメントは per_page=100 で末尾までページングする）
gh api repos/sadouninc/Sado-Investment-Lab/issues/99 > issue.json
for p in 1 2 3; do
  gh api "repos/sadouninc/Sado-Investment-Lab/issues/99/comments?per_page=100&page=$p" > "comments-$p.json"
done
python3 -c 'import json,glob; c=[x for f in sorted(glob.glob("comments-*.json")) for x in json.load(open(f))]; json.dump({"issue": json.load(open("issue.json")), "comments": c}, open("i99.json", "w"))'

python3 scripts/issue_read_load.py --input i99.json [--input i738.json ...] \
  [--per-page 100] [--as-of 2026-12-23] [--output result.json]
```

- ネットワークには出ない。書き込むのは `--output` を指定したときのその1ファイルだけ（既定は標準出力）。
- `--per-page` は 1〜100（GitHub REST の上限）。範囲外は終了コード 2。
- `--as-of` は JST の日付（`YYYY-MM-DD`）。省略すると今日（JST）。形式が違えば終了コード 2。
- 入力ファイルのうち壊れたものはそのファイルだけ `INVALID` にして、他のファイルは計算する。**全ファイルが `INVALID` なら終了コード 2**（結果の JSON はそれでも出す）。

## 入力の形式

GitHub REST の `issues/{n}` の応答と、`issues/{n}/comments` の全ページをつないだ配列を、1ファイルにまとめる。

```json
{
  "issue": { "number": 99, "body": "…", "comments": 300 },
  "comments": [
    { "id": 7957692244, "body": "…", "created_at": "2026-12-22T15:56:12Z" }
  ]
}
```

| 項目 | 必須 | 扱い |
|---|---|---|
| `issue.number` | 必須 | 正の整数 |
| `issue.body` | 任意 | 文字列か null（null は空文字として数える） |
| `issue.comments` | 任意 | 整数なら、実際のコメント件数と比べて `issue_comments_field_check` に出す（取得漏れの手がかり） |
| `comments[]` | 必須 | 配列（0件可） |
| `comments[].id` | 必須 | 整数。同じ id が2回あれば壊れたファイル |
| `comments[].body` | 必須 | 文字列か null |
| `comments[].created_at` | 必須 | タイムゾーン付き ISO 8601（GitHub の `Z` 可） |

GitHub の応答に含まれる他の項目（`user` など）は読まない。コメントは作成時刻・id の順に並べ直してから数える（保存時に順序が崩れても同じ結果になる）。

### `INVALID` の理由コード

| コード | 意味 |
|---|---|
| `UNREADABLE` | ファイルを読めない（無い・UTF-8 でない） |
| `INVALID_JSON` | JSON として読めない |
| `NOT_OBJECT` | 最上位がオブジェクトでない |
| `MISSING_ISSUE` | `issue` が無い |
| `MISSING_NUMBER` | `issue.number` が正の整数でない |
| `BAD_ISSUE_BODY` | `issue.body` が文字列でも null でもない |
| `MISSING_COMMENTS` | `comments` が配列でない |
| `BAD_COMMENT` | コメントの `id`・`body`・`created_at` のどれかが不正、または id の重複 |
| `DUPLICATE_ISSUE_NUMBER` | 同じ Issue 番号のファイルが2つ目以降 |

## 出力 `issue-read-load-v1`

出力には **コメントの本文・ユーザー名を出さない**（件数・文字数・コメント id・日時の範囲だけ）。入力ファイルは名前だけを出し、手元のディレクトリは出さない。

Issue ごと（`issues[]`、重い順）:

| 項目 | 意味 |
|---|---|
| `number` / `source` | Issue 番号と入力ファイル名 |
| `comments` | コメント件数 |
| `issue_comments_field` / `issue_comments_field_check` | `issue.comments` の値と、件数との一致（`MATCH` / `MISMATCH` / 値が無ければ `UNKNOWN`） |
| `pages_at_per_page` | `ceil(件数 / per_page)`。0件は 0 |
| `api_calls_with_body` | 本文 1 回 + コメント一覧の回数。0件でも空を確かめるため一覧を 1 回数える。件数が per_page のちょうど倍数のときの、末尾を確かめる空ページは数えない（Link ヘッダに `next` が無ければ終わりと分かるため） |
| `body_chars` / `comments_chars` / `total_chars` | 文字数（Unicode のコードポイント数。`♦️` は 2、`👑` は 1） |
| `total_bytes_utf8` | 本文とコメントの UTF-8 のバイト数 |
| `estimated_tokens_approx` | `ceil(total_chars / 2)` の **概算** |
| `comment_length` | コメント長（文字数）の `max_chars`・その `max_comment_id`（同じ長さなら id の小さい方）・`median_chars`。0件なら null |
| `recent.last_7d` / `recent.last_30d` | `--as-of`（JST 日付）を含む直近 7 日・30 日（as_of−6 〜 as_of、as_of−29 〜 as_of）に作られたコメントの件数と文字数。日付は `created_at` を JST にして決める |
| `recent.after_as_of` | `--as-of` より後の日付に作られたコメントの件数（どの窓にも入れない） |
| `broadcast_head` | 下記 |

`broadcast_head`（本文に `<!-- broadcast-head: comment_id=N comments=M -->` があるとき）:

| 項目 | 意味 |
|---|---|
| `status` | `FOUND`（id がコメントにある）/ `NOT_FOUND`（無い）/ `ABSENT`（本文に印が無い。このとき他の項目は出さない） |
| `position` | head のコメントが作成順で何番目か（1 始まり）。`NOT_FOUND` なら null |
| `after_head` | head より後のコメントの件数と文字数。`NOT_FOUND` なら null |
| `declared_comments` / `actual_comments` / `count_check` | 本文の `comments=M` と実際の件数、その一致（`MATCH` / `MISMATCH`） |
| `markers_found` | 本文にあった印の数。2つ以上なら最初の印を使う |

全体:

- `totals`: 有効な Issue の件数・コメント数・ページ数・API 呼び出し回数・文字数・バイト数・概算トークンの合計。
- `heaviest_first`: `total_chars` の大きい順（同じなら番号の小さい順）の番号・文字数・件数。
- `invalid[]`: `INVALID` にしたファイルと理由コード。
- `estimate`: 概算の係数（`chars_per_estimated_token`）と式。

## 概算トークンの係数

係数は `scripts/issue_read_load.py` の `CHARS_PER_ESTIMATED_TOKEN`（現在 2）の1か所。日本語と英数字・記号が混ざった Issue を想定した粗い目安で、根拠のある実測値ではない。実測と比べて係数を見直すときは、この定数と本節だけを変える。

## 関連

- 親: #1677（リポジトリと運用の健全性の計測）。計測案 1 の計算部分は `docs/process/repo-health-budget.md`。
- 照合手順の正本: `TEAM_RULES.md`「Broadcast Read Verification Rule」（この計算で変わらない）。
