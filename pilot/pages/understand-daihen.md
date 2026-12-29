---
layout: site
title: ダイヘンという会社（試作）
description: 企業を理解するページの書き方の実証。文章は直接書き、数字だけを共通のデータから差し込む。
permalink: /pilot/understand/daihen/
---
{% assign d = site.data.pilot.daihen %}

<p class="breadcrumb">試作（#1867）／ 企業を理解する</p>

# ダイヘンという会社

> **このページは試作です。** 今の企業ページ（8月の取引メモを移したもの）と並べて、読みやすさと作りやすさを比べるためのものです。売買の指示ではありません。

## ひとことで

**電気を「送る・ためる・使って加工する」ための機械をつくる会社。** 変電所の変圧器や蓄電池の設備、溶接ロボット、半導体をつくる装置に使う電源などを手がける。大阪の会社で、銘柄コードは6622。

## 何で稼いでいるか

事業は大きく3つ。第1四半期（{{ d.pillars_q1.freshness.label }}）の営業利益で比べると、**AI向けの半導体設備に近い「材料加工」が一番の稼ぎ頭**になっている。

<svg viewBox="0 0 360 200" role="img" aria-label="第1四半期の事業別営業利益" style="width:100%;max-width:560px;height:auto;font-family:inherit">
  <text x="0" y="18" font-size="13" fill="currentColor">材料加工</text>
  <rect x="0" y="26" width="270" height="22" rx="4" fill="#2f7d6d"/>
  <text x="278" y="42" font-size="13" fill="currentColor">27億円</text>
  <text x="0" y="78" font-size="13" fill="currentColor">電力インフラ・蓄電池</text>
  <rect x="0" y="86" width="222" height="22" rx="4" fill="#3d6fb6"/>
  <text x="230" y="102" font-size="13" fill="currentColor">22億円</text>
  <text x="0" y="138" font-size="13" fill="currentColor">工場の自動化</text>
  <rect x="0" y="146" width="41" height="22" rx="4" fill="#9a6b2f"/>
  <text x="49" y="162" font-size="13" fill="currentColor">4億円</text>
  <text x="0" y="194" font-size="10" fill="currentColor" opacity="0.6">第1四半期（4〜6月）の事業ごとの営業利益</text>
</svg>

| 事業 | 何をつくっているか | なぜ伸びているか |
|---|---|---|
| 材料加工 | 半導体の製造装置に組み込む高周波の電源など | 生成AI・データセンター向けの半導体投資が増えている |
| 電力インフラ・蓄電池 | 変圧器、送配電の設備、蓄電池の設備 | 電気の使用量が増え、送電網の増強と再エネ用の蓄電が必要になっている |
| 工場の自動化 | 溶接ロボット、半導体ウエハーの搬送ロボット | 工場の設備投資の回復待ち。先端の半導体向けの搬送は伸びている |

## よく誤解されやすいところ

- **「AI関連株」だけで説明すると外れやすい。** AIが直接効くのは材料加工。電力インフラは電力需要と送電網の投資、工場の自動化は製造業の景気で動く。3つは別の波に乗っている。
- **受注が多い＝すぐ利益、ではない。** 電力インフラ・蓄電池は大型の案件が多く、受注してから売上になるまで時間がかかる。第1四半期は受注が大きく増えたのに、前の年の大口案件の反動で売上・利益は減っていた。

## 数字の位置（いま）

| | 値 | いつの数字か |
|---|---:|---|
| 株価 | {{ d.price.value }} | {{ d.price.freshness.label }} |
| 会社の今期予想（1株あたり利益） | {{ d.eps.guidance }} | 10月の上方修正のあと |
| 市場の予想（同） | {{ d.eps.consensus }} | {{ d.eps.consensus_freshness.label }} |
| 株価 ÷ 会社予想の利益（PER） | {{ d.per.guidance }} | 上の株価で計算 |

株式は2026年10月1日に1株を5株に分けた（分割）。上の数字はすべて分割後の基準。

## サドの研究の状態

- 見立て（仮説）：**{{ d.hypothesis.summary.conclusion }}**（状態：{% if d.hypothesis.status == "ACTIVE" %}検証中{% else %}{{ d.hypothesis.status }}{% endif %}）
- 気をつけること：{{ d.hypothesis.summary.caution }}
- 足りないもの：部門ごとの中間期の数字と、日々の株価が共通のデータにまだ入っていない。

今の判断の材料は「[ダイヘンをどう見るか]({{ '/pilot/decide/daihen/' | relative_url }})」にまとめている。

---

<small>出どころ：会社の決算短信（第1四半期・中間）、市場予想（Twelve Data、二次情報）、サドの研究記録。数字は {{ d.generated_on }} に共通のデータから差し込み。</small>
