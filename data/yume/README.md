# data/yume — 💰ユメ 仮想運用の公開データ

`.github/workflows/yume-daily.yml`（#1530 E3）が書く場所。手で編集しない。

- `summary.json` — 公開用の要約（`yume-summary-v1`、`data/contracts/yume-summary-v1.schema.json`）。日々の評価額・現金比率・累計損益率・TOPIX（1306）比較・注文ごとの状態と約定日・約定数量・保有銘柄ごとの損益率・注記・計算に使った日足の最終日。
- `decisions.json` — #1531 の判断記録を正規化したもの（`yume-decisions-v1`、E1 の出力）。市場の価格は含まない。

日足（OHLC）と約定の明細（約定値・約定代金・取得単価・銘柄ごとの評価額）は公開しない（👑Owner 判断 案A、取得元の規約 #1253 が未決）。明細つき台帳は非公開リポジトリ側で作る。

仮想運用であり、実資金・実発注・投資助言ではない。配当・税は未計上。
