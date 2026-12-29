---
layout: site
title: ダイヘンをどう見るか（試作）
description: 判断するページの書き方の実証。文章は直接書き、数字だけを共通のデータから差し込む。
permalink: /pilot/decide/daihen/
---
{% assign d = site.data.pilot.daihen %}

<p class="breadcrumb">試作（#1867）／ 判断する</p>

# ダイヘンをどう見るか

> **このページは試作です。** 文章と図は直接書き、株価や予想などの数字だけを共通のデータから自動で差し込んでいます。今の「判断する」ページと並べて、読みやすさと作りやすさを比べるためのものです。売買の指示ではありません。

## 3行でいうと

1. **見立て**：{{ d.hypothesis.summary.conclusion }}
2. **今の位置**：会社は11月の中間決算で、純利益の通期予想を**200億円**に据え置いた（8月時点の165億円から10月に引き上げ済み）。サドが8月に置いた基本の見立て（170億円）は、もう会社の予想を下回っている。
3. **次に見ること**：{{ d.hypothesis.summary.next_check }}

## 3本の柱は、利益になる時期がずれている

ダイヘンの利益は1本の話ではない。3つの事業が、それぞれ違うタイミングで効いてくる、というのが見立ての中心。

<svg viewBox="0 0 720 260" role="img" aria-label="3つの事業が利益になる時期の図" style="width:100%;max-width:720px;height:auto;font-family:inherit">
  <text x="160" y="24" font-size="13" fill="currentColor" opacity="0.7">いま</text>
  <text x="400" y="24" font-size="13" fill="currentColor" opacity="0.7">数四半期あと</text>
  <text x="610" y="24" font-size="13" fill="currentColor" opacity="0.7">その先</text>
  <line x1="150" y1="34" x2="700" y2="34" stroke="currentColor" opacity="0.25"/>
  <rect x="150" y="50" width="300" height="46" rx="8" fill="#2f7d6d" opacity="0.85"/>
  <text x="162" y="78" font-size="15" fill="#fff">材料加工：AI向けの半導体設備で、すでに利益</text>
  <rect x="300" y="110" width="330" height="46" rx="8" fill="#3d6fb6" opacity="0.85"/>
  <text x="312" y="138" font-size="15" fill="#fff">電力インフラ・蓄電池：受注は多い → 売上は後から</text>
  <rect x="470" y="170" width="230" height="46" rx="8" fill="#9a6b2f" opacity="0.85"/>
  <text x="482" y="198" font-size="15" fill="#fff">工場の自動化：回復待ち</text>
  <text x="10" y="78" font-size="13" fill="currentColor">柱1</text>
  <text x="10" y="138" font-size="13" fill="currentColor">柱2</text>
  <text x="10" y="198" font-size="13" fill="currentColor">柱3</text>
  <text x="150" y="246" font-size="12" fill="currentColor" opacity="0.6">図はサドの見立てを表したもの。期間の長さは目安で、数字ではない。</text>
</svg>

数字で見ると、第1四半期（{{ d.pillars_q1.freshness.label }}）の段階で違いがはっきりしていた。**受注 ÷ 売上**が1を大きく超えている柱ほど、「これから売上になる仕事」を多く抱えている。

| 事業 | 受注 | 売上 | 営業利益 | 受注÷売上 |
|---|---:|---:|---:|---:|
{% for p in d.pillars_q1.rows %}| {{ p.name }} | {{ p.orders }} | {{ p.revenue }} | {{ p.profit }} | {{ p.book_to_bill }} |
{% endfor %}

電力インフラ・蓄電池は、受注が売上のほぼ2倍。ここが売上と利益に変わっていくかが、見立ての一番の分かれ目になる。

## 株価は、どの予想に対して高い・安い？

同じ株価でも、どの利益予想で割るかで見え方が変わる。

| 誰の予想か | 1株あたり利益（今期） | 株価 ÷ 利益（PER） |
|---|---:|---:|
| 会社の予想 | {{ d.eps.guidance }} | {{ d.per.guidance }} |
| 市場の予想（アナリスト{{ d.eps.consensus_analysts }}人の平均） | {{ d.eps.consensus }} | {{ d.per.consensus }} |
| サドの基本の見立て | {{ d.eps.sado_base }} | {{ d.per.sado_base }} |

株価は **{{ d.price.value }}**（{{ d.price.freshness.label }}）で計算。

- 会社の予想が一番強く、市場の予想はその少し下。サドの見立ては一番慎重。
- サドの見立ては**8月に作ったまま**で、その後の会社の上方修正を反映していない。比べる前に、見立てを今の数字で作り直す必要がある。
{% if d.price.freshness.stale %}- **株価が古い**：共通のデータにダイヘンの日々の株価がなく、{{ d.price.freshness.label }}の値を使っている。PER は目安としてだけ見てほしい。{% endif %}

## 中間決算で何が分かったか

11月5日に出た中間決算（4〜9月）は、前の年より大きく伸びた。

| | 中間期の実績 | 前の年との比較 |
|---|---:|---:|
| 売上 | 1,261億円 | +19.8% |
| 営業利益 | 111億円 | +60.0% |
| 純利益 | 74億円 | +42.5% |

通期の予想は据え置き（売上3,000億円・営業利益300億円・純利益200億円）。営業利益は、通期予想の37%を上半期で稼いだ計算で、残りは下半期に偏っている。（[決算短信]({{ d.midterm.source_url }})）

部門ごとの中間期の数字は、まだ共通のデータに入っていない。「電力インフラの受注が売上に変わり始めたか」は、ここが入るまで確かめられない。

## 見立てが続くために必要なこと

- 材料加工（AI向けの半導体設備）の多い受注が、この先も売上と利益に変わり続ける
- 電力インフラ・蓄電池で増えた受注が、次の四半期以降に売上と利益になって出てくる

## 見立てを考え直すサイン

- 材料加工の受注が急に減り、AI・データセンターの投資が鈍ったと分かる
- 電力インフラ・蓄電池の受注が、長いあいだ売上と利益にならない
- 会社全体の営業利益が、会社の計画を何度も下回る

## 次の決算

第3四半期の決算日は、12/11 時点で会社のIRカレンダーにまだ載っていない。載ったら、ここで確かめるのは次の2つ：

1. 電力インフラ・蓄電池の売上が、受注に追いついてきたか
2. 会社の通期予想（純利益200億円）が、さらに上がるか、据え置きか

---

<small>数字の出どころ：会社の決算短信、市場予想（Twelve Data、二次情報）、サドの研究記録（{{ d.eps.sado_base_freshness.label }}）。ページの数字は {{ d.generated_on }} に共通のデータから差し込み。</small>
