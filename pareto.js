function ensureModal() {
  let modal = document.getElementById('paretoModal');
  if (modal) return modal;
  modal = document.createElement('div');
  modal.id = 'paretoModal';
  modal.style.cssText = 'position:fixed; inset:0; background:rgba(15,23,42,.55); display:none; align-items:center; justify-content:center; z-index:9999;';
  modal.innerHTML = `
    <div style="background:#fff; width:min(1100px, 96vw); max-height:92vh; border-radius:14px; border:1px solid #e5e7eb; box-shadow:0 30px 80px rgba(0,0,0,.25); overflow:hidden;">
      <div style="display:flex; align-items:center; justify-content:space-between; padding:12px 14px; border-bottom:1px solid #e5e7eb;">
        <div id="paretoTitle" style="font-weight:800; color:#0f172a;">Pareto</div>
        <button id="paretoClose" style="background:#0f172a; color:#fff; border:0; padding:8px 12px; border-radius:10px; font-weight:800; cursor:pointer;">Fechar</button>
      </div>
      <div style="padding:10px 12px;">
        <div id="paretoChart" style="width:100%; height:484px;"></div>
        <div id="paretoHint" style="color:#475569; font-size:12px; margin-top:6px;"></div>
        <div id="paretoDrill" style="margin-top:10px; display:none;">
          <div style="display:flex; align-items:flex-end; justify-content:space-between; gap:12px; flex-wrap:wrap; margin: 6px 0 8px 0;">
            <div id="paretoDrillTitle" style="font-weight:800; color:#0f172a;"></div>
            <label style="font-size:12px; color:#475569; display:flex; flex-direction:column; gap:6px;">
              Filtro rápido
              <select id="paretoDrillLimit" style="background:#fff; border:1px solid #e5e7eb; border-radius:10px; padding:8px 10px; min-width:150px;">
                <option value="50">Top 50</option>
                <option value="100">Top 100</option>
                <option value="300" selected>Top 300</option>
                <option value="0">Todos</option>
              </select>
            </label>
          </div>
          <div style="border:1px solid #e5e7eb; border-radius:12px; overflow:hidden;">
            <table style="width:100%; border-collapse:collapse; font-size:13px;">
              <thead>
                <tr style="background:#f8fafc;">
                  <th style="text-align:left; padding:10px 12px; border-bottom:1px solid #e5e7eb; color:#0f172a;">Itens</th>
                  <th style="text-align:right; padding:10px 12px; border-bottom:1px solid #e5e7eb; color:#0f172a;">Valor</th>
                </tr>
              </thead>
              <tbody id="paretoDrillBody"></tbody>
            </table>
          </div>
          <div id="paretoDrillHint" style="color:#64748b; font-size:12px; margin-top:6px;"></div>
        </div>
      </div>
    </div>
  `;
  document.body.appendChild(modal);
  document.getElementById('paretoClose').onclick = () => { modal.style.display = 'none'; };
  modal.addEventListener('click', (e) => { if (e.target === modal) modal.style.display = 'none'; });
  return modal;
}

function formatBR(n) {
  try {
    return n.toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  } catch { return String(n); }
}

async function openPareto({ tag, month, graphs_start, graphs_end, plano, ctx }) {
  const modal = ensureModal();
  modal.style.display = 'flex';

  const title = document.getElementById('paretoTitle');
  const hint = document.getElementById('paretoHint');
  const drill = document.getElementById('paretoDrill');
  const drillTitle = document.getElementById('paretoDrillTitle');
  const drillBody = document.getElementById('paretoDrillBody');
  const drillHint = document.getElementById('paretoDrillHint');
  const drillLimit = document.getElementById('paretoDrillLimit');

  let __lastDrillItems = null;
  let __lastDrillTotal = null;

  title.textContent = `Pareto — ${tag} — ${month}`;
  hint.textContent = 'Carregando…';

  // limpa drilldown
  if (drill) drill.style.display = 'none';
  if (drillTitle) drillTitle.textContent = '';
  if (drillBody) drillBody.innerHTML = '';
  if (drillHint) drillHint.textContent = '';
  if (drillLimit) drillLimit.value = '300';
  __lastDrillItems = null;
  __lastDrillTotal = null;

  const qs = new URLSearchParams({
    tag,
    month,
    business: (ctx.business || 'brd'),
    graphs_start: graphs_start || '',
    graphs_end: graphs_end || '',
    plano: plano || '__ALL__'
  });
  const res = await fetch(`/pareto?${qs.toString()}`);
  if (!res.ok) {
    hint.textContent = `Falha ao carregar (HTTP ${res.status}).`;
    return;
  }
  const data = await res.json();

  const labels = data.items.map(x => x.plano_contas);
  const values = data.items.map(x => x.total);
  const cum = data.items.map(x => x.cum_pct);

  const bar = {
    type: 'bar',
    x: labels,
    y: values,
    name: 'Valor (R$)',
    marker: { color: '#0f172a' },
    text: values.map(v => formatBR(v)),
    textposition: 'outside',
    cliponaxis: false,
  };

  const line = {
    type: 'scatter',
    x: labels,
    y: cum,
    yaxis: 'y2',
    name: 'Acumulado (%)',
    mode: 'lines+markers+text',
    line: { color: '#16a34a', width: 3 },
    marker: { color: '#16a34a', size: 7 },
    text: cum.map(v => `${v.toFixed(1)}%`),
    textposition: 'top center',
  };

  const layout = {
    template: 'plotly_white',
    margin: { l: 40, r: 50, t: 30, b: 120 },
    height: 520,
    separators: '.,',
    xaxis: { tickangle: -35, automargin: true },
    yaxis: { tickformat: ',.2f' },
    yaxis2: { overlaying: 'y', side: 'right', range: [0, 100], ticksuffix: '%', tickformat: ',.0f' },
    legend: { orientation: 'h', y: 1.15 },
  };

  await Plotly.newPlot('paretoChart', [bar, line], layout, { responsive: true });
  hint.textContent = `Itens: ${data.items.length} · Total: R$ ${formatBR(data.total)} · Clique em uma barra do Pareto para ver os itens.`;

  // Click no Pareto (barra) -> tabela de itens
  const gd = document.getElementById('paretoChart');
  if (gd && gd.removeAllListeners) gd.removeAllListeners('plotly_click');

  if (gd) {
    gd.on('plotly_click', async function(ev) {
      if (!ev || !ev.points || !ev.points.length) return;
      const pt = ev.points[0];
      // Apenas clique nas barras (trace 0)
      if (pt.curveNumber !== 0) return;

      const plano_contas = pt.x;
      if (!plano_contas) return;

      if (drill) drill.style.display = 'block';
      if (drillTitle) drillTitle.textContent = `Detalhamento — ${plano_contas}`;
      if (drillHint) drillHint.textContent = 'Carregando itens…';
      if (drillBody) drillBody.innerHTML = '';

      const qs2 = new URLSearchParams({
        tag,
        month,
        plano_contas,
        business: (ctx.business || 'brd'),
        graphs_start: graphs_start || '',
        graphs_end: graphs_end || '',
        plano: plano || '__ALL__'
      });

      const r2 = await fetch(`/pareto_items?${qs2.toString()}`);
      if (!r2.ok) {
        if (drillHint) drillHint.textContent = `Falha ao carregar itens (HTTP ${r2.status}).`;
        return;
      }
      const d2 = await r2.json();
      const items = d2.items || [];

      __lastDrillItems = items;
      __lastDrillTotal = (d2.total || 0);

      function renderTable() {
        if (!__lastDrillItems) return;
        const lim = drillLimit ? Number(drillLimit.value || 300) : 300;
        const slice = (lim && lim > 0) ? __lastDrillItems.slice(0, lim) : __lastDrillItems;

        if (!slice.length) {
          if (drillBody) drillBody.innerHTML = '';
          if (drillHint) drillHint.textContent = 'Sem itens para este filtro.';
          return;
        }

        const rows = slice.map((it) => {
          const name = (it.item || '').toString();
          const val = Number(it.total || 0);
          return `<tr>
            <td style="padding:9px 12px; border-bottom:1px solid #f1f5f9; color:#0f172a;">${name.replace(/</g,'&lt;')}</td>
            <td style="padding:9px 12px; border-bottom:1px solid #f1f5f9; color:#0f172a; text-align:right; font-variant-numeric: tabular-nums;">R$ ${formatBR(val)}</td>
          </tr>`;
        }).join('');

        if (drillBody) drillBody.innerHTML = rows;
        if (drillHint) drillHint.textContent = `Itens exibidos: ${slice.length} · Total (Pareto): R$ ${formatBR(__lastDrillTotal)}`;
      }

      if (drillLimit) {
        drillLimit.onchange = () => renderTable();
      }

      renderTable();
    });
  }
}

function attachParetoToBarChart(divId, tag, ctx) {
  const gd = document.getElementById(divId);
  if (!gd) return;
  gd.on('plotly_click', function(ev) {
    if (!ev || !ev.points || !ev.points.length) return;
    const month = ev.points[0].x; // YYYY-MM
    openPareto({ tag, month, graphs_start: ctx.graphs_start, graphs_end: ctx.graphs_end, plano: ctx.plano, ctx });
  });
}
