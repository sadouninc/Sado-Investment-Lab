# Sony Group (6758) — Investment Decision Board Handoff

担当: ❤️レイ  
関連Issue: #403  
状態: `BOARD_RECORD_READY_FOR_IMPLEMENTATION`  
用途: Investment Decision Board / Entry Review の canonical handoff

## Review State

- Security: Sony Group (6758)
- Review state: `STRONG WATCH / ENTRY REVIEW`
- Final authority: 👑サド / Decision layer
- Position state: Canonical Portfolio Stateから取得し、Research側では推測しない

## Owner 30秒サマリー

- **銘柄名**: ソニー (6758)
- **データ確度・Freshness**: FY2026 Q1 決算データ（2026-07-31公式IR時点）
- **業績モメンタム**: `強い` (FY26 Q1 連結営業利益 4,765億円 / YoY +40%、I&SS 営業利益 1,222億円 / YoY +125%、通期予想 1.72兆円へ上方修正)
- **投資仮説**: `強化` (エンタメ/IPとI&SSの複数利益エンジンが機能し、イメージセンサーの大幅増益が牽引)
- **バリュエーション**: `UNKNOWN` (Canonical Market Data連携未完了時はfail-closed表示)
- **Fair PER**: `UNKNOWN` (Bear / Base / Bull 承認済みモデル未設定のため)
- **WHY NOW**: I&SS（イメージセンサー）の強固な業績貢献に加え、AI Vision / robotics / Physical AI への `将来オプション（現在EPSへ未反映）` としての追跡価値が向上。
- **主要リスク**: スマートフォン需要変動、熊本地震サプライチェーン影響、Physical AIの実績伴わない先行期待
- **非生成境界**: 本ページはBUY/SELL/HOLD判断、Entry Zone（買付目標価格）、ポジションサイズを自動生成しない。

## いま注目する理由

ソニーは、エンタテインメント／IPと、イメージング＆センシング・ソリューション（I&SS）という複数の利益の柱を持つ。FY2026 第1四半期は I&SS の増益寄与が大きく、イメージセンサーを単なるスマートフォン部材としてではなく、将来の AI Vision（画像認識AI）／ロボティクス／Physical AI（現実世界で動くAI）への選択肢（オプション価値）として追跡する価値が高まっている。

## 決算の要点（FY2026 第1四半期）

出典: ソニーグループ FY2026 第1四半期 公式IR資料（2026-07-31）

- 連結売上高: 2.84兆円
- 営業利益: 4,765億円（前年同期比 +40%）
- 希薄化後EPS（第1四半期の実績）: 57.82円
- I&SS 売上高: 5,127億円
- I&SS 営業利益: 1,222億円（前年同期比 +125%）
- 営業利益の前年同期比の増加への I&SS の寄与: 約 +680億円
- 営業利益の前年同期比の増加へのゲーム＆ネットワークサービス（G&NS）の寄与: 約 +541億円

## 会社の通期見通し（FY2026）

- 連結営業利益の通期見通し: 1.72兆円（上方修正後）
- 純利益の通期見通し: 1.21兆円（上方修正後）
- I&SS 営業利益の通期見通し: 4,200億円（4,000億円から修正）

リスク注記: 熊本地震の影響は、会社が業績予想に明示的に織り込まない限り、十分に反映済みとは扱わない。

## 利益の柱

1. ゲーム＆ネットワークサービス（G&NS）— 普及台数／利用度（エンゲージメント）／ソフトウェアとネットワークサービスの収益性
2. 音楽／映画／IP — 継続的で、作品ポートフォリオに支えられるエンタテインメント収益
3. イメージング＆センシング・ソリューション（I&SS）— イメージセンサーの数量・製品構成（ミックス）・歩留まり・先端プロセス・生産能力
4. AI／Physical AI の将来オプション — AI Vision、産業用センシング、ロボティクス、車載センシング。根拠が示されない限り、現在実現している利益ではない

## 事実と推論の区別

### 事実（決算資料で確認できること）

- FY2026 第1四半期の連結営業利益は大きく増加した。
- I&SS は営業利益の前年同期比の増加の主要な寄与源だった。
- ソニーは連結と I&SS の通期営業利益見通しを引き上げた。
- ソニーはイメージセンサーの競争力への投資を続けている。

### 推論・仮説

- イメージセンサーは、スマートフォン向けの撮像に加えて、AI Vision／ロボティクス／Physical AI という第2の構造的な需要の柱を得る可能性がある。
- 複数の利益の柱は、特定の製品サイクルへの依存を下げ、バリュエーション（株価評価）の下支えになる可能性がある。
- Physical AI はオプション価値にすぎず、現在の利益として実現しているかのように示してはならない。

## Valuation Contract

> この節の目的（日本語）: 予想PER（Forward PER）は、下に挙げる基準項目がすべてそろうまで表示しない（そろわない間は安全側に止める＝fail closed）という実装上の取り決め。第1四半期のEPSを4倍して通期を推定することも禁じている。以下の本文は実装契約のため英語のまま残す。

Fail closed until all basis fields align.

Required fields before displaying Forward PER:

- `price`
- `price_as_of`
- `scenario_as_of`
- `share_basis`
- Bear / Base / Bull EPS or another canonical forward-EPS authority

Do **not** annualize Q1 diluted EPS 57.82 JPY by multiplying by four. Company full-year EPS is not inferred mechanically from one quarter.

Share-count reference only:

- issued shares at 2026-06-30: 5,965,316,326
- treasury shares: approximately 92.86 million

These values are not equivalent to FY2026 diluted weighted-average shares and therefore must not be silently used as the EPS denominator.

### Canonical Current Valuation Consumer — #633 PR2

> この節の目的（日本語）: 現在の株価にもとづく評価（現在のPER・適正価値との差）は、検証済みの正式な株価データが下の条件をすべて満たすときだけ表示し、満たさないときは古い株価などで代用せず `UNKNOWN` のままにするという実装上の取り決め。

Current-price valuation must consume `scripts/sony_canonical_valuation.py`, which in turn accepts only the Canonical Market Data record and the shared Price Identity Gate from #633 PR1. The Decision Board (#403) and Fair PER consumer (#626) receive the same immutable valuation result from one calculation run; neither consumer may fetch or substitute a Web/legacy price independently.

Current price / current PER / fair-value gap are available only when all of the following are true:

- `usable_for_current_valuation == true`
- `identity_status == VERIFIED`
- `freshness_status == FRESH`
- `provider_status == OK`
- `not_market_truth == false`
- Sony identity, exact trading date, close/intraday type and adjustment basis match the consumer expectation

If the canonical gate fails or is UNKNOWN, current price / current PER / fair-value gap remain `UNKNOWN`; stale, previous-year, other-ticker, fixture or provider-failure values are never used as fallback. Research-derived Fair Value Range may still exist independently of current market-price usability.

`price_as_of` and `scenario_as_of` remain separate authorities. A fresh price does not upgrade a missing or stale Research scenario. `Fair Value Range != Entry Zone`; this consumer never generates Entry Zone or BUY/SELL/HOLD.

## Scenario Contract

> この節の目的（日本語）: 弱気／基本／強気（Bear / Base / Bull）のEPSシナリオと予想PERは、正式な予想EPSモデルが承認されるまで `UNKNOWN` とする取り決め。

Until a canonical forward-EPS model is approved:

- Bear EPS: `UNKNOWN`
- Base EPS: `UNKNOWN`
- Bull EPS: `UNKNOWN`
- Forward PER: `UNKNOWN`

Scenario construction should explicitly state assumptions for G&NS, I&SS, Entertainment/IP, FX, tax and share basis.

## 株価を動かしうる材料（カタリスト）

- 業績予想のさらなる上方修正
- I&SS の利益率・製品構成（ミックス）の改善
- 現在の前提を上回るイメージセンサーの需要または生産能力の証拠
- AI Vision／ロボティクスでの具体的な採用決定（デザインウィン）や受注
- 新しいセンサー投資が、投資・生産能力の段階から売上・利益の段階へ進んだ証拠

## 仮説が崩れる条件・リスク

- スマートフォン向けセンサー需要の悪化、または価格下落の圧力
- I&SS の設備投資が十分なリターンにつながらない
- ゲームの利用度・収益化の悪化
- エンタテインメントのヒット作の周期による不振
- 地震・サプライチェーンの影響が業績予想の想定より大きい
- Physical AI の話題が、受注・売上・利益の証拠を伴わずに先行する

## 次に確認すること

1. 正本として使う予想EPS（forward EPS）と、希薄化後の株式数の基準
2. `price_as_of`（株価の基準日時）付きの新しい株価
3. 弱気／基本／強気（Bear / Base / Bull）シナリオの承認
4. 次回の業績予想の修正と I&SS の見通し
5. AI Vision／ロボティクス: `発表 → 採用決定 → 受注 → 売上 → 利益`
6. イメージセンサー投資: `設備投資 → 生産能力 → 出荷 → 売上 → 利益`

## Board Presentation Contract

> この節の目的（日本語）: 投資判断ボード（Investment Decision Board）でソニーをどう表示するかの取り決め。ソニー専用の別の正本を作らず、売買判断（BUY/SELL）や買付目標価格を画面側で独自に生成しない。以下の本文は実装契約のため英語のまま残す。

The Board should display Sony as one existing Investment Review record, not create a Sony-specific parallel truth.

Minimum mobile view:

- `6758 Sony Group`
- `STRONG WATCH / ENTRY REVIEW`
- Why Now
- Earnings Engine
- Latest Earnings Change
- Bear / Base / Bull
- Valuation + freshness
- Catalysts
- Invalidation
- Next Checkpoint
- Evidence provenance

Pages/presentation must not independently generate BUY/SELL or target-entry prices. Unknown/stale values remain visibly `UNKNOWN` rather than being replaced by estimates.
