# 全上場銘柄の押し目・反発期待スクリーニング — M1 棚卸しとデータ契約の設計（#1319）

担当: 🪐ソラ（SORA_SCHEDULED）／handoff: #1319 comment 7417108652（担当の読み替え 7516634264、着手条件 7520850068）
基準: main `d2dd53b`（2026-12-08）／レビュー: ❤️レイ（技術・規約）
種別: 設計文書のみ（コード・workflow・データの変更なし）

> この文書は投資判断・売買推奨ではない。個別の保有・取引・金額は書かない。
> 表記ルール: **[確認済]** はファイル・Issue・公式ページを読んで確かめた事実。**[推測]** は確かめていない見込み（M2 で確認する）。**[👑Owner 判断]** はこの文書では決めず、列挙だけする点。

---

## 0. 要約

- リポジトリには「全上場銘柄」を対象にした価格取得・スクリーナーは**まだない**。価格の定期取得は 40 銘柄（yfinance）と ETF 代理（Yahoo chart API）だけ。[確認済]
- J-Quants はアダプタ（`scripts/boj_jquants_adapter.py`）と secret `JQUANTS_API_KEY` が既にあり、全銘柄の日足を日付単位で取る呼び出し方も実装済み。ただし**契約プランは repo のどこにも記録がない**。[確認済]
- J-Quants（個人向け）は「個人の私的利用」に限られ、**取得データそのものを見られる形で公開するのは禁止**、分析結果の公開も「継続反復的」なら私的利用に当たらないと公式が書いている。このリポジトリは **public**、Pages も公開。したがって M2 の出力は**公開側に一切置かない**のを前提にし、Pages に何を出せるかは 👑Owner 判断として残す。[確認済]
- 再利用できる部品は多い（騰落率・高値からの距離・相対リターン・Money Flow の軸・候補選定の根拠日付）。M2 はこれらを全銘柄の横断計算に広げる「薄い層」として作り、新しい定期実行は増やさない。

---

## 1. 既存の棚卸し（再利用できる部品・重複する部品）

### 1.1 株価の取得経路（今あるもの）

| 経路 | ファイル | 対象 | 出力 | 定期実行 |
| --- | --- | --- | --- | --- |
| J-Quants V2（`jquantsapi.ClientV2`） | `scripts/boj_jquants_adapter.py`（`JQuantsV2MarketDataProvider`、`get_eq_bars_daily` 140行・`get_idx_bars_daily_topix` 146行・`get_idx_bars_daily` 152行） | 日付範囲で**全銘柄**の日足を取り、指定コードに絞る（99〜104行）。既定は直近7日（`history_days=7`） | `artifacts/boj-live-replay/result.json`（Actions artifact、30日保持） | なし（`.github/workflows/boj-live-market-replay.yml` は workflow_dispatch のみ） |
| yfinance | `scripts/market_phase/fetch_prices.py` | `data/market/universes/ai-semiconductor-40.json` の 40 銘柄 | `data/market/prices/{code}.csv`（約2年、commit される） | `.github/workflows/update-market-phase.yml` `15 9 * * 1-5`（UTC、18:15 JST） |
| Yahoo chart API | `scripts/morning_dataset/providers/market.py`、`scripts/money_flow_sector_adapter.py`、`scripts/intraday_holdings_compare.py` | 指数・TOPIX-17 業種 ETF（1617〜1633.T）・1306.T | 朝のデータセット、`data/generated/public/money-flow/*` | `ai-morning-analyst.yml`、`money-flow-canonical.yml` `30 8 * * 1-5` |

- 依存の固定: `requirements-jquants.txt`（`jquants-api-client==2.1.0`）、`requirements-market-phase.txt`（`yfinance==0.2.65`）。[確認済]
- 全上場銘柄の一覧（銘柄マスタ）・33業種の対応表・TOPIX 指数のデータファイルは**存在しない**。`data/masters/stocks.json` は 6 銘柄、`data/masters/security-subsector-mapping-v1.json` は `records` が空（0 件）。[確認済]

### 1.2 計算部品（M2 で再利用できる）

| 部品 | ファイル | 中身 | M2 での使い方 |
| --- | --- | --- | --- |
| 期間の高値・安値からの距離（#1041） | `scripts/swing_recovery_context.py` `build_swing_recovery_context` | `rebound_from_low`・`below_high`・`upside_to_high`。未来日付・調整基準の混在・不正値は `UNKNOWN` で止まる。売買判断は出さない | 「52週高値からの調整率」「安値からの戻り」をそのまま使う（窓を 250 営業日に広げる） |
| 相対リターン（#1040） | `scripts/swing_relative_returns.py` | 銘柄・市場・業種の 1/5/20 期間リターンと差。日付がそろわない窓は `UNKNOWN` | 相対強度（対 TOPIX・対業種）。期間に 60 を足す |
| 上の2つの結合（#1088） | `scripts/cockpit_swing_read_model.py` | 朝のコックピット向けの読み取りモデル | 出力形式の参考（全銘柄版は別ファイルにする） |
| Money Flow の軸 | `scripts/money_flow_detector.py`、設定 `data/config/money-flow-{detector,sector,themes}-v1.json` | relative_strength・activity・breadth・heat・acceleration → COLD〜OVERHEATED | 業種単位の「資金の向き」を候補の文脈として参照（再計算しない） |
| 銘柄の横断スキャン | `scripts/universe_discovery_scanner.py` | 必須項目（code・company・market・sector）と `UNKNOWN` の扱い | 必須項目の検査・欠損の扱いの型を流用 |
| 候補選定（#1234） | `scripts/candidate_selector.py`、`scripts/candidate_selector_signal_sources.py` | 5 シグナルの採点と根拠日付（`evidence_as_of`）。入力は `data/candidates/*.json`（手作業・少数） | M2 では接続しない。M3/M5 で「全市場スクリーナー由来」を新しい入力源として足すかを判断 |

### 1.3 関連 Issue との差分（重複しないこと）

| Issue | 今あるもの | 本機能との関係 |
| --- | --- | --- |
| #1244 朝のウォッチリスト自動生成 | `scripts/morning_dataset/providers/watchlist.py`（保有＋注目候補から組み立て） | ウォッチリストは「既存 Watch」の定義に使う。M2 は各候補に「既存 Watch の内／外」を付ける。重複なし |
| #1234 朝の候補の根拠日付 | `scripts/candidate_selector.py` | 候補の**入力源**が手作業の少数ファイルで、全市場の価格スクリーニングはない。本機能は新しい入力源になり得る（接続は M5） |
| #350 テーマ別投資機会発掘 | 文書のみ（`docs/handoffs/kaede-policy-intelligence.md`、`docs/handoffs/ai-dc-strong-watch-3.md`、`docs/knowledge/rei.md`）。コードなし | テーマ起点（上から）と価格起点（下から）で方向が逆。M3 の下落理由調査でテーマ研究を参照する |
| #257 Decision Cockpit 実使用 | `scripts/daihen_operational_read_model.py`、`.github/pages/build_daihen_cockpit.py`（1 銘柄） | 単一銘柄の判断体験。本機能は銘柄を見つける前段。重複なし |
| #826 Morning Cockpit | 1.2 の swing 部品、`scripts/cockpit_focus_read_model.py`、`docs/platform/morning-cockpit-source-lineage-2026-11-21.md` | 統合先の候補（M5）。計算部品は共有し、全銘柄計算は別モジュールにする |
| #1311 Stock Dynamics Modeling | 研究契約の文書のみ（`docs/process/agent-profiles/liang.md` ほか）。コードなし | 反発確率の研究が独立検証を通ったら接続。M2 は依存しない（#1319 本文の方針どおり） |

**結論**: 全市場を対象にした押し目・52週高値・反発の価格スクリーナーは repo に**ない**（`scripts/` を `押し目`・`52週`・`drawdown` で grep すると、該当は取引成績の最大ドローダウン計算 `scripts/generate_public_trade_dashboard.py`・`scripts/generate_advanced_trade_reports.py` だけで、銘柄の価格スクリーナーではない）。重複して作り直す部品はなく、1.2 の部品を全銘柄に広げる形で作れる。[確認済]

---

## 2. 母集団と取得経路

### 2.1 推奨経路: J-Quants（既存 secret・既存アダプタ）

公式の契約別データ表（[data-spec](https://jpx-jquants.com/ja/spec/data-spec)）と更新時刻・レート制限による [確認済] の内容:

| データ | Free | Light | Standard | Premium | 更新時刻（JST、目安） |
| --- | --- | --- | --- | --- | --- |
| 株価四本値（全上場銘柄の日足） | 12週間前〜2年12週間前 | 5年 | 10年 | 20年 | 16:30頃 |
| 上場銘柄一覧（銘柄マスタ） | 同上 | 5年 | 10年 | 20年 | 17:30頃（翌営業日 8:00頃の場合あり） |
| TOPIX 四本値 | なし | 5年 | 10年 | 20年 | 16:30頃 |
| 指数四本値（業種別などの指数） | なし | なし | 10年 | 20年 | 16:30頃 |
| 財務情報（サマリー） | 12週間前〜 | 5年 | 10年 | 20年 | 18:00頃（速報）／24:30頃（確報） |
| 決算発表予定日 | 12週間前〜 | 5年 | 10年 | 20年 | — |
| 前場四本値 | なし | なし | なし | 直近のみ | — |
| レート制限（1分あたり） | 5 | 60 | 120 | 500 | 超過で HTTP 429 |

- 更新時刻は公式が「保証しない・予告なく変わる」と書いている。M2 の出力には**取得した日付とデータの日付を必ず両方**書く。
- **Free プランは 12 週間遅れなので、毎朝のスクリーニングには使えない**。どの有料プランを契約しているかは repo に記録がない → [👑Owner 判断] O-1。
- 母集団の作り方（[推測]、M2 で確認）: 上場銘柄一覧から市場区分（プライム・スタンダード・グロース）の普通株を取り、ETF・ETN・REIT・インフラファンド・優先出資証券などを除く。除外の判定に使う項目名（業種コードの「その他」扱いなど）は M2 で実データを見て確定し、**除外した件数と理由を毎回出力する**。
- 母集団の規模は [推測] で約 3,800〜4,000 銘柄。実数は M2 の出力の `universe_count` で記録し、この文書の推測値は使わない。
- 分割調整: J-Quants の日足には調整済みの値（調整係数・調整済み終値など）がある [推測、項目名は M2 で確認]。`swing_recovery_context.py` は調整基準の混在で `UNKNOWN` を返すので、**調整済みの値だけ**を渡す。
- 業種: 銘柄マスタの 33業種・17業種コードを使う（コード表は公式の sector33code / sector17code ページ）[確認済：ページの存在のみ。マスタの項目一覧は未確認]。業種指数（指数四本値）は Standard 以上なので、Light の場合は**母集団内の同業種の中央値リターン**で業種比を代用する（4.2）。

### 2.2 取れないもの（取れないと書く）

- Free / Light では業種別指数が取れない（上表）。業種比は代用値になり、その旨を出力に書く。
- 前場・場中の価格は Premium のみ（直近のみ）。朝・昼・引けの追加更新（#1319 M5 の案）は今の経路では**前営業日終値ベースの1日1回**が上限 [確認済：data-spec]。
- 上場廃止銘柄の過去データの扱い（生存者バイアス）は M1 では未確認 → M4a で確認し、取れなければ「生存者バイアスあり」と結果に書く（handoff 7417109446 の方針）。
- 下落理由・反発の触媒（IR・ニュース）は価格データからは取れない。M3（上位候補だけ AI 調査）の範囲。

### 2.3 代替経路（推奨しない）

- **yfinance で全銘柄**: 約 4,000 回の取得が必要で、非公式 API の利用条件・取得制限・欠損の扱いが不確か。既存の 40 銘柄の取得（`update-market-phase.yml`）とは規模が違う。推奨しない。[推測：取得回数は母集団規模からの見積もり]
- **J-Quants Pro（法人向け）**: 外部配信を含む利用は Pro の範囲と公式に書かれている（[利用目的・ライセンス](https://jpx-jquants.com/ja/help/usage)、[利用規約](https://jpx-jquants.com/termsofservice) 第8条2項、[JPX お知らせ 2026-11-17](https://www.jpx.co.jp/corporate/news/news-releases/6020/20261117-01.html)）。価格は未確認。→ [👑Owner 判断] O-3。

---

## 3. 公開の境界

### 3.1 前提となる事実 [確認済]

- このリポジトリ `sadouninc/Sado-Investment-Lab` は **public**（GitHub API の `visibility: public`）。commit したものは誰でも読める。Pages も公開。
- J-Quants（個人向け）の利用目的（[help/usage](https://jpx-jquants.com/ja/help/usage)）:
  - 「J-Quants APIは個人の方の私的利用に限定したサービスです。」
  - 「データの第三者配信やデータを利用したアプリの提供などは、営利・非営利を問わず利用は禁止」
  - Web サイト・ブログ: 分析結果の公開はできるが「J-Quants APIで取得したデータそのものを閲覧できる形で配布・シェアすることは禁止」。また結果を「継続反復的に」公開することは私的利用に当たらない、とされている。
  - 解約・プラン変更後は取得済みデータを削除する。
- 利用規約本文（[termsofservice](https://jpx-jquants.com/termsofservice)、2026年1月19日改定版）は❤️レイが確認した（PR #1393 review 6243857897）[確認済：レイの確認による]:
  - 第8条1項: 利用目的は「登録ユーザーのみによる私的使用の目的に限ります。」
  - 第8条2項: 「本サービス及び本データ(本データを編集又は加工したものを含みます。)を、第三者が使用できる状態にすること(インターネット上での配信を含みます。)」は私的使用の目的に該当しない。
  - 第7条・第15条: キャンセル・退会後は本データと複製物を廃棄・消去する。
- 第8条2項は「編集又は加工したもの」も対象にしている。一方、利用目的ページは自分の分析結果や分析手法の公開は構わないとも書いている。区分 C（加工物）の公開がどちらに当たるかは解釈が分かれるため、この文書では決めない（O-2）。法的な最終解釈ではない。
- repo の既存方針: J-Quants の資料は「元データと派生値の保存・閲覧・共有条件をそれぞれ確認し、許諾を確認できた分だけを登録」「未確認資料は既存のOwner限定環境に留める」（`docs/process/agent-profiles/liang.md` 25行）。外部価格データは「出典・調整価格・規約が固まるまで実装しない」（`docs/Trade_Analysis_All_Period.md` 116行）。公開リポジトリに出すのは公開済み範囲の値だけ（`docs/process/dev-metrics.md` 100行）。

### 3.2 この設計での扱い

| 区分 | 例 | 扱い |
| --- | --- | --- |
| A. J-Quants の生データ | 四本値・出来高・売買代金・銘柄マスタの行 | **公開側に置かない**（commit しない・Pages に出さない・public repo の Actions artifact にもしない） |
| B. 生データを復元できる派生値 | 株価そのもの、100株購入額、日足チャート、終値を逆算できる精度の比率の列 | A と同じ扱い |
| C. 集計・順位・理由 | 順位、騰落率・調整率の区分（例: 「−20%〜−30%」）、業種別の件数、除外理由の件数、反発兆候の有無、文章の理由 | **毎日の継続公開は私的利用の範囲外になり得る**ため、公開するかは [👑Owner 判断] O-2。決まるまでは非公開側だけ |
| D. 価格を含まない研究文 | M3 の下落理由・反証の文章（出典は IR・ニュース） | 既存の研究ノートと同じ扱い（J-Quants データを含めない前提） |

- #1319 の「Pages表示案」にある株価・100株購入額・日足チャートは区分 B に当たる。J-Quants 個人向けのデータからは出さない。出すなら別のデータ源か Pro が必要 → O-2・O-3。
- **public repo の Actions artifact は公開物として扱う**。GitHub Docs「Download workflow artifacts」は「People who are signed into GitHub and have read access to a repository can download workflow artifacts.」と書いており、public repo では GitHub にログインした誰でも read access を持つ [確認済：❤️レイが公式文書で確認（review 6243857897）]。REST API（`GET /repos/{owner}/{repo}/actions/artifacts/{artifact_id}/zip`）での取得経路の個別記述は未照合 [推測]。そのため M2 の出力を artifact に置く設計は取らず、3.2 の区分 A・B と同じく artifact にも置かない。
- 既存の確認事項（本 slice では変更しない）: `boj-live-market-replay.yml` は J-Quants 由来の結果を public repo の artifact に置いている。また `update-market-phase.yml` は yfinance の価格 CSV を public repo に commit している。これらが規約上問題ないかは本 slice の範囲外で、判断していない → O-5 として列挙のみ。

### 3.3 非公開側の置き場所

- 第一案: 既存の**非公開リポジトリ**（#1232・#1175 で参照されている Owner 限定環境）で手動実行し、出力もそこに置く。public repo には**コードとテスト（合成データ）だけ**を置く。
- 第二案: 手元実行で `data/private/full-market-screener/`（`.gitignore` の `data/private/**` で除外済み [確認済]）に書く。CI では実行しない。
- どちらにするか・非公開側のパスは [👑Owner 判断] O-4（非公開 repo のアクセス範囲の確認が要るため。`liang.md` 25行の手順に従う）。

---

## 4. M2 の設計（日次の定量スクリーニング試作）

M2 handoff（7417109057）の決定事項に従う: 出力は非公開側から始める／既存 Watch の内外・業種ごとの件数・取得件数／母集団・除外理由を毎回記録／下落率だけで並べない／定期実行は新設しない（手動実行とテスト）。

### 4.1 入出力

| 種類 | 場所 | 公開 | 中身 |
| --- | --- | --- | --- |
| 入力: 日足 | J-Quants `get_eq_bars_daily`（日付ごとに全銘柄） | 非公開 | 直近 260 営業日（52週＋余裕）の調整済み日足 |
| 入力: 銘柄マスタ | J-Quants 上場銘柄一覧 | 非公開 | コード・銘柄名・市場区分・33/17業種 |
| 入力: ベンチマーク | J-Quants TOPIX 四本値（Light 以上） | 非公開 | TOPIX 日足 |
| 入力: 既存 Watch | `scripts/morning_dataset/providers/watchlist.py` の出力 | 公開済みの範囲 | 銘柄コードと載っている理由だけ使う |
| 出力: 全銘柄の指標表 | 非公開側（3.3） `full-market-screener/{as_of}/metrics.jsonl` | 非公開 | 4.2 の全指標、欠損理由 |
| 出力: 候補と記録 | 非公開側 `full-market-screener/{as_of}/candidates.json` | 非公開 | 4.3 の候補・取得率・除外理由・業種別件数 |
| 公開側 | なし（O-2 の判断まで） | — | — |

### 4.2 計算する指標（すべて調整済み終値・前営業日終値ベース）

| 群 | 指標 | 定義 | 再利用 |
| --- | --- | --- | --- |
| 調整度 | 1/5/20/60 営業日騰落率 | `close_t / close_{t-n} - 1` | `swing_relative_returns.py` の計算規則 |
| 調整度 | 52週高値からの調整率 | `1 - close / max(high_250)` | `swing_recovery_context.py` の `below_high` |
| 反発兆候 | 安値からの戻り | `close / min(low_20) - 1` | 同 `rebound_from_low` |
| 反発兆候 | 下落の速度・加速度 | 5日騰落率の差分（今日 − 5日前）、その差分 | 新規（純関数） |
| 反発兆候 | 出来高を伴う反転 | 当日陽線かつ出来高比 ≥ 閾値（閾値は仮説、出力に明記） | 新規 |
| 相対強度 | 対 TOPIX | 20/60 日の騰落率差 | `swing_relative_returns.py`（市場） |
| 相対強度 | 対業種 | Standard 以上は業種指数、Light は母集団内の同33業種の中央値リターン（どちらを使ったか出力に書く） | 同（業種） |
| 出来高 | 出来高比 | 5日平均出来高 / 60日平均出来高 | 新規 |
| 流動性 | 売買代金 | 20日の売買代金の中央値。下限未満は「流動性で除外」 | 新規 |
| リスク | ボラティリティ | 20日の日次リターンの標準偏差 | 新規 |

- 群ごとに**別の列**で出す。合成するなら重みと根拠を出力に書き、重みは「検証前の仮説」と明記する（M2 handoff）。
- 「急落監視（反転未確認）」と「反転確認」を別の区分にする（#1319 本文）。
- 判定語は「候補」「観察」まで。「買い」「推奨」は使わない。

### 4.3 欠損と除外理由の記録

毎回の出力に必ず入れる項目:

- `universe_count`（母集団）・`fetched_count`（日足が取れた銘柄）・`computed_count`（全指標が計算できた銘柄）
- `excluded`: 理由ごとの件数と銘柄コード。理由は `NOT_COMMON_STOCK`・`INSUFFICIENT_HISTORY`（上場後 250 日未満など）・`NO_TRADE`（売買不成立）・`LOW_LIQUIDITY`・`ADJUSTMENT_MISMATCH`・`FUTURE_DATED`・`MALFORMED`
- `by_sector`: 33業種ごとの母集団数と候補数（業種の偏りを見る）
- `watch_split`: 既存 Watch 内／外の候補数（新規発掘枠の確認）
- `data_as_of`（データの日付）と `fetched_at`（取得時刻）。データの日付が前営業日でなければ `STALE` とし、正常扱いしない
- 欠損値は 0 にしない。`UNKNOWN` と理由を書く（既存部品と同じ）

### 4.4 テスト方針

- 計算は純関数にし、合成データ（架空のコード・架空の価格）でテストする。**J-Quants の実データをテストの fixture にしない**（public repo に入るため）。
- 必須のテスト: 未来日付の混入で `UNKNOWN`／調整基準の混在で `UNKNOWN`／履歴不足で `INSUFFICIENT_HISTORY`／欠損が 0 にならない／除外件数の合計 = 母集団 − 計算済み／業種代用値を使ったとき出力にそう書かれる／判定語に「買い」等が出ない。
- 取得部分はクライアントを差し替えて（fake client）テストし、ネットワークに出ない。`JQUANTS_API_KEY` がないときは `PROVIDER_CREDENTIAL_MISSING` で止まる（既存アダプタと同じ）。
- 実行: `python3 -m pytest tests/test_full_market_screener*.py -q`（既存の tests/ の慣習に合わせる）。

### 4.5 変更予定パス一覧（M2 の allowed paths 案。確定は🎐リン）

| パス | 種類 | 公開 |
| --- | --- | --- |
| `scripts/full_market_screener/__init__.py` | 新規 | コードのみ |
| `scripts/full_market_screener/universe.py` | 新規：銘柄マスタから母集団と除外理由 | コードのみ |
| `scripts/full_market_screener/fetch_jquants.py` | 新規：全銘柄日足の取得（`boj_jquants_adapter.py` のクライアント生成と同じ方式） | コードのみ |
| `scripts/full_market_screener/metrics.py` | 新規：4.2 の指標（`swing_recovery_context.py`・`swing_relative_returns.py` を呼ぶ） | コードのみ |
| `scripts/full_market_screener/report.py` | 新規：4.3 の記録と候補の出力（書き込み先は引数で非公開側を指定、既定値なし） | コードのみ |
| `scripts/run_full_market_screener.py` | 新規：手動実行の入口 | コードのみ |
| `tests/test_full_market_screener_universe.py` | 新規 | 合成データ |
| `tests/test_full_market_screener_metrics.py` | 新規 | 合成データ |
| `tests/test_full_market_screener_report.py` | 新規 | 合成データ |
| `tests/fixtures/full_market_screener/` | 新規：合成データのみ | 合成データ |

- 変更しないもの: 既存の `scripts/boj_jquants_adapter.py`・`swing_*`・`candidate_selector*`・workflow・`.gitignore`・Pages のビルド。既存部品は import して使うだけにする。
- 出力の書き込み先に public repo 内のパス（`data/generated/public/` など）を指定したら止める（fail-closed）テストを入れる。

---

## 5. 費用と実行時間の見積もり（定期実行は増やさない）

| 項目 | 見積もり | 根拠 |
| --- | --- | --- |
| 日足の初回取得 | 約 260 リクエスト（1営業日 = 1 リクエスト＋ページ送り）。Light（60/分）で約5分、Standard（120/分）で約3分 | [推測] 日付単位で全銘柄を取る方式（`boj_jquants_adapter.py` 140行と同じ）、レート制限は公式値 |
| 日次の差分取得 | 1〜数リクエスト（当日分＋銘柄マスタ＋TOPIX） | [推測] 同上 |
| 計算時間 | 約 4,000 銘柄 × 260 日 ≈ 100 万行。pandas で数十秒以内 | [推測] |
| 保存容量 | 非圧縮 CSV で数十MB程度、列指向形式なら数MB | [推測] |
| GitHub Actions | M2 は手動実行のみで追加 0 分。将来定期化しても public repo の Actions は無料枠 | [確認済] 定期実行を新設しない（M2 handoff） |
| J-Quants 費用 | 既存契約の範囲なら追加 0。Free なら毎日には使えず、有料プランの追加・変更が必要 | 契約プランが未記録 → O-1 |
| AI 調査（M3） | 上位候補だけ。件数の上限は M3 で決める | 本 slice の範囲外 |

- 将来定期化する場合（M5、本 slice では決めない）: J-Quants の日足更新 16:30 JST より後で、既存の `update-market-phase.yml`（18:15 JST）や `money-flow-canonical.yml`（17:30 JST）と同じ時間帯に相乗りでき、定期実行の回数を増やさずに済む見込み [推測]。ただし出力が非公開側のため、public repo の workflow で走らせる形は 3.2 の境界とぶつかる。

---

## 6. 👑Owner 判断が要る点（列挙のみ・この文書では決めない）

| ID | 論点 | 選択肢の例 | 影響 |
| --- | --- | --- | --- |
| O-1 | J-Quants の契約プラン（今の契約がどれか、変更するか） | Free のまま／Light／Standard／Premium | Free では毎日のスクリーニング不可。業種指数は Standard 以上 |
| O-2 | スクリーニング結果（区分 C：順位・区分・理由）を Pages に毎日出してよいか | 出さない（非公開のみ）／出す（規約の確認後）／週1など頻度を下げる | 根拠は2つ。利用規約第8条2項（編集・加工したものを第三者が使える状態にすることは私的使用に当たらない）と、利用目的ページ（「継続反復的」な公開は私的利用外。一方で自分の分析結果・手法の公開は可）。両者の関係は解釈が分かれる |
| O-3 | 株価・100株購入額・チャート（区分 B）を Pages に出すために別のデータ源か J-Quants Pro を使うか | 使わない／Pro の見積もりを取る／別の許諾済みデータ源 | 費用と規約。Pro の価格は未確認 |
| O-4 | 非公開側の置き場所 | 既存の非公開 repo／手元の `data/private/` のみ | M2 の実行場所と出力パスが決まる |
| O-5 | 既存の公開物（`boj-live-market-replay.yml` の artifact、`data/market/prices/*.csv` の yfinance 価格）の扱いを見直すか | 現状維持／別 Issue で確認 | 本 slice では変更しない。M2 の実データ実行の前提（7 章） |

---

## 7. 次の slice への引き継ぎ

- M2（7417109057、🤖カイ予定）: 4.1〜4.5 を設計として使う。allowed paths は 4.5 を🎐リンが確定。O-1・O-4・O-5 が決まるまでは**合成データでのテストまで**（実データの実行は O-1・O-4・O-5 の後）。O-5 を前提に入れるのは、M2 が再利用する `scripts/boj_jquants_adapter.py` を使う既存の `boj-live-market-replay.yml` が J-Quants 由来の結果を public repo の artifact に置いており、これを実データ実行の前例として扱わないため。
- M4a（7417109446）: 上場廃止銘柄の取得可否（2.2）を最初に確認する。
- M5: 公開の形は O-2・O-3 の結果に従う。

## 出典

- リポジトリ（main `d2dd53b`）: 本文中のファイルパス・行番号
- Issue: #1319（本文・handoff 7417108652・7417109057・7417109446・7516634264・7520850068）、#1244、#1234、#350、#257、#826、#1311、#1232
- [J-Quants 契約ごとに利用可能なAPIとデータ格納期間](https://jpx-jquants.com/ja/spec/data-spec)
- [J-Quants レートリミット](https://jpx-jquants.com/spec/rate-limits)
- [J-Quants データ更新時刻](https://jpx-jquants.com/ja/spec/data-update)
- [J-Quants 利用目的・ライセンス](https://jpx-jquants.com/ja/help/usage)
- [J-Quants API サービス利用規約](https://jpx-jquants.com/termsofservice)（2026年1月19日改定版。第7・8・15条は❤️レイが review 6243857897 で確認。`/ja/termsofservice` は取得失敗）
- [GitHub Docs: Download workflow artifacts](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/download-workflow-artifacts)（❤️レイが確認）
- [JPX お知らせ 2026-11-17（J-Quants Pro）](https://www.jpx.co.jp/corporate/news/news-releases/6020/20261117-01.html)
- 公式ページは 2026-12-08 に閲覧。プランの月額料金は今回取得できなかった（[プラン・変更・キャンセルと退会](https://jpx-jquants.com/ja/help/plan) は取得失敗）。
