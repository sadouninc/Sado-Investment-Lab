# #1051 Morning Cockpit vNext — 設計契約
担当: ⭐️ミナ / Design UX Owner
状態: DESIGN_REVIEW_REQUESTED（実装GO・Owner受入・Design Gate PASSではない）
Authority: #1051 comment 7257810784 / #320 / #826 / #418 / #949 / #950.
Prototype: [HTML fixture](issue-1051-morning-cockpit-vnext.html) — synthetic only, repository checkoutからブラウザで開く。GitHubのHTMLソース表示は実描画ではない。

## 現行構造の証拠
main .github/pages/home.md は今日見る・状態・OS mapを持つ。home_os_map.py (blob 29eb0bdb304b76c369cc42f2c54d8618726f95bd) が入口を生成。enrich_home_focus.py (ac8aeffc09db5d1f60fcf08e52cf62c6568d1d92) の project_today_focus/render_today_focus は public morning datasetを投影。enrich_home_today.py (e7d51f41c8d122d945a3fef3e9599977555cab54) の render_status_section は日付・状態と市場/保有を表示。生成先 site-src/index.md はmain contents APIで404。公開Pagesの実HTTP/スクリーンショット未確認。実画面の同一性は主張しない。
共通 .github/pages/design-system.css (49827be84e57bcc2a66d9732e0868e1243445f39) の codex-page-shell/header/summary-card/status-chip/evidence/disclosure と既存tokenを参照。assets/images/home-os-map.css は640px以下で単列、44px操作領域。試作の局所CSSは配置のみで、本番に新テーマを導入しない。
navigation-v1.json の /reports/morning/、/decision-cockpit/daihen/、/risk-preflight/ を再利用。build_market_compass.py は /research/market-compass/ を生成。portfolio-currentはUNMAPPEDなので架空リンク禁止。

## レイアウト
320/390px: 単列、市場と鮮度→候補→スイング→資金→イベント→確認事項。1440px: 市場横断、候補左2/3・資金/イベント右1/3・確認事項横断。DOM順同一。HTMLは幅に応じて切替。既存nav railへの組込は実装時、試作内はアンカーによる簡易ナビ。
5状態セレクタ: 正常、PARTIAL、STALE、UNKNOWN、確認済み候補ゼロ。UNKNOWNは0にしない、STALEは最新候補として表示しない。ALIGNED≠FRESH。合成値を明記し実資産は含めない。

## Stage A — 鮮度と候補差分（候補パス、実装前にルナが排他確定）
.github/pages/enrich_home_today.py: 生成時刻と観測日を分離、上流source_statusをそのまま表示。
.github/pages/enrich_home_focus.py: #1043/#1044 の新規/継続/除外と根拠、固定化は新規推奨と区別。
tests/test_home_today_read_model.py: 正常/欠損/古い/不明/候補ゼロを区別し既存回帰維持。必要に応じ既存focusテストの所在を再確認。CSSは既存primitive優先、変更が必要なら別途path承認。
依存: #949, #1043, #1044, #1089, #1090 の正規契約・merge確認。#1104/#1103 は取得時open、統合許可なし。新規計算なし。

## Stage B — 相対騰落と戻り幅
候補: .github/pages/enrich_home_focus.py の候補詳細へ読み取り専用投影、tests/test_cockpit_swing_render_fixture.py は #1097 の専有予定（ミナは編集しない）、既存回帰テストを追加検討。
#1040 観測窓・比較対象・相対騰落pt、#1041 安値基準の戻り率・基準日、#1088 read model (#1102 open) の値を再計算しない。#1097 は依存成立後の合成fixtureのみ。#1042 再INは #1077 merge後、確定利確価格との差と営業日を表示。比較不能は理由を添えて数値非表示。
Stage A/Bの同一ファイル並列実装禁止。A先行、BはA mergeおよび上流/read model readiness確認後にルナrouting。

## Stage C/D（後続）
#1045 仮想資金投入 / #1046 集中度は認証済みprivate入力と公開境界の証明まで合成のみ。#1047 残営業日 / #1048 支持・反証 / #1049 確認事項は上流成立後。公表日と確認日、未観測と取消、分類矛盾を区別。投資判断・閾値・実売買を新設しない。

## Acceptance / 検証手順（未実施）
ブラウザで320/390/1440px×5状態を確認。document scrollWidth <= viewport、カードの切断なし、操作領域44px目標、Tabフォーカス・状態ラベル・詳細展開・リンク・日本語・dark theme contrast。30秒で市場/候補/資金/確認事項を識別、5分で根拠へ。実際の描画/スクリーンショット/CIは未確認であり、合格を主張しない。試作は生産UI/データ/ワークフローを変更しない。#79 untouched。
