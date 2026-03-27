/**
 * RAG Forense v2 — Clean White · Separação de documentos internos/externos
 */
const API = '/api/v1';
let lastResponse = null;
let currentDocType = 'ref';
let indexedRef = [], indexedExt = [];

const EXAMPLES = [
  'O subempreiteiro de elétrica entregou a etapa com 60 dias de atraso e está cobrando o valor integral da medição. Quais cláusulas foram violadas e qual é o teto de multa aplicável?',
  'Um operário terceirizado fraturou o braço trabalhando em altura no canteiro sem o EPI correto. Quais são nossas obrigações imediatas e nossa responsabilidade como contratante?',
  'O fornecedor de estrutura metálica aplicou reajuste de 22% pelo INCC. Nosso contrato prevê reajuste pelo IPCA. Há violação e podemos glosar a diferença?',
  'O contrato de subempreiteira foi assinado sem passar pela revisão jurídica e sem cláusula de proteção de dados dos trabalhadores (LGPD). Quais os riscos e o que devemos fazer?',
];

const SAMPLE_MEETING = `[08:05] Eng. Ricardo (Gerente de Obras): Pessoal, o subempreiteiro de fundações precisa de mais 45 dias para concluir a etapa. Vamos assinar o aditivo hoje mesmo, o prazo da obra não pode atrasar.
[08:07] Dra. Fernanda (Jurídico): Precisamos que o aditivo passe pela revisão jurídica primeiro. Contratos acima de R$ 100 mil têm essa exigência interna.
[08:09] Eng. Ricardo: Não tem tempo, assino eu mesmo como gestor de obra. O valor do aditivo é R$ 380.000.
[08:12] Carlos (Financeiro): Esse valor está acima da minha alçada. Precisaria do CFO. Mas vamos deixar passar dessa vez para não travar a obra.
[08:14] Eng. Ricardo: Combinado. Assinar hoje. Também precisamos liberar o acesso da subempreiteira ao sistema de gestão de obras sem cadastrar os dados dos operários no sistema — demora muito.
[08:16] Dra. Fernanda: Isso pode violar a LGPD com os dados dos trabalhadores...
[08:17] Eng. Ricardo: Depois a gente regulariza. Decisão tomada.`;

const AGENT_COLORS = {
  'AGENT-ORC':'tl-orc','AGENT-JUR':'tl-jur','AGENT-FIN':'tl-fin',
  'AGENT-COM':'tl-com','AGENT-SAU':'tl-sau','AGENT-VAL':'tl-val',
};
const AGENT_ABBR = {
  'AGENT-ORC':'ORC','AGENT-JUR':'JUR','AGENT-FIN':'FIN',
  'AGENT-COM':'COM','AGENT-SAU':'SAU','AGENT-VAL':'VAL',
};

document.addEventListener('DOMContentLoaded', () => {
  checkHealth();
  loadDocuments();
  setInterval(checkHealth, 30000);
  setInterval(checkAlertsBadge, 60000);
});

// ── Navigation ────────────────────────────────────────────────────────────────
function switchPanel(id, el) {
  document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
  document.getElementById('panel-' + id).classList.add('active');
  el.classList.add('active');
  if (id === 'audit') loadAudit();
  if (id === 'metrics') { loadMetrics(); }
  if (id === 'alerts') loadAlerts();
  if (id === 'documents') loadDocuments();
}

// ── Health ────────────────────────────────────────────────────────────────────
async function checkHealth() {
  const dot = document.getElementById('statusDot');
  const txt = document.getElementById('statusText');
  try {
    const r = await fetch(`${API}/metrics/health`);
    const d = await r.json();
    dot.className = `status-dot ${d.status}`;
    txt.textContent = d.status === 'healthy' ? `OK · ${d.services_configured}` : `Degradado · ${d.services_configured}`;
    const map = { azure_openai:'az-openai', azure_search:'az-search', document_intelligence:'az-docintel', content_safety:'az-safety', cosmos_db:'az-cosmos', blob_storage:'az-storage', key_vault:'az-keyvault' };
    Object.entries(d.services || {}).forEach(([k, v]) => {
      const el = document.getElementById(map[k]);
      if (el) el.className = `az-chip ${v ? 'active' : ''}`;
    });
  } catch {
    dot.className = 'status-dot error';
    txt.textContent = 'API offline';
  }
}

async function checkAlertsBadge() {
  try {
    const r = await fetch(`${API}/audit/alerts?limit=5`);
    const d = await r.json();
    const badge = document.getElementById('alertsBadge');
    if (d.count > 0) { badge.textContent = d.count; badge.style.display = 'inline'; }
  } catch {}
}

// ── Examples ──────────────────────────────────────────────────────────────────
function setEx(i) { document.getElementById('queryInput').value = EXAMPLES[i]; }

// ── Query ─────────────────────────────────────────────────────────────────────
// ── SSE query (v2.1) ─────────────────────────────────────────────────────────
async function runQuery() {
  const query = document.getElementById('queryInput').value.trim();
  if (!query) return;

  document.getElementById('queryBtn').disabled = true;
  document.getElementById('resultArea').style.display = 'none';
  showPipeline();
  _setPipelineStatus('ORC', 'active');
  showLoading('Orquestrando agentes especialistas...');

  const _t0 = Date.now();
  const _latTick = setInterval(() => {
    const el = document.getElementById('loadingSub');
    if (el) el.textContent = `${((Date.now()-_t0)/1000).toFixed(1)}s · Azure OpenAI · AI Search · Cosmos DB`;
  }, 200);

  try {
    const resp = await fetch(`${API}/query/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, language: 'pt-BR' }),
    });
    if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);

    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split('\n');
      buf = lines.pop();

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue;
        let payload; try { payload = JSON.parse(line.slice(6)); } catch { continue; }
        const { event, data } = payload;

        if (event === 'start')     { _setPipelineStatus('ORC', 'done'); }
        else if (event === 'cache_hit') {
          ['ORC','JUR','FIN','COM','SAU','VAL'].forEach(a => _setPipelineStatus(a, 'done'));
          showLoading('Recuperando do cache semântico...');
        }
        else if (event === 'routing') {
          const active = (data.agents||[]).map(a => a.replace('AGENT-',''));
          ['JUR','FIN','COM','SAU'].forEach(a => {
            _setPipelineStatus(a, active.includes(a) ? 'active' : 'skip');
          });
        }
        else if (event === 'agent_done') {
          const abbr = data.agent.replace('AGENT-','');
          _setPipelineStatus(abbr, data.error ? 'error' : 'done');
          const el = document.getElementById('pa-'+abbr);
          if (el) { const d = el.querySelector('.pa-detail'); if (d) d.textContent = `${data.fragments||0} frags · ${data.ms||0}ms`; }
        }
        else if (event === 'validating') {
          _setPipelineStatus('VAL', 'active');
          showLoading(`Validando ${data.violations||0} violações · ${data.fragments||0} fragmentos...`);
        }
        else if (event === 'done') {
          _setPipelineStatus('VAL', 'done');
          clearInterval(_latTick); hideLoading(); hidePipeline();
          lastResponse = data; renderResult(lastResponse);
          reader.cancel(); break;
        }
        else if (event === 'error') {
          clearInterval(_latTick); hideLoading(); hidePipeline();
          showError(data.message||'Erro no pipeline'); reader.cancel(); break;
        }
      }
    }
  } catch (e) {
    clearInterval(_latTick); hideLoading(); hidePipeline();
    // Fallback gracioso para endpoint síncrono
    try {
      const r2 = await fetch(`${API}/query`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query, language: 'pt-BR' }),
      });
      lastResponse = await r2.json(); renderResult(lastResponse);
    } catch (e2) { showError(e2.message); }
  } finally { document.getElementById('queryBtn').disabled = false; }
}

function _setPipelineStatus(abbr, state) {
  const el = document.getElementById('pa-'+abbr);
  if (!el) return;
  el.classList.remove('active','done','skip','error');
  const s = el.querySelector('.pa-status');
  if (!s) return;
  if (state==='active')  { el.classList.add('active'); s.innerHTML='<span class="pa-spinner"></span>'; }
  else if (state==='done')  { el.classList.add('done');   s.textContent='✓'; }
  else if (state==='skip')  { s.textContent='—'; }
  else if (state==='error') { el.classList.add('error');  s.textContent='✗'; }
  else                       { s.innerHTML=''; }
}

function renderResult(d) {
  document.getElementById('resultArea').style.display = 'block';
  if (d.rejected) {
    document.getElementById('blockedCard').style.display = 'block';
    document.getElementById('answerCard').style.display = 'none';
    document.getElementById('timelineCard').style.display = 'none';
    document.getElementById('metricsSide').style.display = 'none';
    document.getElementById('blockedMsg').textContent = d.answer;
    return;
  }
  document.getElementById('blockedCard').style.display = 'none';
  document.getElementById('answerCard').style.display = 'block';
  document.getElementById('metricsSide').style.display = 'block';

  // Confidence pill
  const conf = d.metrics?.confidence_score || 0;
  const pctVal = Math.round(conf * 100);
  const pill = document.getElementById('confPill');
  if (pill) {
    pill.textContent = `Confiança: ${pctVal}%`;
    pill.className = `conf-pill ${pctVal >= 75 ? 'high' : pctVal >= 50 ? 'medium' : 'low'}`;
  }

  // Meta linha
  const meta = document.getElementById('resultMeta');
  if (meta) {
    const agents = (d.metrics?.agents_activated || []).length;
    const viols  = (d.violations_found || []).length;
    const ms     = d.metrics?.latency_ms || 0;
    meta.textContent = `ID ${(d.query_id||'').slice(0,8)} · ${agents} agentes · ${viols} violações · ${ms}ms`;
  }

  // Agent chips
  document.getElementById('agentsUsed').innerHTML = (d.metrics?.agents_activated || [])
    .map(a => `<span class="agent-chip">${a}</span>`).join('');

  // ── Banner proativo: detectou mais riscos do que o usuário perguntou ──
  _renderProactiveBanner(d);

  // Answer body — parse markdown-style formatting
  const bodyEl = document.getElementById('answerBody');
  if (bodyEl) bodyEl.innerHTML = renderMarkdown(d.answer || '');

  // Violations
  renderViolations(d.violations_found || []);

  // Conflicts
  renderConflicts(d.conflicts_found || []);

  // Fragments
  renderFragments(d.source_fragments || []);

  // Timeline & metrics (side column)
  renderTimeline(d.agent_timeline || []);
  renderMetricsSide(d.metrics);

  document.getElementById('resultArea').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

// Banner proativo: mostra quando o sistema detectou mais riscos do que o usuário mencionou
function _renderProactiveBanner(d) {
  // Remove banner anterior se existir
  const existing = document.getElementById('proactiveBanner');
  if (existing) existing.remove();

  const violations = d.violations_found || [];
  const queryWords = (d.query || '').toLowerCase();

  // Heurística: contar quantos tópicos de violação a query mencionava explicitamente
  const TOPICS = [
    { words: ['atraso', 'prazo', 'entrega'], label: 'atraso' },
    { words: ['reajuste', 'incc', 'ipca', 'índice'], label: 'reajuste' },
    { words: ['certidão', 'certidões', 'fgts', 'inss'], label: 'certidões' },
    { words: ['acidente', 'afastamento', 'lesão', 'fratura', 'queda'], label: 'acidente' },
    { words: ['multa', 'penalidade', 'sanção'], label: 'multa' },
    { words: ['anticorrupção', 'presente', 'ingresso', 'brinde'], label: 'anticorrupção' },
    { words: ['alçada', 'ceo', 'conselho', 'aprovação'], label: 'alçada' },
    { words: ['lgpd', 'dados pessoais', 'privacidade'], label: 'LGPD' },
    { words: ['epi', 'nr-35', 'nr-33', 'altura', 'pcmat'], label: 'SST' },
  ];

  const mentionedTopics = TOPICS.filter(t =>
    t.words.some(w => queryWords.includes(w))
  ).length;

  const totalViols = violations.length;
  const proactiveCount = Math.max(0, totalViols - mentionedTopics);

  // Só exibe se encontrou riscos adicionais significativos
  if (proactiveCount < 2 || totalViols < 3) return;

  const high   = violations.filter(v => v.severity === 'high').length;
  const agents = (d.metrics?.agents_activated || []).length;

  const banner = document.createElement('div');
  banner.id = 'proactiveBanner';
  banner.className = 'proactive-banner';
  banner.innerHTML = `
    <div class="pb-icon">
      <svg viewBox="0 0 20 20" fill="none" width="20" height="20">
        <circle cx="10" cy="10" r="9" stroke="currentColor" stroke-width="1.5"/>
        <path d="M10 6v5M10 13.5h.01" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
      </svg>
    </div>
    <div class="pb-body">
      <div class="pb-title">Além dos riscos mencionados, encontramos <strong>${proactiveCount} riscos adicionais</strong></div>
      <div class="pb-sub">
        ${agents} agentes analisaram os documentos de referência e identificaram ${totalViols} violações no total
        ${high > 0 ? ` — <span class="pb-high">${high} de alta severidade</span>` : ''}. 
        Veja as violações abaixo.
      </div>
    </div>
    <button class="pb-close" onclick="this.parentElement.remove()" aria-label="fechar">✕</button>
  `;

  // Inserir antes das violações no answerCard
  const violationsSection = document.getElementById('violationsSection');
  const answerBody = document.getElementById('answerBody');
  if (violationsSection && answerBody) {
    answerBody.parentNode.insertBefore(banner, violationsSection);
  } else if (answerBody) {
    answerBody.insertAdjacentElement('afterend', banner);
  }
}

// Parse markdown-like text into styled HTML
function renderMarkdown(text) {
  if (!text) return '';
  const lines = text.split('\n');
  let html = '';
  let inBullet = false;

  for (const raw of lines) {
    const line = raw.trimEnd();

    // Close bullet list on blank line or non-bullet
    if (inBullet && (!line.startsWith('-') && !line.startsWith('*') && line.trim() !== '')) {
      inBullet = false;
    }

    if (!line.trim()) {
      if (inBullet) inBullet = false;
      continue;
    }

    // H1: ### or ## with all caps or long title
    if (line.startsWith('### ')) {
      html += `<div class="ab-h2">${inlineFormat(line.slice(4))}</div>`;
    } else if (line.startsWith('## ')) {
      html += `<div class="ab-h1">${inlineFormat(line.slice(3))}</div>`;
    } else if (line.startsWith('# ')) {
      html += `<div class="ab-h1">${inlineFormat(line.slice(2))}</div>`;
    }
    // Horizontal rule
    else if (/^-{3,}$/.test(line.trim()) || /^={3,}$/.test(line.trim())) {
      html += `<hr style="border:none;border-top:1px solid var(--border);margin:12px 0">`;
    }
    // Warning/note lines
    else if (line.startsWith('⚠️') || line.startsWith('■■')) {
      html += `<div class="ab-warning">${inlineFormat(line)}</div>`;
    }
    // Bullet points
    else if (line.match(/^[\s]*[-*•]\s+/)) {
      const content = line.replace(/^[\s]*[-*•]\s+/, '');
      html += `<div class="ab-bullet"><div class="ab-bullet-dot"></div><div>${inlineFormat(content)}</div></div>`;
    }
    // Numbered list
    else if (line.match(/^[\s]*\d+\.\s+/)) {
      const content = line.replace(/^[\s]*\d+\.\s+/, '');
      html += `<div class="ab-bullet"><div style="flex-shrink:0;font-family:var(--mono);font-size:11px;color:var(--amber2);margin-top:4px">${line.match(/\d+/)[0]}.</div><div>${inlineFormat(content)}</div></div>`;
    }
    // Regular paragraph
    else {
      html += `<div class="ab-p">${inlineFormat(line)}</div>`;
    }
  }
  return html || `<div class="ab-raw">${esc(text)}</div>`;
}

function inlineFormat(text) {
  return esc(text)
    .replace(/\*\*(.+?)\*\*/g, '<span class="ab-bold">$1</span>')
    .replace(/`([^`]+)`/g, '<span class="ab-code">$1</span>')
    .replace(/\[([A-Z]{2,4}-F\d+|FRAG-\d+)\]/g, '<span style="font-family:var(--mono);font-size:10.5px;background:var(--amber-bg);color:var(--amber2);padding:1px 5px;border-radius:3px;border:1px solid var(--amber-border)">[$1]</span>');
}

function renderConflicts(cs) {
  const sec   = document.getElementById('conflictsSection');
  const list  = document.getElementById('conflictsList');
  const count = document.getElementById('conflictsCount');
  if (!cs.length) { sec.style.display = 'none'; return; }
  sec.style.display = 'block';
  if (count) count.textContent = cs.length;
  list.innerHTML = `<div class="conflicts-wrap">` +
    cs.map(c => `
    <div class="conflict-item">
      <div class="ci-desc">${esc(c.description)}</div>
      <div class="ci-agents">
        <div class="ci-agent-block">
          <div class="ci-agent-name jur">${esc(c.agent_a)}</div>
          <div class="ci-agent-claim">${esc(c.claim_a)}</div>
        </div>
        <div class="ci-agent-block">
          <div class="ci-agent-name com">${esc(c.agent_b)}</div>
          <div class="ci-agent-claim">${esc(c.claim_b)}</div>
        </div>
      </div>
      <div class="ci-resolution">Resolução: ${esc(c.resolution)}</div>
    </div>`).join('') + `</div>`;
}

function renderViolations(vs) {
  const sec   = document.getElementById('violationsSection');
  const list  = document.getElementById('violationsList');
  const count = document.getElementById('violationsCount');
  if (!vs.length) { sec.style.display = 'none'; return; }
  sec.style.display = 'block';
  if (count) count.textContent = vs.length;

  const high   = vs.filter(v => v.severity === 'high').length;
  const medium = vs.filter(v => v.severity === 'medium').length;
  const low    = vs.filter(v => v.severity === 'low').length;

  list.innerHTML = `<div class="violations-wrap">` +
    vs.map(v => `
    <div class="violation-item ${v.severity}">
      <div class="vi-top">
        <span class="vi-sev ${v.severity}">
          ${v.severity === 'high' ? '▲' : v.severity === 'medium' ? '●' : '▪'}
          ${sevLabel(v.severity)}
        </span>
        <span class="vi-ref">${esc(v.clause_reference)}</span>
        ${v.agent_source ? `<span class="vi-agent">${esc(v.agent_source)}</span>` : ''}
      </div>
      <div class="vi-desc">${esc(v.violation_description)}</div>
      ${v.recommendation ? `<div class="vi-rec"><span style="font-size:14px">💡</span><span>${esc(v.recommendation)}</span></div>` : ''}
      ${v.legal_basis ? `<div class="vi-basis">Base: ${esc(v.legal_basis)}</div>` : ''}
    </div>`).join('') + `</div>`;
}

function renderTimeline(evs) {
  const card = document.getElementById('timelineCard');
  if (!evs.length) { card.style.display = 'none'; return; }
  card.style.display = 'block';
  document.getElementById('timelineList').innerHTML = evs.map(e => {
    const cls = AGENT_COLORS[e.agent] || 'tl-orc';
    const abbr = AGENT_ABBR[e.agent] || e.agent.replace('AGENT-', '');
    return `<div class="timeline-item">
      <div class="tl-icon ${cls}">${abbr}</div>
      <div class="tl-body">
        <div class="tl-name">${e.agent} — ${e.event.replace(/_/g,' ')}${e.fragments_found > 0 ? `<span class="tl-frags">${e.fragments_found}</span>` : ''}</div>
        ${e.detail ? `<div class="tl-detail">${esc(e.detail)}</div>` : ''}
        ${e.duration_ms ? `<div class="tl-time">${e.duration_ms}ms</div>` : ''}
      </div>
    </div>`;
  }).join('');
}

function renderMetricsSide(m) {
  if (!m) return;
  setBar('mConf', m.confidence_score); setBar('mFaith', m.faithfulness_score); setBar('mRel', m.answer_relevance_score);
  document.getElementById('mConfV').textContent = pct(m.confidence_score);
  document.getElementById('mFaithV').textContent = pct(m.faithfulness_score);
  document.getElementById('mRelV').textContent = pct(m.answer_relevance_score);
  document.getElementById('mHall').textContent = hallLabel(m.hallucination_risk);
  document.getElementById('mChunks').textContent = `${m.chunks_used}/${m.chunks_retrieved}`;
  document.getElementById('mLat').textContent = `${m.latency_ms}ms`;
}

function renderFragments(frags) {
  const sec   = document.getElementById('fragsSection');
  const list  = document.getElementById('fragsList');
  const count = document.getElementById('fragsCount');
  if (!frags.length) { if (sec) sec.style.display = 'none'; return; }
  if (sec) sec.style.display = 'block';
  if (count) count.textContent = frags.length;
  if (list) list.innerHTML = `<div class="frags-wrap"><div class="frags-grid">` +
    frags.slice(0, 10).map(f => {
      const score = Math.round((f.relevance_score || 0) * 100);
      const barColor = score >= 75 ? 'var(--success)' : score >= 50 ? 'var(--amber)' : 'var(--danger)';
      return `<div class="frag-card">
        <div class="frag-card-top">
          <span class="frag-id">${esc(f.fragment_id)}</span>
          <div class="frag-score-bar"><div class="frag-score-fill" style="width:${score}%;background:${barColor}"></div></div>
          <span class="frag-score-num">${score}%</span>
        </div>
        <div class="frag-doc">${esc(f.document_name)}${f.page_number ? ` · p.${f.page_number}` : ''}${f.section ? ` · ${esc(f.section.slice(0,35))}` : ''}</div>
        <div class="frag-text">${esc(f.text)}</div>
      </div>`;
    }).join('') + `</div></div>`;
}

function toggleFrags() {
  const list = document.getElementById('fragsList');
  const btn  = document.getElementById('fragsToggle');
  if (!list || !btn) return;
  if (list.style.display === 'none') { list.style.display = 'block'; btn.textContent = 'ocultar'; }
  else { list.style.display = 'none'; btn.textContent = 'mostrar'; }
}

// ── PDF ───────────────────────────────────────────────────────────────────────
async function downloadPDF() {
  const query = document.getElementById('queryInput').value.trim();
  if (!query) return;
  showLoading('Gerando relatório PDF...');
  try {
    const r = await fetch(`${API}/reports/pdf`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, language: 'pt-BR' }),
    });
    const blob = await r.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a'); a.href = url; a.download = 'rag-forense-relatorio.pdf'; a.click();
    URL.revokeObjectURL(url);
  } catch (e) { alert('Erro ao gerar PDF: ' + e.message); }
  finally { hideLoading(); }
}

function showError(msg) {
  document.getElementById('resultArea').style.display = 'block';
  document.getElementById('blockedCard').style.display = 'block';
  document.getElementById('answerCard').style.display = 'none';
  document.getElementById('blockedMsg').textContent = `Erro: ${msg}`;
}

// ── Meeting ───────────────────────────────────────────────────────────────────
function loadSampleMeeting() {
  document.getElementById('meetingTitle').value = 'Reunião de Aditivo de Obra — Fundações — ConstrutécBR';
  document.getElementById('meetingTranscript').value = SAMPLE_MEETING;
}

async function validateMeeting() {
  const transcript = document.getElementById('meetingTranscript').value.trim();
  if (transcript.length < 50) { alert('Cole a transcrição da reunião primeiro.'); return; }
  document.getElementById('meetingBtn').disabled = true;
  showLoading('Agentes analisando conformidade da reunião...');
  try {
    const r = await fetch(`${API}/meetings/validate`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        transcript,
        meeting_title: document.getElementById('meetingTitle').value || null,
        meeting_date: document.getElementById('meetingDate').value || null,
      }),
    });
    const d = await r.json();
    hideLoading();
    renderMeetingResult(d);
  } catch (e) { hideLoading(); alert('Erro: ' + e.message); }
  finally { document.getElementById('meetingBtn').disabled = false; }
}

function renderMeetingResult(d) {
  const box = document.getElementById('meetingResult');
  const overall = d.overall_compliance || 'Análise concluída';
  const isOk   = overall.includes('CONFORME') && !overall.includes('NÃO');
  const isWarn = overall.includes('ATENÇÃO');
  const hClass = isOk ? 'ok' : isWarn ? 'warn' : 'fail';
  const conf   = d.metrics?.confidence_score || 0;
  const confPct= Math.round(conf * 100);
  const viols  = d.policy_violations || [];
  const highV  = viols.filter(v => v.severity === 'high').length;
  const midV   = viols.filter(v => v.severity === 'medium').length;

  let html = `<div class="meeting-report">`;

  // ── Header strip
  html += `<div class="mr-header ${hClass}">
    <div class="mr-overall">
      <span class="mr-badge ${hClass}">${esc(overall)}</span>
      <button class="btn-pdf-meeting" onclick="downloadMeetingPDF()">
        <svg viewBox="0 0 14 14" fill="none" width="13" height="13"><path d="M2 10v2h10v-2M7 2v7M4.5 6.5L7 9l2.5-2.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg>
        Baixar relatório PDF
      </button>
    </div>
    <div class="mr-meta">
      <span class="mr-meta-item">ID ${(d.query_id||'').slice(0,8)}</span>
      ${d.meeting_title ? `<span class="mr-meta-item">${esc(d.meeting_title)}</span>` : ''}
      <span class="mr-meta-item">${viols.length} violações</span>
      <span class="mr-meta-item">Confiança: ${confPct}%</span>
      <span class="mr-meta-item">${d.metrics?.latency_ms || 0}ms</span>
    </div>
  </div>`;

  // ── Scores strip
  html += `<div class="mr-section">
    <div class="mr-section-title">
      <svg viewBox="0 0 14 14" fill="none" width="12" height="12"><rect x="1" y="7" width="3" height="6" stroke="currentColor" stroke-width="1.2"/><rect x="5.5" y="4" width="3" height="9" stroke="currentColor" stroke-width="1.2"/><rect x="10" y="1.5" width="3" height="11.5" stroke="currentColor" stroke-width="1.2"/></svg>
      Métricas da análise
    </div>
    <div class="mr-scores">
      <div class="mr-score-item">
        <div class="mrs-val">${confPct}%</div>
        <div class="mrs-lbl">Confiança</div>
        <div class="mrs-bar" style="width:${confPct}%;background:${confPct>=75?'var(--success)':confPct>=50?'var(--amber)':'var(--danger)'}"></div>
      </div>
      <div class="mr-score-item">
        <div class="mrs-val">${Math.round((d.metrics?.faithfulness_score||0)*100)}%</div>
        <div class="mrs-lbl">Fidelidade</div>
        <div class="mrs-bar" style="width:${Math.round((d.metrics?.faithfulness_score||0)*100)}%"></div>
      </div>
      <div class="mr-score-item">
        <div class="mrs-val">${viols.length}</div>
        <div class="mrs-lbl">Violações</div>
        <div class="mrs-bar" style="width:${Math.min(viols.length*10,100)}%;background:var(--danger)"></div>
      </div>
    </div>
  </div>`;

  // ── Summary
  if (d.summary) {
    html += `<div class="mr-section">
      <div class="mr-section-title">
        <svg viewBox="0 0 14 14" fill="none" width="12" height="12"><path d="M2 4h10M2 7h7M2 10h5" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></svg>
        Resumo executivo
      </div>
      <div class="mr-summary">${renderMarkdown(d.summary)}</div>
    </div>`;
  }

  // ── Violations
  if (viols.length) {
    html += `<div class="mr-section">
      <div class="mr-section-title" style="color:var(--danger)">
        <svg viewBox="0 0 14 14" fill="none" width="12" height="12"><path d="M7 1.5l5.5 11H1.5L7 1.5z" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/></svg>
        Violações de política (${viols.length})
        ${highV ? `<span style="font-family:var(--mono);font-size:10px;background:var(--danger-bg);color:var(--danger);padding:1px 8px;border-radius:10px">${highV} alta</span>` : ''}
        ${midV  ? `<span style="font-family:var(--mono);font-size:10px;background:var(--warning-bg);color:var(--warning);padding:1px 8px;border-radius:10px">${midV} média</span>` : ''}
      </div>
      <div class="violations-wrap mr-violations-list">` +
        viols.map(v => `
        <div class="violation-item ${v.severity}">
          <div class="vi-top">
            <span class="vi-sev ${v.severity}">${v.severity==='high'?'▲':v.severity==='medium'?'●':'▪'} ${sevLabel(v.severity)}</span>
            <span class="vi-ref">${esc(v.clause_reference)}</span>
          </div>
          <div class="vi-desc">${esc(v.violation_description)}</div>
          ${v.recommendation ? `<div class="vi-rec"><span style="font-size:14px">💡</span><span>${esc(v.recommendation)}</span></div>` : ''}
        </div>`).join('') +
      `</div>
    </div>`;
  }

  // ── Agent Timeline
  if (d.agent_timeline?.length) {
    html += `<div class="mr-section">
      <div class="mr-section-title">
        <svg viewBox="0 0 14 14" fill="none" width="12" height="12"><circle cx="7" cy="7" r="5.5" stroke="currentColor" stroke-width="1.2"/><path d="M7 4v3.5l2 2" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/></svg>
        Agent timeline
      </div>
      <div class="mr-timeline">` +
        d.agent_timeline.filter(e => e.event !== 'safety_check_input' && e.event !== 'safety_check_output').map(e => {
          const cls  = AGENT_COLORS[e.agent] || 'tl-orc';
          const abbr = AGENT_ABBR[e.agent]   || e.agent.replace('AGENT-','');
          return `<div class="timeline-item">
            <div class="tl-icon ${cls}">${abbr}</div>
            <div class="tl-body">
              <div class="tl-name">${esc(e.agent)} — ${e.event.replace(/_/g,' ')}</div>
              ${e.detail ? `<div class="tl-detail">${esc(e.detail)}</div>` : ''}
              ${e.duration_ms ? `<div class="tl-time">${e.duration_ms}ms</div>` : ''}
            </div>
          </div>`;
        }).join('') +
      `</div>
    </div>`;
  }

  // ── Footer
  html += `<div class="mr-footer">
    <span class="mr-footer-meta">${new Date().toLocaleString('pt-BR')} · RAG Forense v2.1</span>
    <div class="mr-footer-actions">
      <button class="btn-pdf-meeting" onclick="downloadMeetingPDF()">
        <svg viewBox="0 0 14 14" fill="none" width="13" height="13"><path d="M2 10v2h10v-2M7 2v7M4.5 6.5L7 9l2.5-2.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg>
        Baixar PDF
      </button>
    </div>
  </div>`;

  html += `</div>`;
  box.innerHTML = html;
  box.scrollIntoView({ behavior:'smooth', block:'start' });
}

// Store last meeting data for PDF download
let _lastMeetingRequest = null;

async function downloadMeetingPDF() {
  const transcript = document.getElementById('meetingTranscript').value.trim();
  if (!transcript) { showToast('Nenhuma reunião validada ainda.', 'error'); return; }
  const btn = document.querySelector('.btn-pdf-meeting');
  if (btn) btn.disabled = true;
  showLoading('Gerando relatório PDF da reunião...');
  try {
    const r = await fetch(`${API}/meetings/pdf`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        transcript,
        meeting_title: document.getElementById('meetingTitle').value || null,
        meeting_date:  document.getElementById('meetingDate').value  || null,
      }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const blob = await r.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `reuniao-conformidade-${new Date().toISOString().slice(0,10)}.pdf`;
    a.click();
    URL.revokeObjectURL(url);
    showToast('PDF gerado com sucesso.', 'success');
  } catch (e) {
    showToast('Erro ao gerar PDF: ' + e.message, 'error');
  } finally {
    hideLoading();
    if (btn) btn.disabled = false;
  }
}

// ── Benchmark ─────────────────────────────────────────────────────────────────
async function runBenchmark() {
  const query = document.getElementById('benchQuery').value.trim();
  if (!query) { alert('Digite uma pergunta para comparar.'); return; }
  document.getElementById('benchBtn').disabled = true;
  showLoading('Executando comparação single vs multi-agente...');
  try {
    const r = await fetch(`${API}/benchmark/compare`, {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({ query }),
    });
    const d = await r.json();
    hideLoading(); renderBenchmark(d);
  } catch (e) { hideLoading(); alert('Erro: ' + e.message); }
  finally { document.getElementById('benchBtn').disabled = false; }
}

function renderBenchmark(d) {
  document.getElementById('benchResult').style.display = 'block';
  const s = d.single_agent; const m = d.multi_agent; const c = d.comparison;
  const side = resp => `
    <div class="bench-stat"><span>Confiança</span><span>${pct(resp.metrics?.confidence_score)}</span></div>
    <div class="bench-stat"><span>Fidelidade</span><span>${pct(resp.metrics?.faithfulness_score)}</span></div>
    <div class="bench-stat"><span>Violações</span><span>${resp.violations_found?.length || 0}</span></div>
    <div class="bench-stat"><span>Fragmentos</span><span>${resp.source_fragments?.length || 0}</span></div>
    <div class="bench-stat"><span>Agentes</span><span>${(resp.metrics?.agents_activated || []).length}</span></div>
    <div class="bench-stat"><span>Latência</span><span>${resp.metrics?.latency_ms || 0}ms</span></div>
    <div style="font-size:12px;color:var(--text2);margin-top:10px;line-height:1.6">${esc((resp.answer||'').substring(0,280))}${(resp.answer?.length||0)>280?'...':''}</div>`;
  document.getElementById('benchSingle').innerHTML = side(s);
  document.getElementById('benchMulti').innerHTML = side(m);
  const cd = c.confidence_improvement || 0;
  document.getElementById('benchComparison').innerHTML = `
    <span class="bench-win">${c.winner === 'multi_agent' ? '&#10003; Multi-agente superior' : '= Resultados similares'}</span>
    <div class="bench-delta">
      <div class="delta-item">Confiança: <span class="${cd > 0 ? 'delta-pos' : 'delta-neg'}">${cd > 0 ? '+' : ''}${Math.round(cd * 100)}%</span></div>
      <div class="delta-item">Violações: <span class="${(c.violations_delta||0)>0?'delta-pos':''}">${(c.violations_delta||0)>0?'+':''}${c.violations_delta||0}</span></div>
      <div class="delta-item">Fragmentos: <span class="${(c.fragments_delta||0)>0?'delta-pos':''}">${(c.fragments_delta||0)>0?'+':''}${c.fragments_delta||0}</span></div>
      <div class="delta-item">Latência: ${c.latency_delta_ms > 0 ? '+' : ''}${c.latency_delta_ms}ms</div>
    </div>`;
  document.getElementById('benchResult').scrollIntoView({ behavior:'smooth' });
}

// ── Documents — separação ref/ext ─────────────────────────────────────────────
function selectDocType(type) {
  currentDocType = type;
  const tabRef = document.getElementById('tabRef');
  const tabExt = document.getElementById('tabExt');
  const areaTitle = document.getElementById('uploadAreaTitle');
  const docType = document.getElementById('docType');
  const supplierGroup = document.getElementById('supplierGroup');
  const docTypeLabel = document.getElementById('docTypeLabel');

  if (type === 'ref') {
    tabRef.className = 'doc-type-tab sel-ref';
    tabExt.className = 'doc-type-tab';
    areaTitle.textContent = 'Arraste um documento de política interna aqui';
    docTypeLabel.textContent = 'Tipo de política';
    docType.innerHTML = `<option value="policy">Política interna</option>
      <option value="sop">SOP / Procedimento</option>
      <option value="norm">Norma regulatória</option>
      <option value="jurisprudence">Jurisprudência / Legislação</option>
      <option value="financial">Política financeira</option>`;
    supplierGroup.style.display = 'none';
  } else {
    tabRef.className = 'doc-type-tab';
    tabExt.className = 'doc-type-tab sel-ext';
    areaTitle.textContent = 'Arraste um contrato de fornecedor aqui';
    docTypeLabel.textContent = 'Tipo de documento';
    docType.innerHTML = `<option value="contract">Contrato</option>
      <option value="sop">Proposta comercial</option>`;
    supplierGroup.style.display = 'block';
  }
}

let uploadedFile = null;
function handleDragOver(e) { e.preventDefault(); document.getElementById('uploadArea').classList.add('drag-over'); }
function handleDrop(e) { e.preventDefault(); document.getElementById('uploadArea').classList.remove('drag-over'); const f = e.dataTransfer.files[0]; if (f) prepUpload(f); }
function handleFileSelect(e) { const f = e.target.files[0]; if (f) prepUpload(f); }

function prepUpload(file) {
  uploadedFile = file;
  document.getElementById('docName').value = file.name;
  document.getElementById('uploadForm').style.display = 'block';
  document.getElementById('uploadArea').style.display = 'none';
}
function cancelUpload() {
  uploadedFile = null;
  document.getElementById('uploadForm').style.display = 'none';
  document.getElementById('uploadArea').style.display = 'block';
  document.getElementById('fileInput').value = '';
}

async function submitUpload() {
  if (!uploadedFile) return;
  document.getElementById('uploadBtn').disabled = true;
  document.getElementById('uploadForm').style.display = 'none';
  document.getElementById('uploadProgress').style.display = 'block';
  document.getElementById('progFill').style.width = '40%';
  document.getElementById('progLabel').textContent = 'Extraindo texto e gerando embeddings...';

  const fd = new FormData();
  fd.append('file', uploadedFile);
  fd.append('document_type', document.getElementById('docType').value);
  fd.append('document_name', document.getElementById('docName').value || uploadedFile.name);
  fd.append('is_reference', currentDocType === 'ref' ? 'true' : 'false');
  if (currentDocType === 'ext') fd.append('supplier_name', document.getElementById('supplierName').value || '');

  try {
    document.getElementById('progFill').style.width = '75%';
    const r = await fetch(`${API}/documents/upload`, { method:'POST', body:fd });
    const d = await r.json();
    document.getElementById('progFill').style.width = '100%';
    document.getElementById('progLabel').textContent = '&#10003; Documento indexado com sucesso!';

    setTimeout(() => {
      document.getElementById('uploadProgress').style.display = 'none';
      document.getElementById('uploadArea').style.display = 'block';
      if (currentDocType === 'ref') {
        indexedRef.push({ ...d, display_type: 'ref' });
      } else {
        indexedExt.push({ ...d, supplier_name: document.getElementById('supplierName').value, display_type: 'ext' });
      }
      renderDocLists();
      if (d.proactive_alert_id !== null && currentDocType === 'ext') {
        document.getElementById('proactiveAlertBox').style.display = 'block';
        document.getElementById('proactiveAlertContent').innerHTML =
          `Análise proativa iniciada para <strong>${d.document_name}</strong>. Verifique <strong>Alertas Proativos</strong> em instantes.`;
        setTimeout(() => checkAlertsBadge(), 10000);
      }
      uploadedFile = null;
      document.getElementById('fileInput').value = '';
      document.getElementById('supplierName').value = '';
      document.getElementById('uploadBtn').disabled = false;
    }, 1500);
  } catch (e) {
    document.getElementById('progLabel').textContent = `Erro: ${e.message}`;
    setTimeout(() => {
      document.getElementById('uploadProgress').style.display = 'none';
      document.getElementById('uploadForm').style.display = 'block';
      document.getElementById('uploadBtn').disabled = false;
    }, 3000);
  }
}

async function loadDocuments() {
  // Mostrar indicador de loading nas listas
  const refList = document.getElementById('docsRefList');
  const extList = document.getElementById('docsExtList');
  if (refList) refList.innerHTML = '<div style="font-size:12px;color:var(--text3);padding:8px 0">Carregando...</div>';
  if (extList) extList.innerHTML = '<div style="font-size:12px;color:var(--text3);padding:8px 0">Carregando...</div>';
  try {
    const r = await fetch(`${API}/documents`);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const d = await r.json();
    indexedRef = (d.reference || []).map(doc => ({
      document_id: doc.document_id,
      document_name: doc.document_name,
      document_type: doc.document_type,
      pages_extracted: doc.pages_extracted || 0,
      chunks_created: doc.chunks_created || 0,
      display_type: 'ref',
    }));
    indexedExt = (d.external || []).map(doc => ({
      document_id: doc.document_id,
      document_name: doc.document_name,
      document_type: doc.document_type,
      pages_extracted: doc.pages_extracted || 0,
      chunks_created: doc.chunks_created || 0,
      display_type: 'ext',
    }));
    renderDocLists();
  } catch (e) {
    console.warn('loadDocuments error:', e);
    if (refList) refList.innerHTML = '<div style="font-size:12px;color:var(--danger);padding:8px 0">Erro ao carregar documentos.</div>';
    if (extList) extList.innerHTML = '';
  }
}

function renderDocLists() {
  // Base de referência
  const refList = document.getElementById('docsRefList');
  document.getElementById('countRef').textContent = `${indexedRef.length} documento${indexedRef.length !== 1 ? 's' : ''}`;
  if (!indexedRef.length) {
    refList.innerHTML = `<div style="font-size:12px;color:var(--text3);padding:8px 0">Nenhuma política indexada ainda.</div>`;
  } else {
    refList.innerHTML = indexedRef.map((d, i) => `
      <div class="doc-item" id="docref-${i}">
        <div style="flex:1;min-width:0">
          <div class="doc-name">${esc(d.document_name)}</div>
          <div class="doc-meta"><span>${d.document_type}</span><span>${d.pages_extracted} pág.</span><span>${d.chunks_created} chunks</span></div>
        </div>
        <div style="display:flex;align-items:center;gap:8px;flex-shrink:0">
          <span class="doc-badge-ref">Referência</span>
          <span class="doc-ok">&#10003; Indexado</span>
          <button class="btn-delete" onclick="confirmDelete('ref', ${i}, '${d.document_id}', '${d.document_type}', '${esc(d.document_name)}')" title="Remover documento">
            <svg viewBox="0 0 14 14" fill="none" width="13" height="13"><path d="M2 3.5h10M5.5 3.5V2.5a1 1 0 011-1h1a1 1 0 011 1v1M6 6v4M8 6v4M3 3.5l.7 7a1 1 0 001 .9h4.6a1 1 0 001-.9l.7-7" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/></svg>
          </button>
        </div>
      </div>`).join('');
  }

  // Contratos de fornecedores
  const extList = document.getElementById('docsExtList');
  document.getElementById('countExt').textContent = `${indexedExt.length} contrato${indexedExt.length !== 1 ? 's' : ''}`;
  if (!indexedExt.length) {
    extList.innerHTML = `<div style="font-size:12px;color:var(--text3);padding:8px 0">Nenhum contrato indexado ainda.</div>`;
  } else {
    extList.innerHTML = indexedExt.map((d, i) => `
      <div class="doc-item" id="docext-${i}">
        <div style="flex:1;min-width:0">
          <div class="doc-name">${esc(d.document_name)}</div>
          <div class="doc-meta">
            ${d.supplier_name ? `<span style="font-weight:500;color:var(--warning)">${esc(d.supplier_name)}</span>` : ''}
            <span>${d.document_type}</span><span>${d.pages_extracted} pág.</span><span>${d.chunks_created} chunks</span>
          </div>
        </div>
        <div style="display:flex;align-items:center;gap:8px;flex-shrink:0">
          <span class="doc-badge-ext">Fornecedor</span>
          <span class="doc-ok">&#10003; Indexado</span>
          <button class="btn-delete" onclick="confirmDelete('ext', ${i}, '${d.document_id}', '${d.document_type}', '${esc(d.document_name)}')" title="Remover contrato">
            <svg viewBox="0 0 14 14" fill="none" width="13" height="13"><path d="M2 3.5h10M5.5 3.5V2.5a1 1 0 011-1h1a1 1 0 011 1v1M6 6v4M8 6v4M3 3.5l.7 7a1 1 0 001 .9h4.6a1 1 0 001-.9l.7-7" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/></svg>
          </button>
        </div>
      </div>`).join('');
  }
}

// ── Alerts ────────────────────────────────────────────────────────────────────
async function loadAlerts() {
  const box = document.getElementById('alertsList');
  box.innerHTML = `<div class="empty-state">Carregando alertas...</div>`;
  try {
    const r = await fetch(`${API}/audit/alerts?limit=20`);
    const d = await r.json();
    if (!d.alerts?.length) {
      box.innerHTML = `<div class="empty-state"><div style="font-size:28px;margin-bottom:10px;opacity:.4">&#9888;</div>Nenhum alerta proativo ainda. Faça upload de um contrato de fornecedor para análise automática.</div>`;
      return;
    }
    box.innerHTML = d.alerts.map(a => `
      <div class="alert-card ${a.risk_level}">
        <div class="alert-hdr">
          <div class="alert-doc">${esc(a.document_name)}</div>
          <div class="alert-count">${a.violations_count} violações · ${a.risk_level.toUpperCase()}</div>
        </div>
        <div style="font-size:11px;color:var(--text3);font-family:var(--mono);margin-bottom:8px">${fmtDate(a.created_at)}</div>
        ${(a.violations||[]).slice(0,3).map(v => `
          <div style="font-size:12px;color:var(--text2);margin-top:5px;padding-left:8px;border-left:2px solid var(--border2)">
            <span class="v-sev sev-${v.severity}" style="margin-right:6px">${v.severity.toUpperCase()}</span>
            ${esc(v.violation_description)}
          </div>`).join('')}
      </div>`).join('');
  } catch { box.innerHTML = `<div class="empty-state">Erro ao carregar alertas.</div>`; }
}

// ── Audit ─────────────────────────────────────────────────────────────────────
async function loadAudit() {
  const tbody = document.getElementById('auditBody');
  tbody.innerHTML = '<tr><td colspan="6" class="t-empty">Carregando...</td></tr>';
  try {
    const r = await fetch(`${API}/audit/trail?limit=50`);
    const d = await r.json();
    if (!d.entries?.length) { tbody.innerHTML = '<tr><td colspan="6" class="t-empty">Nenhum registro ainda.</td></tr>'; return; }
    tbody.innerHTML = d.entries.map(e => `
      <tr>
        <td style="font-family:var(--mono);font-size:10px;white-space:nowrap;color:var(--text3)">${fmtDate(e.timestamp)}</td>
        <td class="a-query">${esc(e.query||'')}</td>
        <td class="a-agents">${(e.agents_activated||[]).map(a=>a.replace('AGENT-','')).join(' · ')}</td>
        <td style="font-family:var(--mono);font-size:11px;${(e.violations_count||0)>0?'color:var(--danger)':''}">${e.violations_count||0}</td>
        <td style="font-family:var(--mono);font-size:11px">${pct(e.confidence_score||0)}</td>
        <td class="${e.safety_blocked?'a-blocked':'a-ok'}">${e.safety_blocked?'Bloqueado':'OK'}</td>
      </tr>`).join('');
  } catch { tbody.innerHTML = '<tr><td colspan="6" class="t-empty">Erro ao carregar.</td></tr>'; }
}
async function exportAudit() { window.open(`${API}/audit/trail/export`, '_blank'); }

// ── Metrics ───────────────────────────────────────────────────────────────────

// ── Funções de limpeza de histórico ──────────────────────────────────────
async function clearMetrics() {
  if (!confirm('Apagar todo o histórico de métricas? Esta ação não pode ser desfeita.')) return;
  try {
    const r = await fetch('/api/v1/metrics/clear', { method: 'DELETE' });
    const d = await r.json();
    showToast(`✓ ${d.deleted} registros de métricas removidos`, 'success');
    loadMetrics();
  } catch (e) { showToast('Erro ao limpar métricas', 'error'); }
}

async function clearAudit() {
  if (!confirm('Apagar todo o histórico de auditoria? Esta ação não pode ser desfeita.')) return;
  try {
    const r = await fetch('/api/v1/audit/clear', { method: 'DELETE' });
    const d = await r.json();
    showToast(`✓ ${d.deleted} registros de auditoria removidos`, 'success');
    loadAudit();
  } catch (e) { showToast('Erro ao limpar auditoria', 'error'); }
}

async function clearAlerts() {
  if (!confirm('Apagar todos os alertas proativos? Esta ação não pode ser desfeita.')) return;
  try {
    const r = await fetch('/api/v1/audit/alerts/clear', { method: 'DELETE' });
    const d = await r.json();
    showToast(`✓ ${d.deleted} alertas removidos`, 'success');
    loadAlerts();
  } catch (e) { showToast('Erro ao limpar alertas', 'error'); }
}

function showToast(msg, type = 'success') {
  document.querySelectorAll('.toast-notification').forEach(t => t.remove());
  const t = document.createElement('div');
  t.className = `toast-notification toast-${type === true || type === 'error' ? 'error' : type}`;
  t.textContent = msg;
  document.body.appendChild(t);
  setTimeout(() => t.remove(), 3500);
}

// ── Chart instances ───────────────────────────────────────────────────────────
let _charts = {};
function _destroyChart(id) { if (_charts[id]) { _charts[id].destroy(); delete _charts[id]; } }

async function loadMetrics() {
  try {
    const r = await fetch(`${API}/metrics/summary`);
    const d = await r.json();
    // KPI cards
    animateCount('mTotal', d.total_queries ?? 0);
    document.getElementById('mAvgConf').textContent = d.avg_confidence ? pct(d.avg_confidence) : '—';
    document.getElementById('mAvgLat').textContent = d.avg_latency_ms ? `${Math.round(d.avg_latency_ms)}ms` : '—';
    animateCount('mViol', d.violations_detected ?? 0);
    document.getElementById('mRej').textContent = d.rejection_rate != null ? pct(d.rejection_rate) : '—';
    animateCount('mAlerts', d.proactive_alerts_total ?? 0);
    // Charts
    renderChartsFromSummary(d);
    // Also load detail
    loadDetailMetrics();
  } catch {}
}

async function loadDetailMetrics() {
  try {
    const r = await fetch(`${API}/audit/trail?limit=20`);
    const d = await r.json();
    const entries = (d.entries || []).reverse();
    if (!entries.length) return;

    const labels = entries.map((e, i) => `#${i+1}`);
    const conf = entries.map(e => Math.round((e.confidence_score || 0) * 100));
    const lat = entries.map(e => e.latency_ms || 0);

    // Confidence line chart
    _destroyChart('conf');
    const ctxConf = document.getElementById('chartConfidence');
    if (ctxConf) _charts['conf'] = new Chart(ctxConf, {
      type: 'line',
      data: {
        labels,
        datasets: [{
          label: 'Confiança %', data: conf,
          borderColor: '#EF9F27', backgroundColor: 'rgba(239,159,39,.08)',
          borderWidth: 2, pointRadius: 3, pointBackgroundColor: '#EF9F27',
          fill: true, tension: .4
        }]
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          y: { min: 0, max: 100, grid: { color: '#e4e1d8' }, ticks: { font: { family: 'IBM Plex Mono', size: 10 }, color: '#9b9790', callback: v => v + '%' } },
          x: { grid: { display: false }, ticks: { font: { family: 'IBM Plex Mono', size: 9 }, color: '#9b9790' } }
        }
      }
    });

    // Latency chart
    _destroyChart('lat');
    const ctxLat = document.getElementById('chartLatency');
    if (ctxLat) _charts['lat'] = new Chart(ctxLat, {
      type: 'bar',
      data: {
        labels,
        datasets: [{
          label: 'ms', data: lat,
          backgroundColor: 'rgba(124,58,237,.15)', borderColor: '#7c3aed',
          borderWidth: 1.5, borderRadius: 4
        }]
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          y: { grid: { color: '#e4e1d8' }, ticks: { font: { family: 'IBM Plex Mono', size: 10 }, color: '#9b9790', callback: v => v + 'ms' } },
          x: { grid: { display: false }, ticks: { font: { family: 'IBM Plex Mono', size: 9 }, color: '#9b9790' } }
        }
      }
    });

    // Agent frequency
    const agentCount = {};
    entries.forEach(e => (e.agents_activated || []).forEach(a => { agentCount[a] = (agentCount[a] || 0) + 1; }));
    const agentLabels = Object.keys(agentCount).map(k => k.replace('AGENT-', ''));
    const agentData = Object.values(agentCount);
    const agentColors = ['rgba(24,95,165,.7)', 'rgba(30,122,62,.7)', 'rgba(145,94,8,.7)', 'rgba(153,60,29,.7)', 'rgba(124,58,237,.7)', 'rgba(239,159,39,.7)'];
    _destroyChart('agfreq');
    const ctxFreq = document.getElementById('chartAgentFreq');
    if (ctxFreq && agentLabels.length) _charts['agfreq'] = new Chart(ctxFreq, {
      type: 'bar',
      data: {
        labels: agentLabels,
        datasets: [{ label: 'Ativações', data: agentData, backgroundColor: agentColors, borderRadius: 4 }]
      },
      options: {
        responsive: true, maintainAspectRatio: false, indexAxis: 'y',
        plugins: { legend: { display: false } },
        scales: {
          x: { grid: { color: '#e4e1d8' }, ticks: { font: { family: 'IBM Plex Mono', size: 10 }, color: '#9b9790' } },
          y: { grid: { display: false }, ticks: { font: { family: 'IBM Plex Mono', size: 10 }, color: '#5a5750' } }
        }
      }
    });

    // Violations per agent
    const violPerAgent = {};
    entries.forEach(e => {
      const total = e.violations_count || 0;
      const agents = e.agents_activated || [];
      if (agents.length > 0) agents.forEach(a => { violPerAgent[a] = (violPerAgent[a] || 0) + Math.ceil(total / agents.length); });
    });
    const vagLabels = Object.keys(violPerAgent).map(k => k.replace('AGENT-', ''));
    const vagData = Object.values(violPerAgent);
    _destroyChart('vag');
    const ctxVag = document.getElementById('chartAgents');
    if (ctxVag && vagLabels.length) _charts['vag'] = new Chart(ctxVag, {
      type: 'bar',
      data: {
        labels: vagLabels,
        datasets: [{ label: 'Violações', data: vagData, backgroundColor: 'rgba(176,32,32,.15)', borderColor: '#b02020', borderWidth: 1.5, borderRadius: 4 }]
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          y: { grid: { color: '#e4e1d8' }, ticks: { font: { family: 'IBM Plex Mono', size: 10 }, color: '#9b9790' } },
          x: { grid: { display: false }, ticks: { font: { family: 'IBM Plex Mono', size: 10 }, color: '#5a5750' } }
        }
      }
    });
  } catch {}
}

function renderChartsFromSummary(d) {
  // Risk donut
  const high = Math.round((d.proactive_alerts_total || 0) * .5);
  const med = Math.round((d.proactive_alerts_total || 0) * .35);
  const low = Math.max(0, (d.proactive_alerts_total || 0) - high - med);
  _destroyChart('risk');
  const ctxRisk = document.getElementById('chartRisk');
  if (ctxRisk) _charts['risk'] = new Chart(ctxRisk, {
    type: 'doughnut',
    data: {
      labels: ['Alto', 'Médio', 'Baixo'],
      datasets: [{ data: [high || 1, med || 1, low || 1], backgroundColor: ['#b02020','#d4820a','#185FA5'], borderWidth: 0, hoverOffset: 4 }]
    },
    options: {
      responsive: true, maintainAspectRatio: false,
      plugins: { legend: { position: 'bottom', labels: { font: { family: 'IBM Plex Mono', size: 10 }, color: '#5a5750', boxWidth: 10, padding: 10 } } },
      cutout: '62%'
    }
  });
}

function animateCount(id, target) {
  const el = document.getElementById(id);
  if (!el) return;
  if (target === 0) { el.textContent = '0'; return; }
  const start = 0; const dur = 800;
  const t0 = performance.now();
  const step = (t) => {
    const p = Math.min((t - t0) / dur, 1);
    el.textContent = Math.round(start + (target - start) * (1 - Math.pow(1 - p, 3)));
    if (p < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}


// ── Agent Pipeline ────────────────────────────────────────────────────────────
let _pipelineTimer = null;
const PIPELINE_AGENTS = ['ORC','JUR','FIN','COM','SAU','VAL'];

function showPipeline() {
  const panel = document.getElementById('agentPipeline');
  if (!panel) return;
  panel.style.display = 'block';
  PIPELINE_AGENTS.forEach(a => {
    const el = document.getElementById('pa-' + a);
    if (!el) return;
    el.className = 'pa-item';
    const s = el.querySelector('.pa-status'); if (s) s.innerHTML = '';
    const d = el.querySelector('.pa-detail'); if (d) d.textContent = '';
  });
}

function hidePipeline() {
  const panel = document.getElementById('agentPipeline');
  if (panel) panel.style.display = 'none';
}

// activateAgent / doneAgent — compat shims, real state driven by _setPipelineStatus
function activateAgent(abbr) { _setPipelineStatus(abbr, 'active'); }
function doneAgent(abbr)     { _setPipelineStatus(abbr, 'done'); }

// ── Helpers ───────────────────────────────────────────────────────────────────
function pct(v) { return `${Math.round((v||0)*100)}%`; }
function esc(s) { return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'); }
function fmtDate(iso) { if (!iso) return '—'; const d = new Date(iso); return d.toLocaleDateString('pt-BR') + ' ' + d.toLocaleTimeString('pt-BR',{hour:'2-digit',minute:'2-digit'}); }
function sevLabel(s) { return {high:'Alta',medium:'Média',low:'Baixa'}[s]||s; }
function hallLabel(r) { return {none:'Nenhum',low:'Baixo',medium:'Médio',high:'Alto'}[r]||r||'—'; }
function setBar(id, val) {
  const el = document.getElementById(id); if (!el) return;
  const p = Math.round((val||0)*100);
  el.style.width = p + '%';
  el.style.background = p >= 75 ? '#1D9E75' : p >= 50 ? '#BA7517' : '#A32D2D';
}
function showLoading(msg, sub) {
  document.getElementById('loadingOverlay').style.display='flex';
  document.getElementById('loadingText').textContent = msg || 'Processando...';
  const sub_el = document.getElementById('loadingSub');
  if (sub_el) sub_el.textContent = sub || 'Azure OpenAI · AI Search · Cosmos DB';
}
function hideLoading() { document.getElementById('loadingOverlay').style.display='none'; }

// ── Delete document ───────────────────────────────────────────────────────────
function confirmDelete(listType, idx, documentId, documentType, documentName) {
  const modal = document.getElementById('deleteModal');
  document.getElementById('deleteModalName').textContent = documentName;
  document.getElementById('deleteModalType').textContent = listType === 'ref'
    ? 'política interna da base de referência'
    : 'contrato de fornecedor';
  document.getElementById('deleteModalWarn').textContent = listType === 'ref'
    ? 'Após a exclusão, consultas baseadas nesta política não terão mais esse documento como referência.'
    : 'Após a exclusão, o contrato não poderá mais ser analisado. O upload precisará ser refeito se necessário.';
  modal.style.display = 'flex';
  modal.dataset.listType = listType;
  modal.dataset.idx = idx;
  modal.dataset.documentId = documentId;
  modal.dataset.documentType = documentType;
}

function closeDeleteModal() {
  document.getElementById('deleteModal').style.display = 'none';
}

async function executeDelete() {
  const modal = document.getElementById('deleteModal');
  const { listType, idx, documentId, documentType } = modal.dataset;
  const isRef = listType === 'ref';

  closeDeleteModal();
  showLoading('Removendo documento do índice...');

  try {
    const params = new URLSearchParams({
      document_type: documentType,
      is_reference: isRef ? 'true' : 'false',
    });
    const r = await fetch(`${API}/documents/${documentId}?${params}`, { method: 'DELETE' });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);

    if (isRef) {
      indexedRef.splice(parseInt(idx), 1);
    } else {
      indexedExt.splice(parseInt(idx), 1);
    }
    renderDocLists();
    hideLoading();
    showToast('Documento removido com sucesso.');
  } catch (e) {
    hideLoading();
    showToast('Erro ao remover: ' + e.message, true);
  }
}

// showToast unified below

document.addEventListener('keydown', e => { if (e.ctrlKey && e.key === 'Enter') runQuery(); });
