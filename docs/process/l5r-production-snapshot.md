# 本番の写し `production/` を取り出して描画する手順（#1525）

担当: 🪐ソラ（SORA_SCHEDULED）。Refs #1523, #1144, #950。

公開URLに届かない環境で、本番で deploy したのと同じバイト（`pages-previews` ブランチの `production/`、#1523）を
本番と同じパス `/Sado-Investment-Lab/` で配信し、スマホ幅・PC幅 × ライト・ダークで描画するための手順です。

**この文書は手順だけです。** L5 / L5-R の定義は `TEAM_STATE.md` と `docs/process/agent-profiles/mina.md` が正で、
この写しを L5-R として扱えるかは⭐️ミナが判断します（#1523「⭐️ミナへ」節）。

## 1. 取り出す元を取ってくる（fetch は自分で行う）

スクリプトはネットワークに出ません。ローカルの git にある `pages-previews` だけを読みます。

```bash
git fetch --no-tags --depth=1 origin \
  +refs/heads/pages-previews:refs/remotes/origin/pages-previews
```

partial clone（`--filter=blob:none` などで取った clone）では使いません。足りない blob を `git show` / `git archive` が
取りに行くことがあるためです（git 2.44 以降はスクリプト側で `GIT_NO_LAZY_FETCH=1` を設定して止めます）。

## 2. コマンド

```bash
python3 scripts/production_snapshot_render.py \
  --expect-sha <確認したい公開 commit（7桁以上）> \
  --route /risk-preflight/ --route / \
  --viewports 1280 \
  --out-dir /tmp/l5r-<commit>
```

- `--expect-sha`: 確認したい公開 commit。前方一致でよいが7桁以上。`production-snapshot.json` の `source_sha` と合わなければ描画しません。
- `--route`（複数可）/ `--routes-file`（1行1 route、`#` はコメント）: `/Sado-Investment-Lab/` を除いたパス。
- `--viewports`: 320 と 390 は常に含まれます。PC 幅も見るときは `--viewports 1280` を足します。
- `--themes`: 既定 `light,dark`（`data-theme` で切り替え）。
- `--ref`: 既定 `origin/pages-previews`。`--repo`: 既定はカレントディレクトリ。

作業ツリー・現在のブランチは変わりません（`git show` / `git archive` で一時ディレクトリへ取り出します）。
ページから他のオリジンへ出る要求は止めて件数を数えます。

### 終了コード

| コード | 意味 |
| --- | --- |
| 0 | すべて描画できた |
| 1 | 一部のページが描画できなかった（summary に行として残る）、または描画が途中で止まった（summary の `problems` に理由） |
| 2 | 引数の誤り（短すぎる SHA など） |
| 3 | Playwright / Chromium が使えない |
| 4 | 照合できない — **描画していない** |

4 になるのは次のどれかのときです: `production-snapshot.json` が無い・JSON として読めない、`production` が `true` でない、
`rewritten` が `false` でない、`base_path` が無い、`source_sha` が `--expect-sha` と合わない、ref がローカルに無い。

## 3. `render-summary.json` の読み方

`--out-dir` に画像（`00-risk-preflight-390-dark.png` のような名前）と `render-summary.json` が出ます。

- `status`: `RENDERED` / `RENDER_FAILURES` / `CHECK_FAILED` / `NO_BROWSER`。`problems` に理由。
- `source_sha`・`run_id`・`run_attempt`・`event`: どの本番 run の写しか。**照合にはこの `run_id` と `source_sha` を使います。**
- `deployed_at`: snapshot を作った時刻です（commit の時刻でも、公開URLに反映された時刻でもありません）。
- `ref_commit`: 読んだ `pages-previews` の先端 commit。
- `pages[]`: 1枚ごとに `route`・`viewport`・`theme`・`http_status`・`image`・`render_error`。描画できなかったページも
  `render_error` 付きで残ります（黙って落としません）。
- `blocked_external_requests`: 止めた外部への要求の数。外部のフォントやスクリプトに頼る表示は、写しでは再現されません。

記録するときは、`source_sha`・`run_id`・幅・テーマと、公開URLそのものはまだ確認していないことを並べて書きます。
