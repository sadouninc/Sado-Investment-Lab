# Actions の実行時間・失敗・artifact（actions-usage）— 計算部分 v1

担当: 🪐ソラ（SORA_SCHEDULED）。Work Contract: #1699（親 #1677 計測案 3「Actions の実行時間・失敗・artifact」、🌙ルナ提案・👑Owner 承認）。
実装: `scripts/actions_usage.py`、テスト: `tests/test_actions_usage.py`（合成データのみ）。

GitHub Actions の実行（Publish・yume-daily・監視 workflow など）が増えると、実行時間・失敗・artifact の保持容量が運用障害（Publish の遅延・保存容量の圧迫）の原因になりうる。この文書は、どの workflow がどれだけ動き、どれだけ失敗し、artifact がどれだけ残っているかを **保存済みの API 応答から機械的に数える** 計算部分だけの契約を書く。

GitHub API の呼び出し・取得の自動化、workflow・日次実行、通知、日報への組み込み、課金・実行枠の残量の取得や推定、LFS・Pages・API rate limit の計測、artifact の削除・保持日数の変更、workflow の変更は範囲外。

## 大事な前提

- **所要時間は壁時計の概算で、課金対象の分数・実行枠の残量ではない。** `wall_clock_seconds_approx` は `run_started_at` → `updated_at` の差で、キュー待ち・ジョブの並列・ランナーの種類による倍率を反映しない。課金や残量は推測で作らない。
- **非公開 repo に対して実行した結果を、公開側（Lab の Issue・PR・リポジトリ）に保存・コミットしない。** 件数や時間だけでも非公開側の活動量を表すため。
- 本 slice では実データの出力ファイルを追加しない。
- `--as-of` は **必須**。暗黙の現在時刻は使わない（同じ入力から同じ結果を出すため）。

## 使い方

```bash
# 取得は gh api の読み取りだけ（例: 公開 Lab。per_page=100 でページごとに保存する）
for p in 1 2 3; do
  gh api "repos/sadouninc/Sado-Investment-Lab/actions/runs?per_page=100&page=$p" > "runs-$p.json"
done
gh api "repos/sadouninc/Sado-Investment-Lab/actions/artifacts?per_page=100" > artifacts-1.json

python3 scripts/actions_usage.py --runs runs-1.json --runs runs-2.json [--runs ...] \
  [--artifacts artifacts-1.json ...] --as-of 2026-12-23T16:00:00+09:00 [--top 10] [--output result.json]
```

- ネットワークには出ない。書き込むのは `--output` を指定したときのその1ファイルだけ（既定は標準出力）。
- `--as-of` はタイムゾーン付きの ISO 8601（`Z` 可）。無い・タイムゾーンが無い・読めないときは終了コード 2。
- `--top` は大きい artifact の上位件数（既定 10）。
- 入力ファイルのうち壊れたものはそのファイルだけ `INVALID` にして、他のファイルは計算する。**`--runs` と `--artifacts` の全ファイルが `INVALID` なら終了コード 2**（結果の JSON はそれでも出す）。

## 入力の形式

### `--runs`（`actions/runs` の応答、1ページ1ファイル）

```json
{ "total_count": 2, "workflow_runs": [
  { "id": 51213532144, "name": "Publish", "path": ".github/workflows/publish.yml",
    "status": "completed", "conclusion": "failure", "run_attempt": 1,
    "created_at": "2026-12-23T00:57:00Z", "run_started_at": "2026-12-23T00:57:01Z",
    "updated_at": "2026-12-23T01:02:10Z" }
] }
```

| 項目 | 必須 | 扱い |
|---|---|---|
| `workflow_runs[]` | 必須 | 配列（0件可） |
| `id` | 必須 | 整数 |
| `name` / `path` | 少なくとも一方 | 文字列。workflow はこの2つの組でまとめる |
| `run_attempt` | 任意 | 1 以上の整数。無い・null は 1 |
| `status` / `conclusion` | 任意 | `status` が `completed` でなければ未完了 |
| `created_at` | 任意 | 窓（7/30 日）を決める時刻。読めなければ `run_started_at`、それも読めなければ `undated` |
| `run_started_at` / `updated_at` | 任意 | 所要時間に使う。読めなければその run を所要時間の計算から除外する（件数には入れる） |

他の項目（`actor`・`triggering_actor`・`head_commit`・`display_title`・`head_branch` など）は **読まない・出さない**。

### `--artifacts`（`actions/artifacts` の応答）

| 項目 | 必須 | 扱い |
|---|---|---|
| `artifacts[]` | 必須 | 配列（0件可） |
| `id` | 必須 | 整数。同じ id は1件にまとめる（後に読んだ方を残す） |
| `size_in_bytes` | 必須 | 0 以上の整数 |
| `expired` | 必須 | 真偽値 |
| `expires_at` | 任意 | タイムゾーン付き ISO 8601。読めなければ `unknown` |
| `name` / `workflow_run.id` | 任意 | 上位一覧に出す |

### `INVALID` の理由コード

| コード | 意味 |
|---|---|
| `UNREADABLE` | ファイルを読めない（無い・UTF-8 でない） |
| `INVALID_JSON` | JSON として読めない |
| `NOT_OBJECT` | 最上位がオブジェクトでない |
| `MISSING_WORKFLOW_RUNS` | `--runs` に `workflow_runs` の配列が無い |
| `BAD_RUN` | run の `id` が整数でない・`name` と `path` が両方無い・`run_attempt` が不正 |
| `MISSING_ARTIFACTS` | `--artifacts` に `artifacts` の配列が無い |
| `BAD_ARTIFACT` | artifact の `id`・`size_in_bytes`・`expired` のどれかが不正 |

## 出力 `actions-usage-v1`

### 重複と再実行

- `(id, run_attempt)` が同じ run は1件にまとめる（ページの重なり）。`updated_at` の新しい方を残す。まとめた数は `totals.duplicates_merged`。
- 同じ `id` でも `run_attempt` が違えば別の試行として数える。`retry_attempts` は `run_attempt > 1` の試行の数。
- **読み方の注意（入力に含まれる試行）**: 数えるのは入力に含まれた試行だけ。`actions/runs` の一覧の取得方法によっては、1つの run の過去の試行（例: 1回目 failure → 再実行で success）が入力に含まれないことがある。その場合、`retry_attempts` と失敗率は**入力に含まれた試行（多くは最新の試行）を基準にした値**になり、再実行で消えた失敗は数に出ない。過去の試行も数えたいときは、`runs/{id}/attempts/{n}` などで別途取得した応答を入力に足す。

### workflow ごと（`workflows[]`、30 日の実行数の多い順）

| 項目 | 意味 |
|---|---|
| `name` / `path` | workflow の名前と定義ファイル |
| `runs_in_input` | 入力中の（重複をまとめた後の）試行数 |
| `last_7d` / `last_30d` | `--as-of` の JST 日付を含む直近 7 日・30 日（as_of−6 〜 as_of、as_of−29 〜 as_of の JST 日付）に作られ、かつ `--as-of` の時刻以前の試行の集計（下記） |
| `after_as_of` | `--as-of` の時刻より後に作られた試行の数（どの窓にも入れない） |
| `before_window` | 30 日窓より前の試行の数 |
| `undated` | 時刻が読めず窓を決められない試行の数 |

窓ごとの集計:

| 項目 | 意味 |
|---|---|
| `runs` / `retry_attempts` | 試行数と、そのうち再実行の数 |
| `conclusions` | `success` / `failure` / `cancelled` / `skipped` / `other` / `incomplete`（未完了）の件数 |
| `other_breakdown` | `other` の内訳（`timed_out`・`action_required`・`startup_failure`・`neutral`・`stale`、完了なのに null は `null`） |
| `failure_rate` | `numerator`（`failure`・`timed_out`・`startup_failure`）と `denominator`（完了した試行から `cancelled`・`skipped` を除いたもの）と `rate`。**分母 0 は `"UNKNOWN"`**（0% にしない） |
| `wall_clock_seconds_approx` | 完了した試行の `run_started_at` → `updated_at` の秒数の `total`・`median`・`max` と、計算できた数 `runs_measured`・時刻が読めない／逆順で除外した数 `runs_excluded`。未完了は除外数にも入れない。計算できた試行が無いとき `median`・`max` は null |

**失敗率の読み方の注意（分母）**: 失敗率の分母には、`success`・`failure` のほかに `action_required`・`stale`・`neutral` や、完了なのに conclusion が null の試行も入る（内訳は `other_breakdown` に出る）。これらは分子には入らないため、これらが多い workflow では失敗率が低めに出る。失敗率を比べるときは `other_breakdown` もあわせて見る。なお `other_breakdown` のうち `timed_out`・`startup_failure` は分子に入る。分子・分母の定義そのものは上の表のとおり。

### 全体（`totals`）

`workflows`（workflow の数）、`runs_in_input`、`duplicates_merged` と、全 workflow を合わせた `last_7d` / `last_30d` / `after_as_of` / `before_window` / `undated`（項目は上と同じ）。

### artifact（`artifacts`。`--artifacts` が無い・全部 INVALID なら null）

| 項目 | 意味 |
|---|---|
| `artifacts` / `duplicates_merged` | 件数（id の重複をまとめた後）とまとめた数 |
| `expired` | `false`（残っている）/ `true` の件数 |
| `size_in_bytes` | `total`・`not_expired`・`expired` の合計 |
| `remaining_days_not_expired` | 残っている artifact の `expires_at` までの残り（`--as-of` 基準）: `within_7d`（7 日以内。期限を過ぎたのに `expired: false` のものも含む）/ `within_30d`（7 日超 30 日以内）/ `over_30d` / `unknown` |
| `largest_first` | `size_in_bytes` の大きい順（同じなら id の小さい順）の上位 `--top` 件の `name`・`size_in_bytes`・`workflow_run_id`・`expired` |

その他: `counts`（入力ファイル数・有効・INVALID）、`failure_rate_definition`（失敗率の分子・分母の定義）、`invalid[]`（ファイル名・種類・理由コード）、`note`（所要時間が概算であること）。入力ファイルは名前だけを出し、手元のディレクトリは出さない。

## 関連

- 親: #1677（リポジトリと運用の健全性の計測）。計測案 1 は `docs/process/repo-health-budget.md`、計測案 4 は `docs/process/ai-read-load.md`。
