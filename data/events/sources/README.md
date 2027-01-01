# Event Collector Inputs

These files are deterministic, reviewable inputs for `scripts/event_calendar_collector.py`.

Supported filenames/categories:

- `earnings.json`
- `economic.json`
- `policy.json`
- `market_calendar.json`
- `company.json`

Each file uses:

```json
{
  "as_of": "2026-08-08",
  "coverage_confirmed": false,
  "events": [
    {
      "title": "Example event",
      "scheduled_at": "2026-08-08T15:00:00+09:00",
      "timezone": "Asia/Tokyo",
      "source_url": "official source URL"
    }
  ]
}
```

`as_of` is the YYYY-MM-DD date for which the upstream category was verified. It must match the Morning collector's requested `--as-of` date before the collector accepts the source's `coverage_confirmed: true`; missing, older, future, or otherwise mismatched source dates remain unconfirmed. Valid events may be preserved as evidence, but incomplete coverage must never become `empty_confirmed`.

**market_calendar だけの例外（#1882、#1247 D6 の選択肢 C）:** 東証の休業日・取引最終日・SQ日は年単位で先に決まるので、`market_calendar` の `coverage_confirmed: true` は「その日を確かめた」ではなく「`as_of` から `period_end` までの期間を網羅した」という宣言として読む。収集器は `as_of` ≤ `--as-of` ≤ `period_end` のとき（かつ malformed の予定が無いとき）だけ受け入れる。`period_end` が無い・読めない、`as_of` が無い・不正・`--as-of` より未来、`period_end` を過ぎた、のどれでも網羅とは見なさない（同じ日の `as_of` でも `period_end` は要る）。臨時の休場は事前に分からないので、ここでの「網羅」は「`as_of` の時点で公表済みの分」の意味。他の4区分は今までどおり同じ日の `as_of` が要る。

`coverage_confirmed: true` is a strong assertion: it means the upstream import/collector checked the category sufficiently for the target date. Do not set it merely because the file was generated successfully.

The aggregator never converts a missing source into confirmed empty coverage. If all five categories explicitly confirm coverage and contain no events, only then may the canonical calendar contain `empty_confirmed: true`.

## 収録対象期間の終わり `period_end`（任意・#1644）

各ファイルの最上位に任意キー `"period_end": "YYYY-MM-DD"` を置ける。意味は「このファイルは、この日までの予定を入れる対象にした」。

- **網羅の保証ではない。** `coverage_confirmed`（その日の予定を十分に確かめたという強い主張）とは別物で、`period_end` を書いても `coverage_confirmed` は変えない。収集器の `coverage`・`empty_confirmed` の判定にも使わない。
- **ただし `market_calendar` だけは例外（#1882）。** `coverage_confirmed: true` のとき、`period_end` は「網羅を宣言した期間の終わり」になり、`--as-of` が `period_end` を過ぎたら網羅とは見なさない（上の `as_of` の説明を参照）。`period_end` を書いただけで網羅になることは無い（`coverage_confirmed: false` なら今までどおり不可）。
- 収集器は各ソースの値を `collector_diagnostics[].period_end` に、カテゴリごとの値を `period_end_by_category` に出す。同じカテゴリに複数ファイルがあれば最も早い日付を採り、1つでも値が無いファイルがあればそのカテゴリは `null`（不明。「期限なし」「問題なし」とは読まない）。
- 形式が `YYYY-MM-DD` でない値（`"2027-3-31"`、数値、`null` など）は `null` として扱い、理由を `collector_diagnostics[].period_end_error` に残す。収集は止めない。
- 収集器の `--as-of` を基準に、`period_end` が過ぎていれば `PERIOD_ENDED`（この日より後の予定はファイルに無い）、30日以内なら `PERIOD_ENDING_SOON`（`days_left` に残り日数）を `period_end_warnings` に出す。朝のデータの events はこれをそのまま載せ、`reason` に日本語で1文足す。events の status（OK / PARTIAL / MISSING / STALE）は変えない。

## 銘柄ごとの確認結果 `security_checks`（任意・#1967）

各ファイルの最上位に任意キー `security_checks`（リスト）を置ける。「この銘柄の次の日付を、いつ・どこで確かめ、何が分かったか」を1銘柄1行で残す。まずは `earnings.json`（決算発表の予定）で使う。

```json
"security_checks": [
  {"code": "6622", "result": "DATE_NOT_POSTED", "checked_at": "2027-01-01T06:42:00+09:00",
   "source_url": "https://www.daihen.co.jp/ir/library/calendar.html", "note": "任意の短い文"}
]
```

- `result` は次の3つだけ。
  - `DATE_POSTED` — 次の日付が掲載されていた。**日付そのものは従来どおり `events` に書く**（ここには書かない）。
  - `DATE_NOT_POSTED` — ページは読めたが、次の日付はまだ載っていなかった。**「決算が無い」「予定なしと確定」ではない。**
  - `UNREACHABLE` — 開こうとしたが読めなかった（`source_url` には試した URL を書く）。
- **載っていない銘柄は「この回は見ていない」＝不明。** 「未掲載」とも「取得不能」とも読まない。
- `checked_at` はタイムゾーン付きの ISO 8601（`+09:00` や `Z`）。`source_url` は `https`。`note` は任意の文字列。
- 日付を推定で埋めない。確かめた事実だけを書く。
- 購入前リスクチェックの索引（`scripts/risk_check/build_security_risk_index.py`）は、銘柄ごとの `coverage["events:<名前>"]` に `security_check`（`result`・`checked_at`・`source_url`・`note`）を足す。同じ銘柄が複数行あれば `checked_at` が最も新しい行（同時刻ならファイルで後の行）。形式に合わない行は捨て、情報源の行に `security_checks_valid`／`security_checks_invalid`（件数）を出す。リストでなければ、どの銘柄にも付けず `security_checks_error` を出す。索引に元から無い銘柄は、この行だけでは索引に足されない。
- `security_checks` は `security_confirmed`（`confirmed_security_codes`、#1636）・`upcoming`・情報源の status（OK/STALE/…）・`coverage_confirmed` を変えない。

## 発表予定時刻 `scheduled_at`（任意・#1971）

銘柄に結び付くイベント（まずは `earnings.json` の決算発表）の行には、`date` に加えて `scheduled_at` を書ける。

- **会社が時刻まで示した場合だけ**書く（例: 会社IR の「15:30 発表予定」→ `"scheduled_at": "2027-01-29T15:30:00+09:00"`）。「15:30予定」などの元の表記は `source_note` に残す。
- 時刻が示されていなければ `date` だけにする。**推定や慣例の時刻で埋めない。**
- タイムゾーン付きの ISO 8601（`+09:00` や `Z`）で書く。`date` と両方書くときは、`scheduled_at` の日本時間の日付を `date` と同じ日にする。
- 購入前リスクチェックの索引（`scripts/risk_check/build_security_risk_index.py`）では、`upcoming` の項目に **`event_scheduled_at`**（日本時間に直した値）として届く。会社の「予定」の時刻であり、確定した発表時刻ではない。取得日時（`fetched_at`）とは別のキー。
- 書き方は **`YYYY-MM-DDTHH:MM:SS+09:00`**（秒まで。オフセットは `+09:00` か `Z`）に揃える。`earnings.json` は CI の契約テスト（`tests/test_event_sources_earnings.py`、#1974）でこの形式・`date` との日の一致・`null` や空文字でないことを確かめるので、外れると PR が落ちる。時刻が無ければキー自体を書かない。
- 形式に合わない値（タイムゾーンなし・日付だけ・`date` と日が違う・文字列でない・`null`）は、イベントは従来どおり載せて時刻だけを付けず、情報源の行に `scheduled_at_invalid`（件数）を出す。

## Source policy

Prefer official exchange/regulator/central-bank/government calendars and official company IR sources. Structured public data or human-reviewed imports may be used when stable official automation is unavailable. Preserve provenance (`source_url`, source identifier, timezone, security/company metadata) rather than copying article prose.

The reviewed source files are checked by `tests/test_event_sources_contract.py`: `source_url` must be `https` on one of `www.boj.or.jp`, `www.jpx.co.jp`, `www.stat.go.jp` (JP, `Asia/Tokyo`) or `www.federalreserve.gov`, `www.bls.gov` (US, `America/New_York`), and `date` must fall within the E1 period 2026-12-01 to 2027-06-30. Adding another host or changing the period is a contract change routed via 🎐リン.

This directory is an ingestion boundary, not a news archive. Do not store secrets or brokerage credentials here.
