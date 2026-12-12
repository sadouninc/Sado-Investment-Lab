# 💰ユメ 仮想運用 契約 v1（yume-virtual-trading-v1）

関連: [Epic #1530](https://github.com/sadouninc/Sado-Investment-Lab/issues/1530) ／ [台帳 #1531](https://github.com/sadouninc/Sado-Investment-Lab/issues/1531) ／ [研究依頼 #1532](https://github.com/sadouninc/Sado-Investment-Lab/issues/1532) ／ [ユメのプロファイル](../process/agent-profiles/yume.md) ／ 🌙ルナ提案 [#1144 7645549870](https://github.com/sadouninc/Sado-Investment-Lab/issues/1144#issuecomment-7645549870)・[7645580094](https://github.com/sadouninc/Sado-Investment-Lab/issues/1144#issuecomment-7645580094)

この文書は、💰ユメの仮想運用の**記録の書き方**と、**約定・損益の計算ルール**の正本。ユメの判断の良し悪しを後から分析できること、第三者が当時の情報で再現できることを目的にする。

## 1. 前提

| 項目 | 値 |
| --- | --- |
| 初期仮想資金 | 4,000,000 円（現金） |
| 運用期間 | 運用開始（§3 の `START` 記録）から 2 年 |
| 目標 | 2 年で 1 億円以上を目指す。**目標であり保証ではない**。目標のために無謀な取引を強制しない |
| 対象 | 東証上場の株式・ETF（現物の買い・売りのみ。信用・空売り・デリバティブは v1 では対象外） |
| 比較の基準 | TOPIX 連動 ETF（1306）の価格。同じ日に同じ金額を入れた場合と比べる |
| 実資金・実発注 | **しない**。追加費用もかけない |
| 👑Owner の実資産 | 参照しない・書かない。ユメの台帳と Owner の資産は完全に分ける |

## 2. 時刻の正

- 判断の時刻は、#1531 の **GitHub のコメント作成時刻（`created_at`、サーバー時刻）** を正とする。本文に書いた時刻ではない。
- 判断に使った情報は、すべてこの時刻より前に入手できたものでなければならない（`information[].as_of` と `fetched_at` を書く）。それより後の情報を使った判断は、収集時に `LOOKAHEAD_SUSPECT` として約定の対象から外す。
- 編集されたコメント（`updated_at` が `created_at` と違う）は `EDITED` として約定の対象から外し、最初に取り込んだ版を保存する。訂正は新しいコメントで行う（§3 `CORRECTION`）。

## 3. 記録の種類（1コメント = 1ブロック）

コメントには、次の形の JSON ブロックを1つだけ入れる（前後に説明文を書いてよい）。

````text
```yume-decision-v1
{ ...JSON... }
```
````

| `type` | いつ書くか |
| --- | --- |
| `START` | 運用開始の宣言（1回だけ）。初期資金と開始日を書く |
| `ORDER` | 売買の判断。注文の内容と**理由**を書く |
| `CANCEL` | 未約定の注文の取り消し |
| `SKIP` | 重要な見送り（検討したが買わない・売らない） |
| `HOLD` | 重要な保有継続の判断（悪材料が出たが持ち続ける、など） |
| `POSTMORTEM` | 事後分析。元の `decision_id` に紐づける。**事前の記録とは別のコメント** |
| `CORRECTION` | 記録の誤りの訂正（元の `decision_id` を指し、何をどう直すかを書く。元のコメントは編集しない） |

### 共通の項目

- `decision_id`: `YD-YYYYMMDD-NN`（JST の日付と通し番号）。重複は収集時に後のものを `DUPLICATE` として外す。
- `type`、`schema: "yume-decision-v1"`

### `ORDER` の項目

| 項目 | 中身 |
| --- | --- |
| `order` | `side`（`BUY` / `SELL`）、`code`（銘柄コード）、`quantity`（株数。単元の倍数）、`order_type`（`MARKET_NEXT_OPEN` / `LIMIT`）、`limit_price`（LIMIT のとき）、`valid_until`（LIMIT の有効期限、JST の日付。最長 20 営業日） |
| `information[]` | 使った情報ごとに `source`（URL / Issue・コメント ID / Pages のパス）、`as_of`（情報の時点）、`fetched_at`（取得した時刻） |
| `market_context` | 市場環境（指数・金利・為替・需給など、判断に関わったもの） |
| `reasons` | `selection`（なぜこの銘柄か）、`timing`（なぜ今か）、`size`（なぜこの数量・資金配分か） |
| `lab_inputs[]` | 使った Lab の研究・機能（Issue / モデル / 版 / 指標の値）。使わなかったなら空 |
| `hypothesis` | 投資仮説（何が起きると思うか） |
| `expectation` | `gain`・`loss`・`horizon`（期待する利益・許容する損失・期間）。見積もれない項目は `"UNKNOWN"` |
| `counter_evidence[]` | 反対材料 |
| `uncertainty` | 不確実な点 |
| `invalidation[]` | 反証条件（何が起きたら仮説を捨てるか・撤退するか） |
| `alternatives[]` | 比較した代替案（**現金のまま待つ**を含む）と、選ばなかった理由 |
| `missing_info[]` | 足りなかった情報（研究依頼 #1532 に出したなら要求 ID） |

`SKIP`・`HOLD` は `order` 以外の項目を同じように書く。

### `POSTMORTEM` の項目

`target_decision_id`、`fill_evidence`（台帳の約定記録への参照）、`result`（損益・費用は台帳の値を参照）、`hypothesis_outcome`（`CONFIRMED` / `FALSIFIED` / `UNRESOLVED`）、`decision_quality`（結果と切り離した判断の質）、`luck_vs_skill`（運・市場要因と判断の寄与の区別）、`improvement_requests[]`（#1532 の要求 ID）、`lab_contribution_hypothesis`（Lab の研究が役立ったかの仮説。因果は比較実験で別に検証する）。**利益が出たことだけで判断が正しかったとしない。**

## 4. 約定と損益（Lab のコードが機械的に計算する）

ユメは約定を自己申告しない。台帳は、#1531 の記録と市場データから次のルールで計算する。

1. **約定の始まり**: 判断時刻（§2）より**後に始まる最初の取引日**から有効。日中に記録した注文も、その日ではなく次の取引日から（v1 は日足のみで、日中の時刻の順番を確かめられないため）。
2. **成行（`MARKET_NEXT_OPEN`）**: 有効になった日の**始値**で約定。始値がない（売買停止など）ときは、始値がつく日まで持ち越す。
3. **指値（`LIMIT`）**: 有効になった日から `valid_until` まで、買いは安値 ≤ 指値、売りは高値 ≥ 指値の最初の日に約定。約定値は、始値がすでに指値より有利なら始値、そうでなければ指値。期限までに条件を満たさなければ失効。
4. **費用**: 売買代金に対して片道 0.10%（手数料とスリッページの仮定）。v1 の固定値で、変えるときは版を上げる。
5. **資金の制約**: 買いは、約定時点の現金（未約定の買い注文で予約した額を除く）を超えない。超える注文は `INSUFFICIENT_CASH` で約定しない。持っていない株の売りは `NO_POSITION` で約定しない。
6. **株式分割・併合**: 既存の corporate actions の扱いに従い、株数と価格を調整する。**配当は v1 では入れない**（台帳に「配当未計上」と表示する）。
7. **評価**: 毎取引日の終値で時価評価する。TOPIX（1306）を同じ日に同じ金額で入れた場合と比べる。
8. **再現性**: 同じ記録と同じ市場データからは、いつ計算しても同じ台帳になる。計算に使った市場データの時点を台帳に書く。

市場データの出典と再配布の可否は、Lab の市場データの扱い（#1253）に従う。

## 5. 研究依頼（#1532）

````text
```yume-request-v1
{ "request_id": "YR-YYYYMMDD-NN", "background": "...", "decision_impact": "...", "needed_data": "...", "desired_by": "YYYY-MM-DD", "acceptance": "...", "related_decisions": ["YD-..."] }
```
````

状態（🎐リンが更新）: `RECEIVED` → `ROUTED` → `ANSWERED` → `USED` → `EVALUATED`（または `DECLINED` と理由）。

## 6. 保存と公開

- 判断記録・研究依頼は公開リポジトリの Issue コメントとして公開される。仮想運用であり、個人の資産情報は含まない。
- 収集した記録と台帳は `data/yume/`（公開）に置く。契約上再配布できないデータの元の値は、#1253 の結論に従って扱う。
- 事前の記録は上書きしない。訂正は追記で行う。

## 7. 版

- v1（2026-12-12）: 初版。現物の買い・売りのみ、日足、片道 0.10%、配当なし。
