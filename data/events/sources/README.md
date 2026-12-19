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

`coverage_confirmed: true` is a strong assertion: it means the upstream import/collector checked the category sufficiently for the target date. Do not set it merely because the file was generated successfully.

The aggregator never converts a missing source into confirmed empty coverage. If all five categories explicitly confirm coverage and contain no events, only then may the canonical calendar contain `empty_confirmed: true`.

## 収録対象期間の終わり `period_end`（任意・#1644）

各ファイルの最上位に任意キー `"period_end": "YYYY-MM-DD"` を置ける。意味は「このファイルは、この日までの予定を入れる対象にした」。

- **網羅の保証ではない。** `coverage_confirmed`（その日の予定を十分に確かめたという強い主張）とは別物で、`period_end` を書いても `coverage_confirmed` は変えない。収集器の `coverage`・`empty_confirmed` の判定にも使わない。
- 収集器は各ソースの値を `collector_diagnostics[].period_end` に、カテゴリごとの値を `period_end_by_category` に出す。同じカテゴリに複数ファイルがあれば最も早い日付を採り、1つでも値が無いファイルがあればそのカテゴリは `null`（不明。「期限なし」「問題なし」とは読まない）。
- 形式が `YYYY-MM-DD` でない値（`"2027-3-31"`、数値、`null` など）は `null` として扱い、理由を `collector_diagnostics[].period_end_error` に残す。収集は止めない。
- 収集器の `--as-of` を基準に、`period_end` が過ぎていれば `PERIOD_ENDED`（この日より後の予定はファイルに無い）、30日以内なら `PERIOD_ENDING_SOON`（`days_left` に残り日数）を `period_end_warnings` に出す。朝のデータの events はこれをそのまま載せ、`reason` に日本語で1文足す。events の status（OK / PARTIAL / MISSING / STALE）は変えない。

## Source policy

Prefer official exchange/regulator/central-bank/government calendars and official company IR sources. Structured public data or human-reviewed imports may be used when stable official automation is unavailable. Preserve provenance (`source_url`, source identifier, timezone, security/company metadata) rather than copying article prose.

The reviewed source files are checked by `tests/test_event_sources_contract.py`: `source_url` must be `https` on one of `www.boj.or.jp`, `www.jpx.co.jp`, `www.stat.go.jp` (JP, `Asia/Tokyo`) or `www.federalreserve.gov`, `www.bls.gov` (US, `America/New_York`), and `date` must fall within the E1 period 2026-12-01 to 2027-06-30. Adding another host or changing the period is a contract change routed via 🎐リン.

This directory is an ingestion boundary, not a news archive. Do not store secrets or brokerage credentials here.
