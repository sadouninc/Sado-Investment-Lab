---
layout: site
title: Home
description: 投資判断の流れと今日見る入口を30秒で把握するSado Investment OS
permalink: /
---

<link rel="stylesheet" href="{{ '/assets/design-system.css' | relative_url }}">
<link rel="stylesheet" href="{{ '/assets/images/home-os-map.css' | relative_url }}">

<div class="codex-page-shell home-os-shell">
  <header class="codex-page-header home-os-header">
    <p class="eyebrow">SADO INVESTMENT OS</p>
    <h1>今日の投資判断を、ここから始める。</h1>
    <p class="lead">市場を観測し、企業を理解し、仮説を立て、判断し、売買前確認と振り返りまでを一つの循環として辿る入口です。</p>
  </header>

  <section class="home-os-section home-today" aria-labelledby="today-title">
    <p class="eyebrow">TODAY</p>
    <h2 id="today-title">今日見る</h2>
    <p>ホームでは独自の売買判定や優先順位のスコアは作りません。既存の閲覧専用の画面へ直接進みます。</p>
    <div class="codex-summary-grid home-today-grid">
<article class="codex-summary-card home-priority-first" data-availability="available"><span class="codex-status-chip" data-state="normal">利用可能</span><h3>朝の市場状況を見る</h3><p>Morning Reportで市場環境を確認し、気になる変化から必要な画面へ進みます。</p><a class="codex-action codex-action--primary" aria-label="朝の市場状況を見るを開く" href="{{ '/reports/morning/' | relative_url }}">開く</a></article>
<article class="codex-summary-card home-priority-first" data-availability="available"><span class="codex-status-chip" data-state="normal">利用可能</span><h3>ダイヘン 投資判断コックピット</h3><p>前回からの変化と投資仮説をDecision Cockpitで確認します。</p><a class="codex-action codex-action--primary" aria-label="ダイヘン 投資判断コックピットを開く" href="{{ '/decision-cockpit/daihen/' | relative_url }}">開く</a></article>
<article class="codex-summary-card home-priority-first" data-availability="available"><span class="codex-status-chip" data-state="normal">利用可能</span><h3>売買前の影響を確認する</h3><p>ポートフォリオへの影響を売買前確認で点検します。</p><a class="codex-action codex-action--primary" aria-label="売買前の影響を確認するを開く" href="{{ '/risk-preflight/' | relative_url }}">開く</a></article>
</div>
    <!-- #1816（#1647 S3、⭐️ミナ D2）: 研究速報への導線。件数・最新時刻はホームの生成時に read model が無いため出さない（リンクだけ）。 -->
    <!-- #1829（⭐️ミナ P3-1・P3-3）: 上の3枚のカードと同じ「説明 → ボタン」の順。表示文字列と同じ aria-label は付けない。 -->
    <p class="home-research-feed-entry">研究員が見つけたニュース・一次資料の第一報を新しい順に確認します（レビュー前の内容を含みます）。</p>
    <p><a class="codex-action codex-action--secondary" href="{{ '/research-feed/' | relative_url }}">研究速報を開く</a></p>
  </section>

  <section class="home-os-section" aria-labelledby="status-title">
    <p class="eyebrow">STATUS</p>
    <h2 id="status-title">重要な変化・状態</h2>
    <div class="codex-alert" data-state="unavailable">
      <strong>Homeでの鮮度・重要変化の自動集約は未接続です</strong>
      <p>取得できていない状態を「問題なし」「最新」とは扱いません。PR2で既存Morning / Review等のread modelへ接続します。</p>
    </div>
  </section>

  <section class="home-os-section" aria-labelledby="map-title">
    <p class="eyebrow">INVESTMENT LOOP</p>
    <h2 id="map-title">Investment OS 全体像</h2>
    <p class="home-os-loop">観測 → 発見 → 理解 → 仮説 → 判断 → 売買前確認 → 執行/記録 → 検証/学習 → 次の観測</p>
    <p>9段階を一度に暗記する必要はありません。いまの目的に近い入口から入り、必要な情報だけ確認して次へ進みます。</p>
    <div class="home-os-map" aria-label="Investment OS 9段階">
<article class="codex-summary-card home-os-stage" data-stage-id="observe"><div class="home-os-stage__number" aria-hidden="true">01</div><div><div class="home-os-stage__header"><h3>観測する</h3><span class="codex-status-chip" data-state="normal">利用可能</span></div><p>市場・ニュース・イベントの変化を捉える。</p><a class="codex-action codex-action--secondary" href="{{ '/reports/morning/' | relative_url }}">AI Morning Reports</a></div></article>
<article class="codex-summary-card home-os-stage" data-stage-id="discover"><div class="home-os-stage__number" aria-hidden="true">02</div><div><div class="home-os-stage__header"><h3>銘柄を探す</h3><span class="codex-status-chip" data-state="normal">利用可能</span></div><p>資金の流れや市場フェーズから候補を見つける。</p><a class="codex-action codex-action--secondary" href="{{ '/research/market-phase/ai-semiconductor/' | relative_url }}">Market Phase</a></div></article>
<article class="codex-summary-card home-os-stage" data-stage-id="understand"><div class="home-os-stage__number" aria-hidden="true">03</div><div><div class="home-os-stage__header"><h3>企業を理解する</h3><span class="codex-status-chip" data-state="normal">利用可能</span></div><p>事業・利益の仕組みと見立てが変わる条件を確認する。</p><a class="codex-action codex-action--secondary" href="{{ '/companies/' | relative_url }}">Company Research</a></div></article>
<article class="codex-summary-card home-os-stage" data-stage-id="hypothesize"><div class="home-os-stage__number" aria-hidden="true">04</div><div><div class="home-os-stage__header"><h3>仮説を組み立てる</h3><span class="codex-status-chip" data-state="normal">利用可能</span></div><p>投資仮説と評価軸を整理し、反証条件を明確にする。</p><a class="codex-action codex-action--secondary" href="{{ '/framework/' | relative_url }}">Framework</a></div></article>
<article class="codex-summary-card home-os-stage" data-stage-id="decide"><div class="home-os-stage__number" aria-hidden="true">05</div><div><div class="home-os-stage__header"><h3>判断する</h3><span class="codex-status-chip" data-state="normal">利用可能</span></div><p>前回との差・市場期待との差・仮説の状態をまとめて確認する。</p><a class="codex-action codex-action--secondary" href="{{ '/decision-cockpit/daihen/' | relative_url }}">Decision Cockpit</a></div></article>
<article class="codex-summary-card home-os-stage" data-stage-id="pretrade"><div class="home-os-stage__number" aria-hidden="true">06</div><div><div class="home-os-stage__header"><h3>売買前確認</h3><span class="codex-status-chip" data-state="normal">利用可能</span></div><p>実行前にポートフォリオへの影響とリスクを確認する。</p><a class="codex-action codex-action--secondary" href="{{ '/risk-preflight/' | relative_url }}">Risk Preflight</a></div></article>
<article class="codex-summary-card home-os-stage" data-stage-id="record"><div class="home-os-stage__number" aria-hidden="true">07</div><div><div class="home-os-stage__header"><h3>執行・記録</h3><span class="codex-status-chip" data-state="normal">利用可能</span></div><p>実際の売買と、その時点の判断を履歴として残す。</p><a class="codex-action codex-action--secondary" href="{{ '/trade-journal/' | relative_url }}">Trade Journal</a></div></article>
<article class="codex-summary-card home-os-stage" data-stage-id="learn"><div class="home-os-stage__number" aria-hidden="true">08</div><div><div class="home-os-stage__header"><h3>検証・学習</h3><span class="codex-status-chip" data-state="normal">利用可能</span></div><p>過去の実取引を検証し、勝ち方・負け方を次の判断へ戻す。</p><a class="codex-action codex-action--secondary" href="{{ '/trade-analysis/' | relative_url }}">Trade Analysis</a></div></article>
<article class="codex-summary-card home-os-stage" data-stage-id="observe_next"><div class="home-os-stage__number" aria-hidden="true">09</div><div><div class="home-os-stage__header"><h3>次の観測へ</h3><span class="codex-status-chip" data-state="normal">利用可能</span></div><p>学びを持って再び市場を観測し、次の変化を捉える。</p><a class="codex-action codex-action--secondary" href="{{ '/market-analysis/' | relative_url }}">Market Analysis</a></div></article>
</div>
  </section>

  <section class="home-os-section" aria-labelledby="entry-title">
    <p class="eyebrow">PRIMARY ENTRIES</p>
    <h2 id="entry-title">主要入口</h2>
    <div class="codex-summary-grid home-primary-grid">
      <article class="codex-summary-card"><h3>銘柄を探す</h3><p>市場フェーズや資金の流れから候補を見る。</p><a class="codex-action codex-action--secondary" href="{{ '/research/market-phase/ai-semiconductor/' | relative_url }}">Market Phase</a></article>
      <article class="codex-summary-card"><h3>企業を理解する</h3><p>事業・利益構造と投資仮説の材料を確認する。</p><a class="codex-action codex-action--secondary" href="{{ '/companies/' | relative_url }}">Company Research</a></article>
      <article class="codex-summary-card"><h3>判断する</h3><p>前回との差と仮説の状態をDecision Cockpitで確認する。</p><a class="codex-action codex-action--secondary" href="{{ '/decision-cockpit/daihen/' | relative_url }}">Decision Cockpit</a></article>
      <article class="codex-summary-card"><h3>売買前確認</h3><p>実行前にポートフォリオへの影響を確認する。</p><a class="codex-action codex-action--secondary" href="{{ '/risk-preflight/' | relative_url }}">Risk Preflight</a></article>
      <article class="codex-summary-card"><h3>振り返る</h3><p>売買記録と実取引分析から次の判断を改善する。</p><a class="codex-action codex-action--secondary" href="{{ '/trade-journal/' | relative_url }}">Trade Journal</a></article>
    </div>
    <!-- legacy build_risk_preflight marker: ## 🛡️ 売買前のポートフォリオ確認 -->
  </section>

  <details class="codex-disclosure home-research-tools">
    <summary>その他の研究・診断ツール</summary>
    <div class="codex-disclosure__body">
      <ul>
        <li><a href="{{ '/research/investor-dna/' | relative_url }}">Investor DNA</a> — 実取引から得意・不得意の原因を確認</li>
        <li><a href="{{ '/research/morning-dataset/' | relative_url }}">Morning Dataset</a> — 朝の分析に使うFact・Featureと鮮度を確認</li>
        <li><a href="{{ '/research/ai-key-person-watch/' | relative_url }}">AI Key Person Watch</a> — AI主要人物の重要差分を確認</li>
        <li><a href="{{ '/architecture/' | relative_url }}">Architecture</a> — Investment Decision OSと分析基盤の設計を確認</li>
      </ul>
    </div>
  </details>

  <details class="codex-disclosure home-os-notes">
    <summary>このHomeがしないこと</summary>
    <div class="codex-disclosure__body">
      <ul>
        <li>Home専用のCanonical truthを作らない</li>
        <li>BUY / SELLや独自priority scoreを生成しない</li>
        <li>missing / stale / unavailableを正常値へ丸めない</li>
        <li>既存URLやdeep-linkを置き換えない</li>
      </ul>
    </div>
  </details>
</div>
