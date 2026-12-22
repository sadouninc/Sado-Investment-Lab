# リポジトリ容量の予算（repo-health-budget）— 計算部分 v1

担当: 🪐ソラ（SORA_SCHEDULED）。Work Contract: #1681（親 #1677、🌙ルナ提案・👑Owner 承認）。
実装: `scripts/repo_size_budget.py`、テスト: `tests/test_repo_size_budget.py`（合成データのみ）。

この文書は #1677 計測案 1 のうち **計算部分だけ** の契約を書く。GitHub API の呼び出し、観測値の保存先、日次実行、通知、日報への組み込みは後続 slice で決める（workflow を含むため👑Owner への事前報告が要る）。本 slice では実データのファイルを追加しない。

## 何をするか

リポジトリ容量の観測履歴（GitHub API の `size`）から、次を **機械的に** 出す。

- 7日・30日の増分
- 1GiB に届くまでの日数の予測（直近30日の傾き）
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
2. **欠測**: `FETCH_FAILED` / `FORBIDDEN` / `OK` で `size_kb: null` の日は、**0 や「変化なし」にしない**。`missing_days[]` に `{jst_date, reason}`（`FETCH_FAILED` / `FORBIDDEN` / `NULL_SIZE`）で出す。最初の観測の日から `as_of` の日までで観測自体が無い日は `NO_OBSERVATION`。
3. **変化なし**: 前の OK の日と同じ値だった OK の日は `unchanged_days[]` に出す。取得失敗の日とは別に数える。
4. **未来の観測**: `as_of` より後の観測は使わず、`future_excluded` に数える。
5. **増分** `delta_7d` / `delta_30d`: 最新の OK と、`as_of` の日の 7日前・30日前（その日以前で最も近い OK）との差。該当が無ければ `UNKNOWN`（理由 `insufficient_history`）。基準の観測と実際の間隔（`span_days`）も出す。
6. **STALE**: 最新の OK が `as_of` より2日を超えて古ければ `state: "STALE"`。OK が1件も無ければ `state: "NO_DATA"`、レベル `UNKNOWN`。
7. **1GiB 到達予測** `projection_1gib`: 30日以上の履歴（30日前以前の OK）があるときだけ、30日前の基準の OK と最新の OK を結ぶ直線の傾きで日数を出す（`PROJECTED`、`days_to_target` は切り上げ）。傾きが 0 以下なら `NOT_APPLICABLE`（`non_positive_growth`）、履歴不足なら `UNKNOWN`、既に 1GiB 以上なら `ALREADY_REACHED`。過去の値を補間・捏造しない。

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
| `units` / `thresholds` | 単位の前提と暫定閾値（`note` に「GitHub の強制上限ではない」） |
| `counts` | `input` / `rejected` / `future_excluded` / `excluded_non_public` |
| `rejected[]` | `{index, reason}` |
| `previous` | `NOT_PROVIDED` / `USED` / `INVALID` |
| `repos[]` | repo ごとの `state`・`latest`・`level`・`delta_7d`・`delta_30d`・`projection_1gib`・`duplicates_dropped`・`missing_days`・`unchanged_days`・`warnings` |
| `active_warning_count` | 抑制されていない警告の数 |

## 範囲外（後続 slice）

GitHub API の呼び出し、データの保存先、workflow・日次実行、日報への組み込み、通知、Actions・LFS・AI 読込負荷の計測（#1677 計測案 2〜4）、大ファイルの走査、削除・履歴書換え・GC・LFS 移行・課金・権限変更。

投資判断・売買推奨ではない。
