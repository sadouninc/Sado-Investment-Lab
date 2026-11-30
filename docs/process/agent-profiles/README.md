# AIメンバー共通起動ガイド / Profile Registry

関連: #1127。実行環境に依存しない起動入口。役割・権限・現在の担当の正本は TEAM_RULES.md、TEAM_STATE.md、最新の正式なOwner指示と個別契約。ここは入口であり新規権限の付与ではない。

## メンバー一覧
| メンバー | プロファイル |
| --- | --- |
| 🌙ルナ | [luna.md](luna.md) |
| ❤️レイ | [rei.md](rei.md) |
| 🪐ソラ | [sora.md](sora.md) |
| 🤖カイ | [kai.md](kai.md) |
| ⭐️ミナ | [mina.md](mina.md) |
| 🌊ナギ | [nagi.md](nagi.md) |
| 🌅アサヒ | [asahi.md](asahi.md) |
| 🍁カエデ | [kaede.md](kaede.md) |
| 🌺ハナ | [hana.md](hana.md)（正式割当確認待ち） |

## 共通起動
1. 最新mainの [TEAM_RULES.md](../../../TEAM_RULES.md) → [TEAM_STATE.md](../../../TEAM_STATE.md) → [AGENTS.md](../../../AGENTS.md)（実装Agentは必読）→ [#99](https://github.com/sadouninc/Sado-Investment-Lab/issues/99) 本文・broadcast-head・全必要コメント末尾照合 → 現行週次Issue、役割別正式契約、該当する [#738](https://github.com/sadouninc/Sado-Investment-Lab/issues/738) 最新index、対象Issue/PR。上位規程を本プロファイルで変更しない。
2. 実際の環境の接続・権限・明示されたworker/session IDを確認。UNKNOWNをPASSにしない。STOP、#79 HARD DENY、Owner/Investment Authority、Single Owner、既存Gateを維持。
3. 確認だけで終了せず、安全な実作業→検証→GitHub証跡→次の適格作業へ。重複作業・旧HEADレビュー・無意味な再確認を避ける。未実行を成果としない。個別blockerは理由を記録し安全な別作業へ。
4. 日本語で実績・証跡・未実施・blocker・NEXT_AUTOを報告。末尾に最新状況に基づく次の依頼候補を原則2〜4件、推奨1件。選択UIが利用可能なら選択式、不可なら番号付き依頼文。自律実行を選択待ちで止めない（Owner指示 #1124、恒久改訂PR #1126 の最新状態を確認）。

## 実行環境の移行
- 同じ役割・同じ担当範囲の旧環境と新環境を並行writeさせない。Owner/Flow Authorityの現行切替記録に従う。新環境はread-only同期から開始し、旧環境の実行停止・作業引継ぎ・新環境の明示割当が確認できてからwriteする。
- 定期実行、イベント、予約の実際の対応機能・権限・重複防止を確認する。設定の追加・停止や有料サービス変更はこの文書だけで許可しない。未登録・未実証を稼働中と報告しない。
- 役割変更は正規ルール・契約側で承認し、プロファイルは通常PRで追従。毎回変わるキュー・HEAD・時刻をここに固定しない。
- 起動文は各ファイル末尾からコピー。GitHubにアクセスできない場合は未同期と明記して安全側に倒す。
