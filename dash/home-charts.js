/* Temperature and hourly electricity charts: React 18 UMD + Recharts 2.15 UMD, no build step, no JSX.
   index.html hands over each /api/dashboard payload through window.dashData and a "dash-data" event. */
(function () {
  'use strict';
  var tempEl = document.getElementById('chart'), miniEl = document.getElementById('mini');
  if (!(window.React && window.ReactDOM && window.Recharts && window.PropTypes)) {
    tempEl.innerHTML = miniEl.innerHTML = '<span class="dot bad"></span> 차트를 불러오지 못함';
    return;
  }

  const h = React.createElement, R = Recharts;
  const useState = React.useState, useEffect = React.useEffect, useMemo = React.useMemo;
  const LEFT = 40, RIGHT = 8;
  const GEO = 'var(--accent)', CIM = 'var(--t2)';
  const SERIES = [['geosil', '거실'], ['cimsil1', '침실1'], ['set', '설정 온도'], ['heat', '난방 kWh']];
  const num = function (v) { return typeof v === 'number' && isFinite(v); };
  const maxOf = function (a) { return Math.max.apply(null, a.filter(num).concat(0)); };

  function useDash() {
    const s = useState(window.dashData || null), set = s[1];
    useEffect(function () {
      const on = function () { set(window.dashData); };
      window.addEventListener('dash-data', on);
      on();
      return function () { window.removeEventListener('dash-data', on); };
    }, []);
    return s[0];
  }
  function useNarrow() {
    const q = useMemo(function () { return window.matchMedia('(max-width: 699px)'); }, []);
    const s = useState(q.matches), set = s[1];
    useEffect(function () {
      const on = function () { set(q.matches); };
      q.addEventListener('change', on);
      return function () { q.removeEventListener('change', on); };
    }, []);
    return s[0];
  }

  // Each row covers one clock hour; the last one is the current, unfinished hour.
  function span(labels, i) {
    const last = labels.length - 1, from = Number(labels[i]);
    const day = from > Number(labels[last]) ? '어제 ' : '오늘 ';
    return day + from + '시~' + (i === last ? '지금' : (from + 1) + '시');
  }
  function tipRow(key, color, name, value, extra) {
    return h('div', { key: key },
      h('span', { className: 'dot', style: { background: color, opacity: 1 } }),
      h('span', null, name + ' ', value == null ? h('span', { className: 'air-nodata' }, '데이터 없음') : value,
        extra ? h('span', { className: 'air-nodata' }, ' · ' + extra) : null));
  }
  function card(title, rows) {
    return h('div', { className: 'air-tip', style: { position: 'static', whiteSpace: 'nowrap' } }, h('b', null, title), rows);
  }

  function TempTip(props) {
    const p = props.active && props.payload && props.payload[0];
    if (!p) return null;
    const r = p.payload, hid = props.hidden, rows = [];
    const deg = function (v) { return num(v) ? v.toFixed(1) + '°C' : null; };
    const room = function (key, color, name) {
      const set = !hid.has('set') && num(r[key + '_set']) ? '설정 ' + deg(r[key + '_set']) : '';
      if (!hid.has(key)) rows.push(tipRow(key, color, name, deg(r[key]), set));
      else if (set) rows.push(tipRow(key, color, name, set));
    };
    room('geosil', GEO, '거실');
    room('cimsil1', CIM, '침실1');
    if (!hid.has('heat')) rows.push(tipRow('heat', 'var(--t3)', '난방', num(r.heat) ? r.heat.toFixed(2) + ' kWh' : null));
    return rows.length ? card(span(props.labels, r.i), rows) : null;
  }

  function TempChart() {
    const d = useDash(), narrow = useNarrow();
    const s = useState(function () { return new Set(); }), hidden = s[0], setHidden = s[1];
    const ch = d && d.chart;
    const rows = useMemo(function () {
      return ch ? ch.labels.map(function (l, i) {
        return { i: i, geosil: ch.geosil[i], cimsil1: ch.cimsil1[i], geosil_set: ch.geosil_set[i], cimsil1_set: ch.cimsil1_set[i], heat: ch.heat_kwh[i] };
      }) : [];
    }, [ch]);
    if (!ch) return null;

    const last = rows.length - 1;
    const all = [].concat(ch.geosil, ch.cimsil1, ch.geosil_set, ch.cimsil1_set).filter(num);
    const lo = Math.floor(Math.min.apply(null, all.length ? all : [18])) - 1;
    const step = Math.max(1, Math.ceil((Math.ceil(Math.max.apply(null, all.length ? all : [24])) + 1 - lo) / 3));
    const every = narrow ? 6 : 4;
    const ticks = rows.map(function (r) { return r.i; }).filter(function (i) { return i === last || (i % every === 0 && last - i > 1); });
    const tick = function (p) {
      const now = p.payload.value === last;
      return h('text', { x: p.x, y: p.y + 12, textAnchor: 'middle', style: now ? { fill: 'var(--accent-text)' } : null },
        now ? '지금' : ch.labels[p.payload.value] + '시');
    };
    const line = function (key, color, set) {
      return h(R.Line, { key: key, dataKey: key, type: set ? 'step' : 'linear', stroke: color, strokeWidth: set ? 1.5 : 2,
        strokeDasharray: set ? '4 4' : undefined, strokeOpacity: set ? 0.7 : 1, connectNulls: false, isAnimationActive: false,
        hide: hidden.has(set ? 'set' : key), activeDot: set ? false : { r: 4, fill: color, stroke: 'var(--card)', strokeWidth: 2 }, dot: false });
    };
    const margin = { top: 8, right: RIGHT, bottom: 8, left: 0 }, low = { top: 0, right: RIGHT, bottom: 0, left: 0 };
    const pad = narrow ? { left: 6, right: 6 } : { left: 12, right: 12 };   // room for half a bar at both ends
    const nowLine = h(R.ReferenceLine, { x: last, stroke: 'var(--t3)', strokeOpacity: 0.5 });
    const cursor = { stroke: 'var(--t3)', strokeWidth: 1 };
    const toggle = function (k) {
      setHidden(function (p) { const q = new Set(p); if (!q.delete(k)) q.add(k); return q; });
    };
    const sample = { geosil: { borderTop: '2px solid ' + GEO, height: 0 }, cimsil1: { borderTop: '2px solid ' + CIM, height: 0 },
      set: { borderTop: '2px dashed ' + CIM, height: 0, opacity: 0.7 }, heat: { background: 'var(--bar)', width: 8, borderRadius: 2 } };

    return h('div', null,
      h('div', { className: 'air-chips', role: 'group', 'aria-label': '그래프 항목' }, SERIES.map(function (x) {
        return h('button', { key: x[0], type: 'button', className: 'air-chip', 'aria-pressed': hidden.has(x[0]) ? 'false' : 'true', onClick: function () { toggle(x[0]); } },
          h('span', { className: 'air-sample', style: hidden.has(x[0]) ? Object.assign({}, sample[x[0]], { opacity: 0.35 }) : sample[x[0]] }), x[1]);
      })),
      // z-index keeps the tooltip of the upper chart above the heating bars
      h('div', { style: { position: 'relative', zIndex: 1 } }, h(R.ResponsiveContainer, { width: '100%', height: narrow ? 156 : 316 },
        h(R.ComposedChart, { data: rows, syncId: 'home-temp', margin: margin, accessibilityLayer: true },
          h(R.CartesianGrid, { vertical: false, stroke: 'var(--hair)' }),
          h(R.XAxis, { dataKey: 'i', scale: 'point', padding: pad, hide: true }),
          h(R.YAxis, { width: LEFT, domain: [lo, lo + step * 3], ticks: [0, 1, 2, 3].map(function (k) { return lo + k * step; }), interval: 0,
            tickFormatter: function (v) { return v + '°'; }, tick: { fontSize: 12, fill: 'var(--t3)' }, axisLine: false, tickLine: false }),
          nowLine,
          line('geosil_set', GEO, true), line('cimsil1_set', CIM, true), line('cimsil1', CIM), line('geosil', GEO),
          h(R.Tooltip, { content: h(TempTip, { labels: ch.labels, hidden: hidden }), cursor: cursor, position: narrow ? { y: -96 } : undefined, isAnimationActive: false, allowEscapeViewBox: { y: true }, wrapperStyle: { outline: 'none' } })))),
      h(R.ResponsiveContainer, { width: '100%', height: narrow ? 64 : 84 },
        h(R.ComposedChart, { data: rows, syncId: 'home-temp', margin: low, accessibilityLayer: false },
          h(R.XAxis, { dataKey: 'i', scale: 'point', padding: pad, ticks: ticks, interval: 0, tick: tick, tickLine: false, height: 24, axisLine: { stroke: 'var(--hair)' } }),
          h(R.YAxis, { width: LEFT, domain: [0, Math.max(0.5, maxOf(ch.heat_kwh))], tick: false, axisLine: false, tickLine: false }),
          nowLine,
          h(R.Bar, { dataKey: 'heat', fill: 'var(--bar)', radius: [2, 2, 0, 0], barSize: narrow ? 6 : 16, isAnimationActive: false, hide: hidden.has('heat') }),
          h(R.Tooltip, { content: function () { return null; }, cursor: cursor, isAnimationActive: false }))));
  }

  function MiniTip(props) {
    const p = props.active && props.payload && props.payload[0];
    if (!p) return null;
    const r = p.payload;
    return card(span(props.labels, r.i), tipRow('v', r.i === props.labels.length - 1 ? GEO : 'var(--t3)', '전기', num(r.v) ? r.v.toFixed(2) + ' kWh' : null));
  }

  function MiniChart() {
    const d = useDash();
    if (!d) return null;
    const labels = d.chart.labels, last = labels.length - 1;
    const rows = d.energy.hourly_electric.map(function (v, i) { return { i: i, v: v }; });
    const top = rows.reduce(function (a, r) { return num(r.v) && r.v > (a ? a.v : 0) ? r : a; }, null);
    return h('div', null,
      h(R.ResponsiveContainer, { width: '100%', height: 64 },
        h(R.BarChart, { data: rows, margin: { top: 0, right: 0, bottom: 0, left: 0 }, barCategoryGap: '15%', accessibilityLayer: true },
          h(R.XAxis, { dataKey: 'i', hide: true }),
          h(R.YAxis, { hide: true, domain: [0, Math.max(0.1, maxOf(d.energy.hourly_electric))] }),
          h(R.Tooltip, { content: h(MiniTip, { labels: labels }), cursor: { fill: 'var(--hair)' }, position: { y: -64 }, isAnimationActive: false, allowEscapeViewBox: { y: true }, wrapperStyle: { outline: 'none', zIndex: 2 } }),
          h(R.Bar, { dataKey: 'v', radius: [2, 2, 0, 0], isAnimationActive: false },
            rows.map(function (r) { return h(R.Cell, { key: r.i, fill: r.i === last ? GEO : 'var(--bar)' }); })))),
      h('div', { className: 'cap' }, '시간별 전기 사용 · 최근 24시간' + (top ? ' · 최고 ' + span(labels, top.i) + ' ' + top.v.toFixed(2) + ' kWh' : '')));
  }

  ReactDOM.createRoot(tempEl).render(h(TempChart));
  ReactDOM.createRoot(miniEl).render(h(MiniChart));
})();
