# 💹 業種の資金の動き（Sector Rotation）— TOPIX-17

**今日どの業種へ資金が入り始めているか**を、最新確定営業日の状態の変化から確認します。

## 今日の業種の動き

<div id="sector-rotation-summary" class="notice-card" aria-live="polite">
  <strong>最新確定営業日の業種の状態を確認中...</strong>
</div>

<p id="sector-rotation-cold-explanation" class="muted">静穏（COLD）は「資金流入のサインがまだ無い」状態です。TOPIXと同じくらいの動き（中立）の業種も、TOPIXより弱い業種も、同じ静穏に入ります。どちらかは、Home の「市場・テーマの動き」にある各業種の「TOPIX比」で確認してください。静穏を弱気・売り推奨とは解釈しません。</p>

<p id="sector-rotation-state-caveat" class="muted">業種の状態は、いまの資金の動きを示す指標です。その後の値動きとの関係は検証中で、まだ判断できません（記録の集計と限界: <a href="https://github.com/sadouninc/Sado-Investment-Lab/issues/1466">#1466</a>）。</p>

<div id="sector-rotation-focus" class="content-grid" aria-live="polite"></div>

<details>
<summary><strong>この画面の見方・データ契約</strong></summary>

TOPIX-17業種の資金の動き（Sector Money Flow）の**最新確定営業日**を、前回の状態との差と一緒に確認する読み取り専用ダッシュボードです。

単なる当日騰落率ランキングではありません。#112 Detectorが生成した既存の状態（state）・スコア（score）をそのまま読み、**静穏（COLD）→ 温まり始め（WARMING）**、**温まり始め（WARMING）→ 資金流入（INFLOW）**のような資金流入の初動と、高温（HOT）・過熱（OVERHEATED）のような既に温度が高い状態を分けて確認します。

> このページはBUY / SELLを生成しません。Detector thresholdやscoreをブラウザ側で再計算せず、Canonical `sector-history.jsonl` の値だけを表示します。

### 見方

- **前回 → 現在**: 同じ業種の直前の確定データ（canonical snapshot）からの状態の変化です。
- **静穏（COLD）**: 資金流入のサインがまだ無い状態です。中立の業種も、TOPIXより弱い業種も含みます。弱気・売り推奨ではありません。
- **温まり始め（WARMING）・資金流入（INFLOW）**: 初動候補として確認する状態です。BUY推奨ではありません。
- **高温（HOT）・過熱（OVERHEATED）**: すでに温度が高い状態で、初動とは分けて扱います。
- **騰落の広がり（Breadth）—**: TOPIX-17 ETFの代理データ（proxy contract）で取得できない場合があります。`0`とは解釈しません。
- 古い・取得できなかった実行（stale / unavailable run）は確定履歴（canonical history）へ保存されないため、空データを静穏（COLD）として表示しません。

### データ契約（Data Contract）

- 業種の履歴: `data/generated/public/money-flow/sector-history.jsonl`
- `kind=SECTOR` のみ表示し、テーマ（Theme snapshot）と同じランキングへ混ぜません。
- 最新表示は全業種で共通する最新の基準日（`as_of`）の行だけを対象にします。
- `previous_state` / `state` / `flow_score` / 各スコア軸はCanonical値をそのまま表示します（状態と業種名は表示名だけを日本語にします）。
- 欠損値は `—` と表示し、0へ変換しません。

</details>

## 全業種の詳細

<div id="sector-rotation-table" class="table-scroll"></div>

<script>
(() => {
  const RAW_BASE = 'https://raw.githubusercontent.com/sadouninc/Sado-Investment-Lab/main/';
  const HISTORY_URL = RAW_BASE + 'data/generated/public/money-flow/sector-history.jsonl';
  const summary = document.getElementById('sector-rotation-summary');
  const focus = document.getElementById('sector-rotation-focus');
  const table = document.getElementById('sector-rotation-table');
  const stateOrder = ['WARMING', 'INFLOW', 'COLD', 'HOT', 'OVERHEATED'];
  // 表示名だけ。Home（.github/pages/enrich_home_today.py の SECTOR_STATE_LABELS・
  // SECTOR_NAME_JA）と同じ対応。共通化は別 slice（#1381 Non-goals）。
  const STATE_LABELS = {
    COLD: '静穏',
    WARMING: '温まり始め',
    INFLOW: '資金流入',
    HOT: '高温',
    OVERHEATED: '過熱',
  };
  const SECTOR_NAME_JA = {
    'sector:foods': '食品',
    'sector:energy-resources': 'エネルギー資源',
    'sector:construction-materials': '建設・資材',
    'sector:raw-materials-chemicals': '素材・化学',
    'sector:pharmaceutical': '医薬品',
    'sector:automobiles-transportation-equipment': '自動車・輸送機',
    'sector:steel-nonferrous': '鉄鋼・非鉄',
    'sector:machinery': '機械',
    'sector:electric-appliances-precision': '電機・精密',
    'sector:it-services': '情報通信・サービスその他',
    'sector:electric-power-gas': '電力・ガス',
    'sector:transportation-logistics': '運輸・物流',
    'sector:commercial-wholesale': '商社・卸売',
    'sector:retail': '小売',
    'sector:banks': '銀行',
    'sector:financial-ex-banks': '金融（除く銀行）',
    'sector:real-estate': '不動産',
  };

  const esc = (value) => String(value ?? '')
    .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;').replaceAll("'", '&#039;');
  const num = (value, digits = 1) => value == null || value === '' || !Number.isFinite(Number(value))
    ? '—' : Number(value).toFixed(digits);

  // 既知の状態は「日本語名（元の値）」、未知の値はそのまま出す。
  function stateLabel(value) {
    if (!value) return '—';
    const label = STATE_LABELS[value];
    return label ? `${label}（${value}）` : String(value);
  }

  function sectorName(row) {
    return SECTOR_NAME_JA[row.id] || row.name || row.id;
  }

  // ⭐️ミナ Design Gate 6236231272 B1: 日本語の業種名が1文字ずつ縦に折れないよう、
  // 語の途中では折らず「・」の後だけで折る。「意味」列は1行。
  const SECTOR_NAME_STYLE = 'display:inline-block;min-width:7em;word-break:keep-all;overflow-wrap:normal';
  const NOWRAP_STYLE = 'white-space:nowrap';

  function sectorNameCell(row) {
    const html = esc(sectorName(row)).replaceAll('・', '・<wbr>');
    return `<span class="sector-rotation-name" style="${SECTOR_NAME_STYLE}">${html}</span>`;
  }

  function transition(row) {
    const previous = stateLabel(row.previous_state);
    const current = row.state ? stateLabel(row.state) : '状態不明（UNKNOWN）';
    return `${previous} → ${current}`;
  }

  function transitionClass(row) {
    const key = `${row.previous_state || ''}->${row.state || ''}`;
    if (key === 'COLD->WARMING' || key === 'WARMING->INFLOW') return '資金流入初動';
    if (row.state === 'WARMING' || row.state === 'INFLOW') return '初動候補';
    if (row.state === 'HOT' || row.state === 'OVERHEATED') return '高温';
    return '通常';
  }

  function renderFocus(rows, newest) {
    const transitions = rows.filter((row) =>
      (row.previous_state === 'COLD' && row.state === 'WARMING') ||
      (row.previous_state === 'WARMING' && row.state === 'INFLOW')
    );
    const early = rows.filter((row) => row.state === 'WARMING' || row.state === 'INFLOW');
    const selected = [...transitions, ...early.filter((row) => !transitions.includes(row))]
      .sort((a, b) => Number(b.scores?.acceleration ?? -Infinity) - Number(a.scores?.acceleration ?? -Infinity))
      .slice(0, 3);

    if (!selected.length) {
      focus.innerHTML = '<div class="content-card"><strong>新しい資金流入初動は未検出</strong><span>温まり始め（WARMING）・資金流入（INFLOW）の新規候補はありません。静穏（COLD）を弱気や売り推奨とは解釈しません。</span></div>';
      return;
    }

    focus.innerHTML = selected.map((row) => {
      const scores = row.scores || {};
      return `<div class="content-card">`
        + `<strong>${esc(sectorName(row))}</strong>`
        + `<span>${esc(transition(row))} · ${esc(transitionClass(row))}</span>`
        + `<span>加速（Acceleration） ${num(scores.acceleration)} / 流入スコア（Flow） ${num(row.flow_score)}</span>`
        + `<span class="muted">基準日 ${esc(newest)}</span>`
        + `</div>`;
    }).join('');
  }

  function render(rows) {
    const sectors = rows.filter((row) => row && row.kind === 'SECTOR' && row.id && row.as_of);
    if (!sectors.length) {
      summary.innerHTML = '<strong>データなし（NO DATA）</strong><p>業種の確定データ（canonical snapshot）はまだ公開されていません。空データを静穏（COLD）として補完しません。</p>';
      focus.innerHTML = '';
      table.innerHTML = '';
      return;
    }

    const newest = sectors.map((row) => String(row.as_of)).sort().at(-1);
    const latest = sectors.filter((row) => String(row.as_of) === newest);
    const early = latest.filter((row) => row.state === 'WARMING' || row.state === 'INFLOW');
    const transitions = latest.filter((row) =>
      (row.previous_state === 'COLD' && row.state === 'WARMING') ||
      (row.previous_state === 'WARMING' && row.state === 'INFLOW')
    );

    latest.sort((a, b) => {
      const aState = stateOrder.indexOf(a.state);
      const bState = stateOrder.indexOf(b.state);
      const stateDiff = (aState < 0 ? 99 : aState) - (bState < 0 ? 99 : bState);
      if (stateDiff) return stateDiff;
      const aAccel = Number.isFinite(Number(a.scores?.acceleration)) ? Number(a.scores.acceleration) : -Infinity;
      const bAccel = Number.isFinite(Number(b.scores?.acceleration)) ? Number(b.scores.acceleration) : -Infinity;
      return bAccel - aAccel || String(a.name || a.id).localeCompare(String(b.name || b.id), 'ja');
    });

    summary.innerHTML = `<strong>最新確定営業日: ${esc(newest)}</strong>`
      + `<p>TOPIX-17の${latest.length}業種 / 温まり始め・資金流入 ${early.length}件 / 新しい状態の変化 ${transitions.length}件。</p>`;
    renderFocus(latest, newest);

    table.innerHTML = '<table><thead><tr>'
      + '<th>業種</th><th>前回 → 現在</th><th style="' + NOWRAP_STYLE + '">意味</th><th>流入スコア（Flow）</th><th>相対強度（RS）</th><th>出来高（Activity）</th><th>騰落の広がり（Breadth）</th><th>過熱度（Heat）</th><th>加速（Acceleration）</th><th>基準日</th>'
      + '</tr></thead><tbody>'
      + latest.map((row) => {
        const scores = row.scores || {};
        return `<tr><td>${sectorNameCell(row)}</td>`
          + `<td><strong>${esc(transition(row))}</strong></td>`
          + `<td style="${NOWRAP_STYLE}">${esc(transitionClass(row))}</td>`
          + `<td>${num(row.flow_score)}</td>`
          + `<td>${num(scores.relative_strength)}</td>`
          + `<td>${num(scores.activity)}</td>`
          + `<td>${num(scores.breadth)}</td>`
          + `<td>${num(scores.heat)}</td>`
          + `<td>${num(scores.acceleration)}</td>`
          + `<td style="${NOWRAP_STYLE}">${esc(row.as_of)}</td></tr>`; // #1528 C: 基準日の列は1行（表は .table-scroll 内で横スクロール）
      }).join('') + '</tbody></table>';
  }

  fetch(`${HISTORY_URL}?t=${Date.now()}`, { cache: 'no-store' })
    .then((response) => {
      if (response.status === 404) return '';
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return response.text();
    })
    .then((text) => {
      const rows = text.split(/\r?\n/).filter((line) => line.trim()).map((line) => JSON.parse(line));
      render(rows);
    })
    .catch((error) => {
      summary.innerHTML = `<strong>データを取得できません（DATA UNAVAILABLE）</strong><p>業種の履歴の取得に失敗しました: ${esc(error.message)}</p>`;
      focus.innerHTML = '';
      table.innerHTML = '';
    });
})();
</script>
