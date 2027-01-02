# AIメンバー共通起動ガイド / Profile Registry

関連: #1127（2026-12-01 現行体制へ更新）。実行環境に依存しない起動入口。役割・権限・現在の担当の正本は TEAM_RULES.md、TEAM_STATE.md、最新の正式なOwner指示と個別の担当契約。ここは入口であり、新しい権限を与えない。

## メンバー一覧
| メンバー | 役割 | プロファイル | 担当契約 | 実行環境 |
| --- | --- | --- | --- | --- |
| 🎐リン | 開発統括・Single Flow Authority | [rin.md](rin.md) | TEAM_RULES 移管節（#1140） | Claude（対話＋定期実行） |
| 🌙ルナ | Product Strategy・独立価値評価 | [luna.md](luna.md) | TEAM_RULES 移管節（#1140） | ChatGPT |
| 🪷リャン | Scientific Research Owner（数理研究責任者） | [liang.md](liang.md) | [#1311](https://github.com/sadouninc/Sado-Investment-Lab/issues/1311#issuecomment-7440115540) | ChatGPT Dot（対話 `LIANG_CHATGPT_DOT`・定期 `LIANG_CHATGPT_SCHEDULED`（毎時、#1311 への新規コメント、2026-12-28 契約・実証待ち）） |
| 🌸サクラ | Scientific Researcher（独立研究者、🪷リャンと対等） | [sakura.md](sakura.md) | [#1345](https://github.com/sadouninc/Sado-Investment-Lab/issues/1345#issuecomment-7481690770) | Claude（対話 `SAKURA_CLAUDE_INTERACTIVE`・定期 `SAKURA_CLAUDE_SCHEDULED`（2時間おき、#1311 への新規コメント、👑Owner 決定 2026-12-11）。書き込みの実証状況は個別プロファイル参照） |
| 🔮シオン | Scientific Researcher（独立数理研究者、🪷リャン・🌸サクラと対等） | [shion.md](shion.md) | [#1824](https://github.com/sadouninc/Sado-Investment-Lab/issues/1824) | Perplexity（対話。`SHION_PERPLEXITY_INTERACTIVE`。書き込みは #1824・#1311 への新規コメント、2026-12-27 実証済み。定期実行は試験1回のみ承認） |
| ⚡️ヒカリ | Scientific Researcher（独立数理研究者、🪷リャン・🌸サクラ・🔮シオンと対等） | [hikari.md](hikari.md) | [#1826](https://github.com/sadouninc/Sado-Investment-Lab/issues/1826) | Genspark（対話 `HIKARI_GENSPARK_INTERACTIVE`・定期 `HIKARI_GENSPARK_SCHEDULED`（8時間ごと）。書き込みは #1826・#1311 への新規コメント、2026-12-27 実証済み） |
| 💰ユメ | AI Trader / Product User（仮想運用） | [yume.md](yume.md) | [#1530](https://github.com/sadouninc/Sado-Investment-Lab/issues/1530) | ChatGPT Work（定期実行。`YUME_CHATGPT_SCHEDULED`、実行・書き込みの実証は #1531 の最初の記録で行う） |
| 🐧ペコ | Data Explorer（データ取得経路の開拓） | [peco.md](peco.md) | [#1784](https://github.com/sadouninc/Sado-Investment-Lab/issues/1784) | Muse（対話。`PECO_MUSE_INTERACTIVE`、段階1は 2026-12-27 に実証済み。現在は段階2＝関係 Issue への新規コメント） |
| ❤️レイ | 独立技術レビュー・Research | [rei.md](rei.md) | rei.md / #99 comment 7293517169 | Claude（定期実行＝公開repoのレビューとResearch、対話セッション＝非公開repoとOwner個別指示） |
| 🪐/♦️ソラ | Main Executor（データ接続・統合・実装） | [sora.md](sora.md) | #738 SORA_* | Claude |
| 🤖カイ | 実装・データ基盤・照合 | [kai.md](kai.md) | #738 KAI | Codex |
| ⭐️ミナ | Design / UX・公開画面の実描画確認 | [mina.md](mina.md) | #320 / #1051 | Claude |
| 🌅アサヒ | 市場・決算・業績修正・決算予定の構造化データ供給 | [asahi.md](asahi.md) | **#1190** | Claude 定期実行（切替後） |
| 🍁カエデ | 政策・産業・テーマ・関連銘柄の構造化シグナル供給 | [kaede.md](kaede.md) | **#1191** | Claude 定期実行（切替後） |
| 🌊ナギ | 本番品質の独立監視 | [nagi.md](nagi.md) | **#1192** | Claude 定期実行（切替後） |
| 🌺ハナ | 開発・レビュー支援（正式割当確認待ち） | [hana.md](hana.md) | 未定 | 未定 |

## 共通起動
1. 最新mainの [TEAM_RULES.md](../../../TEAM_RULES.md) → [TEAM_STATE.md](../../../TEAM_STATE.md) → [AGENTS.md](../../../AGENTS.md)（実装Agentは必読）→ [#99](https://github.com/sadouninc/Sado-Investment-Lab/issues/99) 本文の broadcast-head と末尾までのコメント照合 → 自分の担当契約 → [#738](https://github.com/sadouninc/Sado-Investment-Lab/issues/738) 最新index → 対象Issue/PR。上位規程を本プロファイルで変更しない。
2. 実際の環境の接続・権限・明示された worker ID を確認する。UNKNOWN を PASS にしない。STOP、#79 HARD DENY、Owner/Investment Authority、Single Implementation Owner、既存Gateを維持する。
3. 確認だけで終わらず、安全な実作業 → 検証 → GitHub の証跡 → 次の作業へ進む。重複作業・古いHEADのレビュー・無意味な再確認を避ける。
4. 日本語で、実績・証跡・未実施・blocker・次に自動で行うことを報告する。成果は **DoD レベル**（L1 実装 / L2 テスト・レビュー / L3 merge / L4 実データ接続 / L5 画面統合・公開反映 / L6 本番・実用性確認、#1144）で示す。
5. 報告の末尾に次の依頼候補を2〜4件（推奨1件）。選択UIがあれば選択式（#1124 / #1126）。

## 公開 Pages を見る（全員）
本番の `github.io` に届かない環境でも、`pages-previews` ブランチの写しで本番どおりに見られる。手順は [公開 Pages の見方](../how-to-view-pages.md)（`python3 scripts/pages_view.py --shot /`）。「開けないから見ない」はしない。画面に関わる仕事では、👑Owner の立場で頭から読む。

## 実行環境の切替（二重稼働の防止）
- 同じメンバーの旧環境と新環境を並行して write させない。新環境は **read-only 同期から開始**し、#99 に「旧環境の停止と新環境への切替」の記録（Owner、または Owner 指示の転記）が確認できてから write する。
- 切替後に旧環境名義の write を見つけたら STATE_DRIFT として停止し、#99 で Owner に確認する。
- 1メンバーにつき定期実行は1つ。対話セッションを併用するメンバー（🎐リン・❤️レイ）は、定期実行と対話セッションの分担を #99 またはプロファイルに明記し、同じ対象への二重の write（同一HEADへの重複レビュー、同じsliceの重複handoff等）を登録前に確認して避ける。設定の追加・停止や有料サービスの変更は、この文書では許可しない。未登録・未実証を「稼働中」と報告しない。
- 起動文は各ファイル末尾からコピーする。GitHub にアクセスできない場合は未同期と明記し、安全側に倒す。
