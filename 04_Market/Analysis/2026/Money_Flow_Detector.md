# 💸 テーマ別の資金の動き（Money Flow Detector）

業種・テーマへの資金流入を、**静穏（COLD）→ 温まり始め（WARMING）→ 資金流入（INFLOW）→ 高温（HOT）→ 過熱（OVERHEATED）** の状態の移り変わりとして追跡する研究ダッシュボードです。

このページは買い／売りシグナルではありません。狙いは、まだ市場の主役ではない領域で温度が上がり始めた変化を見つけ、企業調査（Company Research）・候補選定（Candidate Selector）へ研究材料として渡すことです。

## 状態の見方（State Guide）

| 状態 | 意味 | <span style="white-space:nowrap">初動候補</span> |
| --- | --- | --- |
| 静穏（COLD） | 相対的に弱い／資金流入の兆候が乏しい | <span style="white-space:nowrap">対象外</span> |
| 温まり始め（WARMING） | 水準（level）はまだ極端でないが改善が複数軸で始まった | **<span style="white-space:nowrap">対象</span>** |
| 資金流入（INFLOW） | 改善が継続し、資金流入の確度が上がった | **<span style="white-space:nowrap">対象</span>** |
| 高温（HOT） | すでに市場の注目・上昇が高水準 | <span style="white-space:nowrap">対象外</span> |
| 過熱（OVERHEATED） | 初動発見としては遅い可能性が高い | <span style="white-space:nowrap">対象外</span> |

## 最新の状態（Latest Snapshot）

<div id="money-flow-summary" class="notice-card" aria-live="polite">
  <strong>資金の動きの履歴を確認中...</strong>
</div>

<div id="money-flow-state-table" class="table-scroll"></div>

## 政策と市場、どちらが先に動いたか（Policy Lead-Time）

政策の節目（Policy Intelligence のチェックポイント）と、それとは別に計算した資金の動き（Market Money Flow）を、時系列で比べます。**政策の根拠（Policy Evidence）は資金流入スコア（Money Flow score）に混ぜず**、生成済みの正式な判定（canonical）をそのまま表示します（ここで再判定はしません）。

- **POLICY_LEADS** — 政策の後に意味あるMarket Flowが成立
- **MARKET_LEADS** — 市場が政策より先に動き、政策後の新しい持続・再加速は未確認
- **POLICY_CONFIRMATION** — 市場が先行した後、政策後もFlowが維持／再成立
- **REACCELERATION_AFTER_POLICY** — 市場が先行・冷却した後、政策後に再加速
- **DATA_LIMITED / INCONCLUSIVE** — データ品質・期間・membership等の制約で強い判定をしない

> `REACCELERATION_AFTER_POLICY` は「政策後に再加速が観測された」という時系列判定です。**政策が原因とまでは判定していません。**

<div id="policy-lead-time-summary" class="notice-card" aria-live="polite">
  <strong>政策と市場の先後判定を確認中...</strong>
</div>

<div id="policy-lead-time-table" class="table-scroll"></div>

## 状態の安定性とその後の値動き（Stability / Evaluation）

<div id="money-flow-stability" class="notice-card">
  <strong>履歴が蓄積されると、状態の変化率・温まり始め（WARMING）の継続期間・短期の反落・候補の入れ替わりを確認できます。</strong>
</div>

<div id="money-flow-forward" class="table-scroll"></div>

## データの契約（Data Contract）

- 履歴（History）: `data/generated/public/money-flow/history.jsonl`
- 評価（Evaluation）: `data/generated/public/money-flow/evaluation.json`
- 政策と市場の先後判定 AIデータセンター・電力インフラ（Policy Lead-Time AI/DC）: `data/generated/public/money-flow/policy-lead-time-ai-dc-v2.json`
- 政策と市場の先後判定 防衛ドローン（Policy Lead-Time Defense Drone）: `data/generated/public/money-flow/policy-lead-time-defense-drone-v2.json`
- 政策と市場の先後判定 フィジカルAI（Policy Lead-Time Physical AI）: `data/generated/public/money-flow/policy-lead-time-physical-ai-v2.json`
- 政策と市場の先後判定 核融合（Policy Lead-Time Fusion）: `data/generated/public/money-flow/policy-lead-time-fusion-v2.json`
- 同一 `(kind, id, as_of)` の再保存はidempotentに扱います。
- 同一identityでpayloadが異なる場合はsilent overwriteせずfail closedです。
- 将来価格が不足する場合、forward returnは `0%` にせず `null` / 未評価として扱います。
- 欠損scoreも0点へ変換しません。
- Policy Lead-Timeの `classification / data_quality / limitations` はcanonical artifactをそのまま表示し、ブラウザ側で再判定しません。

> 履歴・評価・Policy Lead-Timeデータがまだ生成されていない場合、このページは「データなし（`NO DATA`）」を表示します。存在しない市場データや政策判定を推測・補完して表示しません。

<script>
(() => {
  const RAW_BASE = 'https://raw.githubusercontent.com/sadouninc/Sado-Investment-Lab/main/';
  const HISTORY_URL = RAW_BASE + 'data/generated/public/money-flow/history.jsonl';
  const EVALUATION_URL = RAW_BASE + 'data/generated/public/money-flow/evaluation.json';
  const POLICY_URLS = [
    RAW_BASE + 'data/generated/public/money-flow/policy-lead-time-ai-dc-v2.json',
    RAW_BASE + 'data/generated/public/money-flow/policy-lead-time-defense-drone-v2.json',
    RAW_BASE + 'data/generated/public/money-flow/policy-lead-time-physical-ai-v2.json',
    RAW_BASE + 'data/generated/public/money-flow/policy-lead-time-fusion-v2.json',
  ];
  const summary = document.getElementById('money-flow-summary');
  const stateTable = document.getElementById('money-flow-state-table');
  const stability = document.getElementById('money-flow-stability');
  const forward = document.getElementById('money-flow-forward');
  const policySummary = document.getElementById('policy-lead-time-summary');
  const policyTable = document.getElementById('policy-lead-time-table');
  const states = ['COLD', 'WARMING', 'INFLOW', 'HOT', 'OVERHEATED'];
  // #1189 I6: 経過日数の基準は Pages の生成日（JST）。build_site.py の build_market_analysis が置換する。
  // ページ側で今日の日付は取らない。置換されていなければ読めないので「不明」と出す。
  const PAGES_GENERATED_ON = '__PAGES_GENERATED_ON__';
  const UNKNOWN_DATE = '不明（新しいとは限りません）';
  // 表示名だけ。Home（.github/pages/enrich_home_today.py の SECTOR_STATE_LABELS・
  // THEME_NAMES_JA）と同じ対応。Python 側と二重になる。共通化は別 slice（#1384 Non-goals）。
  const STATE_LABELS = {
    COLD: '静穏',
    WARMING: '温まり始め',
    INFLOW: '資金流入',
    HOT: '高温',
    OVERHEATED: '過熱',
  };
  const THEME_NAMES_JA = {
    'theme:ai-data-center-power-infrastructure': 'AIデータセンター・電力インフラ',
    'theme:defense-drone-small-mass-domestic': '防衛ドローン・小型量産の国内調達',
    'theme:physical-ai-robotics-core': 'フィジカルAI・ロボット中核',
  };
  const KIND_LABELS = { THEME: 'テーマ', SECTOR: '業種' };

  const esc = (value) => String(value ?? '')
    .replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;').replaceAll("'", '&#039;');
  // #1389: Number(null) === 0 のため、null / undefined / 空文字を 0.0 と表示しない（欠損は —）。
  const num = (value, digits = 1) => {
    if (typeof value !== 'number' && !(typeof value === 'string' && value.trim() !== '')) return '—';
    const n = Number(value);
    return Number.isFinite(n) ? n.toFixed(digits) : '—';
  };
  const pct = (value, digits = 2) => { const text = num(value, digits); return text === '—' ? text : `${text}%`; };
  const classificationJa = {
    POLICY_LEADS: '政策が先行',
    MARKET_LEADS: '市場が先行',
    POLICY_CONFIRMATION: '政策が市場先行を確認',
    REACCELERATION_AFTER_POLICY: '政策後に再加速',
    DATA_LIMITED: 'データ制約あり',
    INCONCLUSIVE: '判定保留',
  };
  const limitationJa = {
    RETROSPECTIVE_MEMBERSHIP: '現在のmembershipを過去へ遡及適用',
    THEME_SCOPE_PROXY: 'テーマ全体ではなく上場component supply-chain proxy',
    CONGLOMERATE_EXPOSURE: '複合企業を含みFusion以外の株価要因が大きい',
    NARROW_MEMBERSHIP: '少数銘柄basketで産業全体を完全代表しない',
  };
  // data_date.py の parse_data_date と同じ規則: YYYY-MM-DD だけを日付にする（存在しない暦日は不可）。
  // 暦日の差は UTC の日付同士で計算し、閲覧者のタイムゾーンに依存させない。
  function parseDataDate(value) {
    if (typeof value !== 'string') return null;
    const text = value.trim();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) return null;
    const [year, month, day] = text.split('-').map(Number);
    if (year < 1) return null;
    const utc = new Date(0);
    utc.setUTCFullYear(year, month - 1, day);
    if (utc.getUTCFullYear() !== year || utc.getUTCMonth() !== month - 1 || utc.getUTCDate() !== day) return null;
    return { iso: text, ms: utc.getTime() };
  }
  const generatedOn = parseDataDate(PAGES_GENERATED_ON);

  // data_date.py の render_data_date と同じ文言と構造: 今日 / N日前 / 生成日よりN日後（要確認）/ 不明。判定はしない。
  // 共通部品のクラス（design-system.css の .codex-data-date__fact / __age / time の nowrap）で描き、
  // スマートフォン幅でも日付と経過日数がそれぞれ途中で折り返さないようにする（⭐️ミナ Design Gate B1）。
  function renderDateFact(value, label = '') {
    const labelHtml = label ? `<span class="codex-data-date__label">${esc(label)}</span>` : '';
    const parsed = parseDataDate(value);
    if (!parsed || !generatedOn) return `<span class="codex-data-date__fact">${labelHtml}${UNKNOWN_DATE}</span>`;
    const days = Math.round((generatedOn.ms - parsed.ms) / 86400000);
    const age = days === 0 ? '今日' : (days > 0 ? `${days}日前` : `生成日より${-days}日後（要確認）`);
    return `<span class="codex-data-date__fact">${labelHtml}<time datetime="${parsed.iso}">${parsed.iso}</time>（<span class="codex-data-date__age">${age}</span>）</span>`;
  }
  const renderDateWithAge = (value) => `<span class="codex-data-date">${renderDateFact(value)}</span>`;

  // 既知の状態は「日本語名（元の値）」、未知の値はそのまま出す。
  function stateLabel(value) {
    if (value == null || value === '') return '—';
    const label = STATE_LABELS[value];
    return label ? `${label}（${value}）` : String(value);
  }
  const kindLabel = (value) => KIND_LABELS[value] || String(value ?? '—');
  // テーマ名は id から日本語名を引く。未知の id は payload の name、それも無ければ id（空欄にしない）。
  const entityName = (row) => THEME_NAMES_JA[row?.id] || row?.name || row?.id || '—';

  // ⭐️ミナ Design Gate（PR #1382 B1）と同じ型: 名前の列は語の途中で折らず「・」の後だけで折る。
  // 短いラベル列（種別・状態・判定など）は1行。新しい色・トークンは使わない。
  const NAME_STYLE = 'display:inline-block;min-width:7em;word-break:keep-all;overflow-wrap:normal';
  const NOWRAP_STYLE = 'white-space:nowrap';
  const nameCell = (row) => `<span class="money-flow-name" style="${NAME_STYLE}">${esc(entityName(row)).replaceAll('・', '・<wbr>')}</span>`;
  const nowrapTh = (label) => `<th style="${NOWRAP_STYLE}">${label}</th>`;
  const nowrapTd = (html) => `<td style="${NOWRAP_STYLE}">${html}</td>`;
  // #1392 N1: 表の直下に「—」の意味を出す（表を描いたときだけ）。新しい色・トークンは使わない。
  const MISSING_NOTE = '<p>「—」は欠損・未評価を表し、0 ではありません。</p>';

  const renderLimitation = (value) => limitationJa[value]
    ? `${limitationJa[value]} (${value})`
    : String(value ?? '');

  function latestPerEntity(rows) {
    const latest = new Map();
    rows.forEach((row) => {
      if (!row || !row.id || !row.as_of) return;
      const key = `${row.kind || ''}:${row.id}`;
      const current = latest.get(key);
      if (!current || String(row.as_of) > String(current.as_of)) latest.set(key, row);
    });
    return [...latest.values()].sort((a, b) =>
      (states.indexOf(a.state) - states.indexOf(b.state)) || String(a.name || a.id).localeCompare(String(b.name || b.id), 'ja')
    );
  }

  function computeStability(rows) {
    const grouped = new Map();
    rows.forEach((row) => {
      const key = `${row.kind || ''}:${row.id || ''}`;
      if (!grouped.has(key)) grouped.set(key, []);
      grouped.get(key).push(row);
    });
    let transitions = 0;
    let comparisons = 0;
    const warmingRuns = [];
    let shortReversals = 0;
    grouped.forEach((items) => {
      items.sort((a, b) => String(a.as_of).localeCompare(String(b.as_of)));
      for (let i = 1; i < items.length; i++) {
        comparisons++;
        if (items[i - 1].state !== items[i].state) transitions++;
      }
      let i = 0;
      while (i < items.length) {
        const state = items[i].state;
        let j = i + 1;
        while (j < items.length && items[j].state === state) j++;
        const len = j - i;
        if (state === 'WARMING') {
          warmingRuns.push(len);
          if (len <= 2 && j < items.length && items[j].state === 'COLD') shortReversals++;
        }
        i = j;
      }
    });
    return {
      stateChangeRate: comparisons ? transitions / comparisons : null,
      warmingAverage: warmingRuns.length ? warmingRuns.reduce((a, b) => a + b, 0) / warmingRuns.length : null,
      shortReversalRate: warmingRuns.length ? shortReversals / warmingRuns.length : null,
    };
  }

  function renderHistory(rows) {
    if (!rows.length) {
      summary.innerHTML = '<strong>データなし（NO DATA）</strong><p>資金の動きの日次の記録（snapshot）はまだ公開されていません。</p>';
      stateTable.innerHTML = '';
      return;
    }
    const latest = latestPerEntity(rows);
    const signals = latest.filter((row) => row.selection_signal === true);
    const newest = rows.map((row) => row.as_of).filter(Boolean).sort().at(-1) || '—';
    const oldest = latest.map((row) => parseDataDate(row.as_of)).filter(Boolean)
      .sort((a, b) => a.ms - b.ms)[0];
    const basis = `<span class="codex-data-date__basis">${generatedOn ? `生成日 ${generatedOn.iso} 時点` : '生成日 不明'}</span>`;
    // newest は生の as_of 文字列なので、比較は parseDataDate で正規化した日付同士で行う（Amazon Q 6164617665）。
    const newestParsed = parseDataDate(newest);
    const oldestNote = oldest && newestParsed && oldest.iso !== newestParsed.iso ? renderDateFact(oldest.iso, '最も古い行: ') : '';
    summary.innerHTML = `<strong>最新の基準日: ${esc(newest)}</strong><p>業種・テーマ ${latest.length}件、温まり始め・資金流入の候補 ${signals.length}件。</p>`
      + `<p class="codex-data-date">${oldestNote}${basis}</p>`;
    stateTable.innerHTML = '<table><thead><tr>' + nowrapTh('種別') + '<th>業種・テーマ</th>' + nowrapTh('状態')
      + '<th>流入スコア（Flow）</th><th>相対強度（RS）</th><th>出来高（Activity）</th><th>騰落の広がり（Breadth）</th><th>過熱度（Heat）</th><th>加速（Acceleration）</th><th>基準日</th></tr></thead><tbody>'
      + latest.map((row) => {
        const s = row.scores || {};
        return `<tr>${nowrapTd(esc(kindLabel(row.kind)))}<td>${nameCell(row)}</td>${nowrapTd(`<strong>${esc(stateLabel(row.state))}</strong>`)}<td>${num(row.flow_score)}</td><td>${num(s.relative_strength)}</td><td>${num(s.activity)}</td><td>${num(s.breadth)}</td><td>${num(s.heat)}</td><td>${num(s.acceleration)}</td><td>${renderDateWithAge(row.as_of)}</td></tr>`;
      }).join('') + '</tbody></table>' + MISSING_NOTE;

    const metrics = computeStability(rows);
    stability.innerHTML = '<strong>履歴の安定性</strong><dl>'
      + `<dt>記録の件数（snapshot）</dt><dd>${rows.length}件</dd>`
      + `<dt>状態が前回から変わった割合</dt><dd>${metrics.stateChangeRate == null ? '—' : (metrics.stateChangeRate * 100).toFixed(1) + '%'}</dd>`
      + `<dt>温まり始め（WARMING）の平均継続</dt><dd>${metrics.warmingAverage == null ? '—' : metrics.warmingAverage.toFixed(1) + '営業日'}</dd>`
      + `<dt>温まり始めが2営業日以内に静穏へ戻った割合</dt><dd>${metrics.shortReversalRate == null ? '—' : (metrics.shortReversalRate * 100).toFixed(1) + '%'}</dd>`
      + '</dl>';
  }

  function renderEvaluation(payload) {
    const rows = Array.isArray(payload) ? payload : (payload?.evaluations || payload?.results || []);
    if (!rows.length) {
      forward.innerHTML = '<p>その後の値動き（Forward performance）は、まだ評価できる履歴がありません。</p>';
      return;
    }
    forward.innerHTML = '<table><thead><tr>' + nowrapTh('基準日') + '<th>業種・テーマ</th>' + nowrapTh('状態')
      + nowrapTh('5営業日後') + nowrapTh('20営業日後') + nowrapTh('60営業日後') + '</tr></thead><tbody>'
      + rows.map((row) => {
        const r = row.forward_returns_pct || {};
        return `<tr>${nowrapTd(esc(row.as_of))}<td>${nameCell(row)}</td>${nowrapTd(esc(stateLabel(row.state)))}<td>${pct(r.return_5d)}</td><td>${pct(r.return_20d)}</td><td>${pct(r.return_60d)}</td></tr>`;
      }).join('') + '</tbody></table>' + MISSING_NOTE;
  }

  function renderPolicyLeadTime(payloads) {
    const available = payloads.filter(Boolean);
    if (!available.length) {
      policySummary.innerHTML = '<strong>データなし（NO DATA）</strong><p>政策と市場の先後判定（Policy Lead-Time v2）はまだ公開されていません。</p>';
      policyTable.innerHTML = '';
      return;
    }
    const rows = [];
    available.forEach((payload) => {
      const checkpoints = payload.policy_checkpoints || payload.checkpoints || [];
      if (checkpoints.length) {
        checkpoints.forEach((checkpoint) => rows.push({ payload, checkpoint, evaluation: checkpoint.evaluation || checkpoint }));
      } else if (payload.evaluation || payload.classification) {
        rows.push({ payload, checkpoint: { date: payload.policy_t0, label: payload.policy_label || '政策の節目' }, evaluation: payload.evaluation || payload });
      }
    });
    if (!rows.length) {
      policySummary.innerHTML = '<strong>データなし（NO DATA）</strong><p>政策の節目（checkpoint）の判定結果がありません。</p>';
      policyTable.innerHTML = '';
      return;
    }
    const counts = {};
    rows.forEach(({ evaluation }) => {
      const key = evaluation.classification || 'INCONCLUSIVE';
      counts[key] = (counts[key] || 0) + 1;
    });
    policySummary.innerHTML = `<strong>${available.length}テーマ / 政策の節目 ${rows.length}件</strong><p>${Object.entries(counts).map(([key, value]) => `${esc(classificationJa[key] || key)} ${value}`).join('・')}</p>`;
    policyTable.innerHTML = '<table><thead><tr><th>テーマ</th>' + nowrapTh('政策の日付') + '<th>段階・節目</th>' + nowrapTh('判定')
      + '<th>データ品質（Data quality）</th><th>政策の前 → 政策時点 → 政策の後の状態</th><th>制約（Limitations）</th></tr></thead><tbody>'
      + rows.sort((a, b) => String(a.checkpoint.date || '').localeCompare(String(b.checkpoint.date || ''))).map(({ payload, checkpoint, evaluation }) => {
        const sequence = checkpoint.sequence_summary || {};
        const before = stateLabel(sequence.pre_policy_state?.state);
        const at = stateLabel(sequence.state_at_or_before_policy?.state);
        const after = stateLabel(sequence.reliable_strongest_post_policy_state);
        const limitations = evaluation.limitations || payload.limitations || [];
        const classification = evaluation.classification || 'INCONCLUSIVE';
        return `<tr><td>${nameCell({ id: payload.theme_id, name: payload.theme_name })}</td>${nowrapTd(esc(checkpoint.date || evaluation.policy_t0 || '—'))}<td>${esc(checkpoint.policy_stage || checkpoint.label || '—')}<br><small>${esc(checkpoint.label || '')}</small></td>${nowrapTd(`<strong>${esc(classificationJa[classification] || classification)}</strong><br><small>${esc(classification)}</small>`)}<td>${esc(evaluation.data_quality || '—')}</td><td>${esc(before)} → ${esc(at)} → ${esc(after)}</td><td>${limitations.length ? limitations.map((item) => esc(renderLimitation(item))).join('<br>') : '—'}</td></tr>`;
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
      renderHistory(rows);
    })
    .catch((error) => {
      summary.innerHTML = `<strong>取得できません（DATA UNAVAILABLE）</strong><p>履歴の取得に失敗しました: ${esc(error.message)}</p>`;
    });

  fetch(`${EVALUATION_URL}?t=${Date.now()}`, { cache: 'no-store' })
    .then((response) => {
      if (response.status === 404) return null;
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return response.json();
    })
    .then((payload) => renderEvaluation(payload))
    .catch((error) => {
      forward.innerHTML = `<p>評価の取得に失敗しました: ${esc(error.message)}</p>`;
    });

  Promise.all(POLICY_URLS.map((url) => fetch(`${url}?t=${Date.now()}`, { cache: 'no-store' })
    .then((response) => {
      if (response.status === 404) return null;
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return response.json();
    })
    .catch(() => null)))
    .then((payloads) => renderPolicyLeadTime(payloads))
    .catch((error) => {
      policySummary.innerHTML = `<strong>取得できません（DATA UNAVAILABLE）</strong><p>政策と市場の先後判定の取得に失敗しました: ${esc(error.message)}</p>`;
    });
})();
</script>