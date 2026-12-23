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

## 日報用の要約（#1704、#1677 計測案 5「日報は簡潔な状態と異常」の要約部分）

実装: `scripts/repo_health_digest.py`、テスト: `tests/test_repo_health_digest.py`（S1〜S4 の計算関数に合成データを通した fixture のみ）。

S1〜S4 の4つの計算 CLI の **保存済み出力** を読み、開発日報（#1208）にそのまま貼れる短い「状態と異常」の要約にする。各 CLI の計算・閾値・出力形式は変えない（読むだけ）。

```bash
python3 scripts/repo_health_digest.py --as-of 2026-12-23T21:00:00+09:00 \
  [--size repo-size-budget.json] [--tree repo-tree-breakdown.json] \
  [--read-load issue-read-load.json] [--actions actions-usage.json] \
  [--output digest.md] [--json-output digest.json]
```

- 入力はすべて任意。`--as-of`（タイムゾーン付き ISO 8601）は必須で、無い・タイムゾーンが無いときは終了コード 2。
- ネットワークに出ない。書き込むのは `--output`（Markdown。既定は標準出力）と `--json-output` だけ。
- 入力の1つが INVALID でも、他の入力は出す（終了コード 0）。

### 入力ごとの状態

| 状態 | 条件 | 表示 |
| --- | --- | --- |
| `OK` | 読めて、基準時刻が `--as-of` から 48 時間未満前 | 値を出す |
| `NOT_PROVIDED` | 指定なし | 「未計測」。0 や「正常」にしない |
| `INVALID` | 下の理由コード | `INVALID（理由コード）` |
| `STALE` | 基準時刻が `--as-of` の 48 時間以上前（定数 `STALE_AFTER` の1か所） | 値は出し、先頭に「【古い: 基準 …】」 |

- 基準時刻: 容量・Actions は出力の `as_of`、読込負荷は `as_of_jst`（日付だけなので **その JST 日付の 00:00** とみなす。古さを短く見積もらない側）。
- ツリー（`repo-tree-breakdown-v1`）は基準時刻を持たないので、`ref` の短縮 SHA と「基準時刻なし」を出し、STALE の判定はしない（JSON の `reason` は `no_source_as_of`）。
- INVALID の理由コード: `unreadable`（読めない）/ `invalid_json` / `wrong_schema`（オブジェクトでない・`schema` が違う）/ `missing_field`（要約に必要な項目が無い・形が違う）/ `future_as_of`（基準時刻が `--as-of` より後）。

### 出すもの（入力ごとに1行）

| 入力 | 出すもの |
| --- | --- |
| 容量 | `repos[]` の repo ごとに `level`・`latest` の MiB・`delta_7d`（取れなければその `reason`）、`state` が OK 以外ならその状態、**抑制されていない** 警告の種類。抑制された警告（`suppressed: true`）は件数だけ。`counts.excluded_non_public` は件数だけ |
| ツリー | 短縮 SHA・`total` の MiB・`size_warnings` の件数（パスは出さない）・`compare.status` が `USED` なら合計の差 |
| 読込負荷 | `heaviest_first` の上位 3 件の Issue 番号・文字数・コメント数、`broadcast_head.after_head` がある Issue のその件数、`invalid[]` の件数。概算トークンは出さない |
| Actions | 全 workflow の直近 7 日の失敗を **分子/分母** で（分母 0 は「率は不明」。0% にしない）、残っている artifact（`size_in_bytes.not_expired`）の MiB（`artifacts` が null なら「未計測」）、`invalid[]` の件数 |

先頭の1行が総括で、異常があれば「要確認: …」、無ければ「異常なし」。**未計測の入力があるときは「異常なし（未計測: …）」と書き、「異常なし」だけで終わらせない。** 4入力すべて計測済みで異常が無いときは「異常なし（4項目すべて計測済み）」。正常時の Markdown は総括を含めて 5 行。

### 異常（`anomalies[].kind`）

| kind | 条件 |
| --- | --- |
| `INPUT_INVALID` | 入力が INVALID（`detail` に理由コード） |
| `INPUT_STALE` | 入力が STALE |
| `SIZE_WARNING` | 容量の抑制されていない警告（`detail` に種類、`repo`） |
| `SIZE_REPO_STALE` / `SIZE_REPO_NO_DATA` | 容量の repo の `state` が `STALE` / `NO_DATA` |
| `TREE_SIZE_WARNING` | ツリーの `size_warnings` が1件以上（`count`） |
| `PARTIAL_INVALID` | 読込負荷・Actions の入力の中に INVALID のファイルがある（`count`） |
| `TREE_COMPARE_INVALID` | ツリーの `compare.status` が `INVALID`（前回出力が読めず前回比が不明。`NOT_PROVIDED` は異常にしない）（#1707） |
| `BROADCAST_HEAD_NOT_FOUND` | 読込負荷のある issue の `broadcast_head.status` が `NOT_FOUND`（マーカーはあるが対応コメントがない。`issue` は番号。`ABSENT`・`FOUND` は異常にしない）（#1707） |

抑制された容量の警告は異常に入れない。

### 出力 `repo-health-digest-v1`

`as_of`、`stale_after_hours`（48）、`inputs`（`size` / `tree` / `read_load` / `actions` ごとに `state`・`reason`・`source_as_of`・`source_file`）、`anomalies[]`、`summary_line`（Markdown の総括と同じ文）、`note`。Markdown と JSON は同じ判定から作る。

### 公開・非公開の分離

- 出す repo 名は容量の `repos[]`（S1 の許可リストを通ったもの）だけ。許可リスト外は `excluded_non_public` の件数だけ。
- ツリーのパス（`largest_files`・`size_warnings`）、コメント本文・ユーザー名、workflow・artifact の名前は出さない。
- `source_file` はファイル名だけで、ディレクトリは出さない。レベル名・理由コードなどは英数字と `_` の短いコードに限り、それ以外は `unknown` と出す（入力の文章をそのまま出さない）。
- **非公開 repo に対して実行した S1〜S4 の結果を入力にした要約を、公開側に貼らない。**

## 観測の作成（S6、#1709、#1677 計測案 1 の「取得結果 → 観測1件」の変換部分）

実装: `scripts/repo_size_observe.py`、テスト: `tests/test_repo_size_observe.py`（合成データのみ）。

`GET /repos/{owner}/{repo}` の応答を **保存した JSON**（または取得失敗の事実）から `repo-size-observations-v1` の観測1件を作り、任意の既存履歴に足した文書を出す。API は呼ばない（取得・保存先・日次実行は後続 slice）。

```bash
python3 scripts/repo_size_observe.py --repo sadouninc/Sado-Investment-Lab \
  --observed-at 2026-12-24T09:00:00+09:00 \
  (--response repos-response.json | --fetch-status FETCH_FAILED|FORBIDDEN) \
  [--history observations.json] [--allow-repo owner/name] [--output observations.json]
```

- ネットワークに出ない。書き込むのは `--output` の1ファイルだけ（既定は標準出力）。エラーで止まるときは何も書かない。
- `--output` は、出力先と同じディレクトリの一時ファイルに書いてから `os.replace` で置き換える（#1711）。成功時も失敗時も一時ファイルは残らない。`--output` を `--history` と同じパスにしても、書き込みや置き換えが途中で失敗したときは元の履歴がバイト単位でそのまま残る。
- 一時ファイルは `flush` と `os.fsync` をしてから置き換える（電源断などで空・途中のファイルにならないように。#1713）。ディレクトリの fsync はしない。
- 置き換え後の `--output` の権限: 既存ファイルがあればその権限ビットを保つ。無ければ `0o666 & ~umask`（通常 0644）（#1713）。
- `--output` にはシンボリックリンクを使えない。リンクだった場合は置き換えずに `ERROR: output_unwritable`・終了コード 2 で止め、リンクもリンク先も変えない（#1713、fail closed）。
- 出力先のディレクトリが無い・書けない・`fsync` や権限設定・置き換えに失敗したときは、標準エラーに `ERROR: output_unwritable` だけを出して終了コード 2（トレースバック・パス・repo 名は出さない）。
- 終了コード 2（何も書かない）: `--repo`・`--observed-at`（タイムゾーン付き ISO 8601）が無い・不正、`--response` と `--fetch-status` の両方・どちらも無し、`--repo` が許可リスト外、応答の `full_name` が別の repo、容量はあるが `full_name` が無い（照合できない）、既存履歴が壊れている、`--output` に書けない（`output_unwritable`）。
- 許可リストは S1 の `repo_size_budget.DEFAULT_ALLOWED_REPOS`（`--allow-repo` で置き換え）。許可リスト外のときも、標準エラーには理由コードだけを出し repo 名を出さない。
- 観測は必ず5項目（`repo`・`observed_at`・`size_kb`・`status`・`source: github_api_repos_size`）だけ。応答の `private`・`owner`・URL など他の値は出さない。`repo` は許可リスト側の表記、`observed_at` は指定した文字列の前後の空白を除いた値（それ以外は変えない）、`size_kb` は応答の `size`（KB = KiB）を変換しない。

| 入力 | 観測 | 標準エラー |
| --- | --- | --- |
| 応答の `size` が 0 以上の整数・`full_name` が一致（大文字小文字は無視） | `status: OK`、`size_kb: size` | なし |
| 応答が読めない / JSON でない / オブジェクトでない / `size` が無い / `size` が整数でない・負 | `status: FETCH_FAILED`、`size_kb: null` | `FETCH_FAILED: unreadable` / `invalid_json` / `not_an_object` / `missing_size` / `invalid_size` |
| `--fetch-status FETCH_FAILED` / `FORBIDDEN` | その `status`、`size_kb: null` | なし |

- 既存履歴（`--history`）: 読めない（`history_unreadable`）・JSON でない（`history_invalid_json`）・`schema` が違う（`history_wrong_schema`）・`observations` が配列でない（`history_observations_not_array`）ときは終了コード 2。既存の観測と他の項目は並び・値を変えず、不正な要素も消さない（判定は S1 の `rejected[]`）。
- 冪等: 同じ repo（大文字小文字を無視）・同じ `observed_at`（表記が違っても時刻として同一）の観測が既にあれば追加しない。終了コード 0、出力は入力と同じ観測列、標準エラーに `SKIPPED: already_observed`。
- 取得失敗も観測として残すので、S1 ではその日が `missing_days[]` に `FETCH_FAILED` / `FORBIDDEN` として出る（0 や「変化なし」にならない）。
- **非公開 repo の応答から作った観測を、公開側の履歴に入れない。**

## 範囲外（後続 slice）

GitHub API の呼び出し、データの保存先、workflow・日次実行、日報への組み込み、通知、Actions・LFS・AI 読込負荷の計測（#1677 計測案 2〜4）、大ファイルの走査、削除・履歴書換え・GC・LFS 移行・課金・権限変更。

投資判断・売買推奨ではない。
