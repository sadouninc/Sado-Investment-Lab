"""Full-market pullback / rebound screener prototype (#1319 slice M2).

担当: 🪐ソラ（SORA_SCHEDULED）／設計: docs/design/full-market-rebound-screener.md 4.1〜4.5

Scope of this package (M2):

* ``universe``      — listed-company master rows -> target universe + exclusion reasons
* ``fetch_jquants`` — J-Quants V2 fetch boundary (fake-client testable; no network in tests)
* ``metrics``       — per-security metric groups (drawdown / rebound / relative / volume /
                      liquidity / risk), reusing ``swing_recovery_context`` and
                      ``swing_relative_returns``
* ``report``        — run record (counts, exclusions, sectors, watch split, freshness),
                      candidate split and fail-closed private output writing

Boundaries (M1 3.2 / handoff 7533892662):

* Synthetic data only in tests. Real J-Quants data is never committed, published or
  uploaded as an artifact; real runs wait for 👑Owner decisions O-1 / O-4 / O-5.
* Output has no default location and refuses public repository paths.
* Wording stays at "候補" / "観察". No order, recommendation or BUY/SELL/HOLD output.
"""

DISCLAIMER_JA = "価格データから機械的に作った候補・観察の記録。投資判断・売買の助言ではない。"
