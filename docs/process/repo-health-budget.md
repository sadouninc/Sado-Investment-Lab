# リポジトリ容量の予算（repo-health-budget）— 計算部分 v1

担当: 🪐ソラ（SORA_SCHEDULED）。Work Contract: #1681、#1684（P3 反映）（親 #1677、🌙ルナ提案・👑Owner 承認）。
実装: `scripts/repo_size_budget.py`、テスト: `tests/test_repo_size_budget.py`（合成データのみ）。

この文書は #1677 計測案 1 のうち **計算部分だけ** の契約を書く。GitHub API の呼び出し、観測値の保存先、日次実行、通知、日報への組み込みは後続 slice で決める（workflow を含むため👑Owner への事前報告が要る）。本 slice では実データのファイルを追加しない。

## 何をするか

リポジトリ容量の観測履歴（GitHub API の `size`）から、次を **機械的に** 出す。

- 7日・30日の増分
- 1GiB に届くまでの日数の予測（30日前以前で最も近い OK を基準にした傾き。基準が古すぎるときは予測しない）
- 警戒レベル（暫定）
- 早期警告と、同じ警告の再通知の抑制

ネットワークには出ない。書き込むのは `--output` を指定したときのその1ファイルだけ（既定は標準出力）。

## 使い方

```bash
python3 scripts/repo_size_budget.py observations.json \
  --as-of 2026-12-23T12:00:00+09:00 \
  [--allow-repo sadouninc/Sado-Investment-Lab] \
  [--previous previous-output.json] \
  [--output result.json]
```

- `--as-of` を省略すると現在時刻。タイムゾーンの無い時刻はエラー（終了コード 2）。
- 入力ファイルが JSON として読めない・`schema` が違う場合は終了コード 2。
- `--previous` が壊れていても止めない。その場合は `previous: "INVALID"` とし、警告は抑制しない（見逃さない側に倒す）。

## 入力 `repo-size-observations-v1`

```json
{
  "schema": "repo-size-observations-v1",
  "observations": [
    {
      "repo": "sadouninc/Sado-Investment-Lab",
      "observed_at": "2026-12-23T09:00:00+09:00",
      "size_kb": 123456,
      "status": "OK",
      "source": "github_api_repos_size"
    }
  ]
}
```

| 項目 | 内容 |
| --- | --- |
| `repo` | `owner/name` |
| `observed_at` | タイムゾーン付き ISO 8601（`Z` も可） |
| `size_kb` | 0 以上の整数、または `null` |
| `status` | `OK` / `FETCH_FAILED` / `FORBIDDEN` |
| `source` | 取得元（例 `github_api_repos_size`）。空は不可 |

不正な要素は捨てずに `rejected[]` に `{index, reason}` で数える。理由コードには入力の値を入れない（許可リスト外の repo の名前・値を漏らさないため）。理由コード: `not_an_object` / `invalid_repo` / `invalid_observed_at` / `invalid_status` / `missing_size_kb` / `invalid_size_kb` / `invalid_source`。

## 単位

- GitHub API の `size` は **KB（= 1024 バイト、KiB）** として扱う。
- 1GiB = 1,048,576 KB、1MiB = 1,024 KB。
- 出力は KiB の整数（`kib`）と MiB の小数1桁（`mib`）を併記する。

## 計算のルール

1. **同日重複**: 同じ repo・同じ **JST 日付** の観測は、最後の `OK`（`observed_at` の順）を採用する。採用しなかった観測は `duplicates_dropped` に数える。
2. **欠測**: `FETCH_FAILED` / `FORBIDDEN` / `OK` で `size_kb: null` の日は、**0 や「変化なし」にしない**。`missing_days[]` に `{jst_date, reason}`（`FETCH_FAILED` / `FORBIDDEN` / `NULL_SIZE`）で出す。同じ日に失敗が複数あるときは `observed_at` の順で最後の失敗の理由を使う（同時刻は入力順。入力の並び順には依存しない）。最初の観測の日から `as_of` の日までで観測自体が無い日は `NO_OBSERVATION`。
3. **変化なし**: 前の OK の日と同じ値だった OK の日は `unchanged_days[]` に出す。取得失敗の日とは別に数える。
4. **未来の観測**: `as_of` より後の観測は使わず、`future_excluded` に数える。
5. **増分** `delta_7d` / `delta_30d`: 最新の OK と、`as_of` の日の 7日前・30日前（その日以前で最も近い OK）との差。該当が無ければ `UNKNOWN`。理由は次の2つを区別する。基準の観測と実際の間隔（`span_days`）も出す。
   - `insufficient_history`: 基準日（`as_of` の JST 日付 − 7日 / 30日）以前に OK が1件も無い（履歴が短い）。
   - `stale_latest`: 基準日以前で最も近い OK が最新の OK そのもの（＝最新の OK の JST 日付が基準日以前で、窓の中に OK が無い）。このとき最新の OK は JST 日付で `as_of` の 7日以上前（時刻では 6日を超えて古い）なので、`state` は必ず `STALE`（2日超）。
6. **STALE**: 最新の OK が `as_of` より2日を超えて古ければ `state: "STALE"`。OK が1件も無ければ `state: "NO_DATA"`、レベル `UNKNOWN`。
7. **1GiB 到達予測** `projection_1gib`: 30日以上の履歴（30日前以前の OK）があるときだけ、`delta_30d` と同じ基準（30日前以前で最も近い OK）と最新の OK を結ぶ直線の傾きで日数を出す（`PROJECTED`、`method: "linear_base_30d_or_earlier"`、`days_to_target` は切り上げ）。判定の順番:
   1. 既に 1GiB 以上 → `ALREADY_REACHED`
   2. `delta_30d` が `UNKNOWN` → `UNKNOWN`（理由は `delta_30d` と同じ `insufficient_history` / `stale_latest`）
   3. 基準と最新の **JST 日付の差が 45日を超える**（30日の 1.5 倍、定数 `PROJECTION_MAX_BASE_GAP_DAYS`）→ `UNKNOWN`（`base_too_old`）。古い基準では直近の急増が薄まり早期警告が遅れるため、予測しない。このとき `PROJECTED_1GIB_WITHIN_90D` は出さない。45日ちょうどは予測する。
   4. 傾きが 0 以下 → `NOT_APPLICABLE`（`non_positive_growth`）
   5. それ以外 → `PROJECTED`

   3〜5 では、傾きの基準にした観測 `base`（`observed_at`・`jst_date`・`size`）、基準と最新の実際の間隔 `span_days`、`method` も出す。過去の値を補間・捏造しない。

## 警戒レベル（暫定）

**Lab の暫定の目安で、GitHub の強制上限ではない。** 値は #1677 の提案値で、`scripts/repo_size_budget.py` の `LEVEL_THRESHOLDS_KIB` 1か所にまとめている。

| レベル | 条件（最新の OK の容量） | 意味 |
| --- | --- | --- |
| `NORMAL` | 0.5GiB 未満 | 通常 |
| `CAUTION` | 0.5GiB 以上 | 注意 |
| `ANALYZE` | 1GiB 以上 | 原因分析・容量計画 |
| `REDESIGN_SOON` | 4GiB 以上 | 5GiB に近づく前の設計見直し |

## 警告と再通知の抑制

警告の種類（`warnings[]`、各要素に `repo`・`kind`・`level`・`suppressed`）:

- `ALERT_LEVEL`: レベルが `NORMAL` 以外
- `RAPID_GROWTH_7D`: 7日増分が 50MiB 以上（早期警告）
- `PROJECTED_1GIB_WITHIN_90D`: 1GiB 到達予測が 90日以内（早期警告）

`--previous` に前回の出力を渡すと、同じ（`repo`・`kind`・`level`）の警告は `suppressed: true` になる。レベルが上がった、または新しい種類の警告は抑制しない。`active_warning_count` は抑制されていない警告の数。

## 公開・非公開の分離

- 出力に出す repo は許可リスト（既定は `sadouninc/Sado-Investment-Lab` だけ、`--allow-repo` で指定）に限る。照合は大文字小文字を区別せず、出力には許可リスト側の表記を使う。
- 許可リスト外の観測は、名前・値を一切出さず、件数 `counts.excluded_non_public` だけを出す。前回の出力に許可リスト外の repo の警告があっても使わず、出力にも出さない。

## 出力 `repo-size-budget-v1`（主な項目）

| 項目 | 内容 |
| --- | --- |
| `as_of` | 基準時刻 |
| `units` / `thresholds` | 単位の前提と暫定閾値（`projection_max_base_gap_days` を含む。`note` に「GitHub の強制上限ではない」） |
| `counts` | `input` / `rejected` / `future_excluded` / `excluded_non_public` |
| `rejected[]` | `{index, reason}` |
| `previous` | `NOT_PROVIDED` / `USED` / `INVALID` |
| `repos[]` | repo ごとの `state`・`latest`・`level`・`delta_7d`・`delta_30d`・`projection_1gib`・`duplicates_dropped`・`missing_days`・`unchanged_days`・`warnings` |
| `active_warning_count` | 抑制されていない警告の数 |

## 出力の変更点（#1684、❤️レイ P3 の反映）

`schema` 名は `repo-size-budget-v1` のまま据え置く。理由: まだ出力の利用者がいない（取得・保存・日次実行は後続 slice）。既存の項目は消しておらず、増えたのは項目と理由コードだけ。

| 変更 | 内容 |
| --- | --- |
| `projection_1gib.method` | `linear_recent_30d` → `linear_base_30d_or_earlier`（基準は「ちょうど30日前」ではなく「30日前以前で最も近い OK」なので名前を実態に合わせた） |
| `projection_1gib.base` / `span_days` | 追加。`PROJECTED`・`NOT_APPLICABLE`・`UNKNOWN`（`base_too_old`）で、傾きの基準にした観測と実際の間隔を出す |
| `projection_1gib.reason: "base_too_old"` | 追加。基準と最新の JST 日付の差が 45日を超えるとき（P3-1） |
| `delta_7d` / `delta_30d` / `projection_1gib` の `reason: "stale_latest"` | 追加。最新の OK が窓の基準日以前にあるとき。`insufficient_history` と区別する（P3-3） |
| `thresholds.projection_max_base_gap_days` | 追加（45） |
| `missing_days[].reason` | 値の種類は同じ。同じ日に失敗が複数あるとき、入力順ではなく `observed_at` 順で最後の失敗を使う（P3-2） |

既存の `NOT_APPLICABLE`（傾き 0 以下）・`ALREADY_REACHED`・履歴不足（`insufficient_history`）の判定は変えていない。ただし基準が 45日を超えて古い場合は、傾きが 0 以下でも `NOT_APPLICABLE` ではなく `UNKNOWN`（`base_too_old`）にする（古い基準では「増えていない」とも言えないため、早期警告を止める方向の断定を避ける）。

## 現行ツリーの内訳（#1685、#1677 計測案 2 の計算部分）

実装: `scripts/repo_tree_breakdown.py`、テスト: `tests/test_repo_tree_breakdown.py`（一時ディレクトリの小さな git リポジトリの合成データのみ）。

容量が増えたときに「何が増えたか」を答えるため、**ある commit が指すツリーのファイル（blob）の大きさの内訳** を出す。

> **測定量が違う**: ここで測るのは `current_tree_blob_bytes`（その commit のファイルの合計バイト数）。上の `repo-size-budget-v1` が使う GitHub API の `size`（圧縮後の全履歴を含む repo の大きさ）や、Git 全履歴の大きさ（git-sizer・count-objects 相当）とは **別の値** で、足し引きや比較をしない。

```bash
python3 scripts/repo_tree_breakdown.py \
  [--repo-root .] [--ref HEAD] [--top 20] \
  [--compare previous-breakdown.json] \
  [--output breakdown.json]
```

- `git ls-tree -r -l` 相当でファイルとサイズを読む。**作業ツリーの未 commit ファイル（変更・未追跡・ステージだけ）は数えない。** submodule（commit エントリ）はサイズ不明として `submodule_count` に件数だけ数える。
- git が無い・リポジトリでない・ref が commit に解決できない・`-` で始まる ref は終了コード 2。メッセージにパスや ref の中身を出さない。
- ネットワークに出ない。ローカルの git を読み取りだけで呼ぶ。書き込みは `--output` の1ファイルだけ（既定は標準出力）。ファイルの削除・移動・LFS 移行・履歴書換え・GC はしない。
- **対象は公開 Lab を想定する。非公開 repo に対して実行した結果（パス名を含む）を公開側に保存・コミットしない。**

### 出力 `repo-tree-breakdown-v1`

| 項目 | 内容 |
| --- | --- |
| `ref` | 解決した commit SHA |
| `measured_quantity` / `measured_note` | `current_tree_blob_bytes` と、別の測定量である旨 |
| `total` / `file_count` / `submodule_count` | 合計（`bytes`・`kib`・`mib` 小数1桁）、ファイル数、submodule 数 |
| `by_top_dir[]` | 最上位ディレクトリ別（ルート直下のファイルは `(root)`）の `dir`・合計・`files`。大きい順（同じ大きさは名前順） |
| `by_extension.top[]` / `.other` | 拡張子別（小文字。拡張子なし・`.gitignore` のようにドットで始まるだけの名前は `(none)`）の上位 `--top` 件と、残りをまとめた「その他」（合計・`files`・`extensions` 種類数） |
| `largest_files[]` | 大きい順の上位 `--top` 件（`path`・大きさ） |
| `size_warnings[]` | 1ファイルが 50MiB を超えると `WARN_OVER_50MIB`、100MiB を超えると `OVER_100MIB_GIT_LIMIT`（大きい方の1つだけ）。閾値は `SIZE_WARNING_THRESHOLDS` の1か所。GitHub の通常 Git の制約に合わせた目安で、**課金・強制上限の判定ではない** |
| `generated_like` | パスの規則（`GENERATED_LIKE_RULES` の1か所: `data/**/*.json`、`*.sqlite`、`*.db`、`site/**`）に当たったファイルの合計・件数と規則ごとの内訳。上から順に最初に当たった規則で1回だけ数える。拡張子は小文字にそろえて見る。**規則に当たらないものを推測で生成物と呼ばない** |
| `compare` | 下記 |

### 前回との比較 `--compare`

- `compare.status`: `NOT_PROVIDED`（指定なし）/ `USED` / `INVALID`（前回が読めない・schema が違う・形が壊れている。このときも本体は出す）。
- `USED` のとき: `previous_ref`・`same_ref`、合計の差（`total.change`・`files_change`）、最上位ディレクトリ別と拡張子別の差分（`status`: `OK` / `ADDED` / `REMOVED`、増加の大きい順）。
- 拡張子は上位 N しか出力に残らないので、前回「その他」にまとめられていた拡張子は `PREVIOUS_UNKNOWN`、今回「その他」にまとめられた拡張子は `CURRENT_UNKNOWN` とし、**0 や削除とみなさない**（差分を出さず末尾に並べる）。

## 範囲外（後続 slice）

GitHub API の呼び出し、データの保存先、workflow・日次実行、日報への組み込み、通知、Actions・LFS・AI 読込負荷の計測（#1677 計測案 2〜4）、大ファイルの走査、削除・履歴書換え・GC・LFS 移行・課金・権限変更。

投資判断・売買推奨ではない。
