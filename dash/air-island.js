/* Phase 10 air quality island: React 18 UMD + Recharts 2.15 UMD, no build step, no JSX. */
(function () {
  'use strict';
  var el = document.getElementById('air-island');
  if (!el) return;
  if (!(window.React && window.ReactDOM && window.Recharts && window.PropTypes)) {
    el.innerHTML = '<span class="dot bad"></span>차트를 불러오지 못함';
    return;
  }

  const h = React.createElement, R = Recharts;
  const useState = React.useState, useEffect = React.useEffect, useRef = React.useRef, useCallback = React.useCallback, useMemo = React.useMemo;
  const RANGES = [6, 24, 72];
  const SERIES = [['co2', 'CO2'], ['pm_living', '거실'], ['pm_bedroom', '침실'], ['vent', '환기'], ['purifier', '청정기']];
  const VENT_LABEL = { 0: '꺼짐', 1: '1단', 2: '2단', 3: '3단' };
  const PUR_LABEL = { off: '꺼짐', auto: '자동', low: '약', mid: '중', high: '강', power: '터보' };
  const VENT_OP = { 1: 0.30, 2: 0.60, 3: 1.0 };
  const PUR_OP = { auto: 0.20, low: 0.20, mid: 0.40, high: 0.65, power: 1.0 };
  const CO2_REF = [[800, '환기 1단 800'], [1000, '환기 2단 1000'], [1500, '환기 3단 1500']];
  const PM_REF = [15, 35, 75];
  const LEFT = 40, RIGHT = 8;
  const PUR_COLOR = 'var(--s-pm-bedroom)';
  const STATUS = ['좋음', '보통', '나쁨', '매우 나쁨'];
  const co2Level = function (v) { return v < 800 ? 0 : v < 1000 ? 1 : v < 1500 ? 2 : 3; };
  const pmLevel = function (v) { return v <= 15 ? 0 : v <= 35 ? 1 : v <= 75 ? 2 : 3; };
  const RANGE_LABEL = { 6: '6시간', 24: '24시간', 72: '3일' };
  function StatDot(props) {
    const l = props.level;
    return h('span', { className: 'dot' + (l === 2 ? ' on' : l === 3 ? ' bad' : ''), style: l === 0 ? { background: 'var(--pos)', opacity: 1 } : l === 1 ? { opacity: 1 } : null });
  }
  function lastVal(rows, key) { const i = lastIndex(rows, key); return i < 0 ? null : rows[i][key]; }
  function lastState(rows, key) {
    for (let i = rows.length - 1; i >= 0; i--) if (rows[i][key] != null) return rows[i][key];
    return null;
  }

  const kst = new Intl.DateTimeFormat('ko-KR', { timeZone: 'Asia/Seoul', month: '2-digit', day: '2-digit', weekday: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
  function parts(ms) {
    const o = {};
    kst.formatToParts(new Date(ms)).forEach(function (p) { o[p.type] = p.value; });
    return o;
  }
  function headText(ms) { const p = parts(ms); return p.month + '-' + p.day + '(' + p.weekday + ') ' + p.hour + ':' + p.minute; }
  const num = function (v) { return typeof v === 'number' && isFinite(v); };
  const fmt = function (v) { return Number(v).toLocaleString('ko-KR'); };

  function useWidth(ref) {
    const s = useState(0), w = s[0], setW = s[1];
    useEffect(function () {
      const node = ref.current;
      if (!node) return undefined;
      setW(node.clientWidth);
      if (!window.ResizeObserver) return undefined;
      const ro = new ResizeObserver(function (es) { setW(Math.round(es[0].contentRect.width)); });
      ro.observe(node);
      return function () { ro.disconnect(); };
    }, []);
    return w;
  }

  function buildRows(d) {
    const n = d.labels.length, step = d.step_min * 60000, endMs = Date.parse(d.end);
    const rows = [];
    for (let i = 0; i < n; i++) {
      const t = isFinite(endMs) ? endMs - (n - i) * step : NaN;
      const p = isFinite(t) ? parts(t) : null;
      rows.push({ i: i, label: d.labels[i], t: t, date: p ? p.month + '-' + p.day : '', co2: d.co2[i], pm_living: d.pm_living[i], pm_bedroom: d.pm_bedroom[i], vent: d.vent[i], purifier: d.purifier[i] });
    }
    return rows;
  }

  function summary(d, rows) {
    const out = ['최근 ' + d.hours + '시간'];
    const c = rows.map(function (r) { return r.co2; }).filter(num);
    if (c.length) out.push('CO2 최고 ' + fmt(Math.max.apply(null, c)) + ' ppm');
    const l = rows.map(function (r) { return r.pm_living; }).filter(num);
    if (l.length) out.push('PM2.5 거실 최고 ' + fmt(Math.max.apply(null, l)));
    const v = rows.map(function (r) { return r.vent; });
    if (v.some(function (x) { return x != null; })) {
      let runs = 0, prev = 0;
      v.forEach(function (x) { const on = x > 0; if (on && !(prev > 0)) runs++; prev = on ? 1 : 0; });
      out.push('환기 ' + runs + '회 가동');
    }
    const p = rows.map(function (r) { return r.purifier; });
    if (p.some(function (x) { return x != null; })) {
      const min = p.filter(function (x) { return x != null && x !== 'off'; }).length * d.step_min;
      out.push('청정기 가동 ' + Math.floor(min / 60) + '시간 ' + (min % 60) + '분');
    }
    return out.join(' · ');
  }

  // ---- bands (plain SVG, same left 40 / right 8 padding as the chart panels) ----
  function runsOf(values, ok) {
    const runs = [];
    let i = 0;
    while (i < values.length) {
      const v = values[i];
      if (!ok(v)) { i++; continue; }
      let j = i;
      while (j + 1 < values.length && values[j + 1] === v) j++;
      runs.push([i, j, v]);
      i = j + 1;
    }
    return runs;
  }

  function Band(props) {
    const ref = useRef(null), cw = useWidth(ref);
    const W = Math.max(0, cw - LEFT - RIGHT), n = props.values.length;
    const pos = function (i) { return n > 1 ? i * W / (n - 1) : 0; };
    const half = n > 1 ? W / (n - 1) / 2 : 0;
    const kids = [h('rect', { key: 'track', x: 0, y: 3, width: W, height: 10, rx: 2, fill: 'var(--raised)' })];
    if (!props.hidden) {
      const isVent = props.kind === 'vent';
      const runs = runsOf(props.values, isVent ? function (v) { return v > 0; } : function (v) { return v != null && v !== 'off'; });
      runs.forEach(function (r) {
        const x0 = Math.max(0, pos(r[0]) - half) + 1, x1 = Math.min(W, pos(r[1]) + half) - 1;
        const op = isVent ? VENT_OP[r[2]] : PUR_OP[r[2]];
        const w = Math.max(1, x1 - x0);
        kids.push(h('rect', { key: 'r' + r[0], x: x0, y: 3, width: w, height: 10, rx: 2, fill: isVent ? 'var(--accent)' : PUR_COLOR, fillOpacity: op }));
        if (!isVent && r[2] === 'auto') kids.push(h('rect', { key: 'a' + r[0], x: x0, y: 3, width: w, height: 1, fill: 'var(--t2)' }));
      });
      if (!runs.length && props.values.some(function (v) { return v != null; })) kids.push(h('text', { key: 'none', x: 8, y: 12, className: 'air-axis' }, '가동 없음'));
    }
    if (props.cur != null && W > 0) kids.push(h('line', { key: 'cur', x1: pos(props.cur), x2: pos(props.cur), y1: 0, y2: 16, stroke: 'var(--bar)', strokeWidth: 1 }));
    if (W > 0 && n > 0) {
      const bw = n > 1 ? W / (n - 1) : W;
      for (let i = 0; i < n; i++) kids.push(h('rect', { key: 'h' + i, x: pos(i) - bw / 2, y: 0, width: bw, height: 16, fill: 'transparent', onPointerEnter: function () { props.onCur(i); }, onPointerLeave: function () { props.onCur(null); } }));
    }
    return h('div', { className: 'air-band', 'ref': ref },
      h('span', { className: 'air-bandlabel', 'aria-hidden': 'true' }, props.title),
      h('svg', { className: 'air-bandsvg', width: W, height: 16, 'aria-hidden': 'true', style: { marginRight: RIGHT, flex: 'none' } }, kids));
  }

  function Axis(props) {
    const ref = useRef(null), cw = useWidth(ref);
    const W = Math.max(0, cw - LEFT - RIGHT), rows = props.rows, n = rows.length;
    const stepH = props.narrow ? (props.hours === 6 ? 2 : props.hours === 24 ? 8 : 24) : (props.hours === 6 ? 1 : props.hours === 24 ? 4 : 12);
    const ticks = [];
    let lastDate = null;
    rows.forEach(function (r, i) {
      const hh = parseInt(r.label.slice(0, 2), 10), mm = r.label.slice(3, 5);
      if (mm !== '00' || hh % stepH !== 0) return;
      const x = n > 1 ? i * W / (n - 1) : 0;
      let text = r.label;
      if (props.hours === 72 && (hh === 0 || lastDate === null)) text = r.date + ' ' + r.label;
      lastDate = r.date;
      const anchor = x < 24 ? 'start' : x > W - 24 ? 'end' : 'middle';
      ticks.push(h('text', { key: i, x: x, y: 12, textAnchor: anchor, className: 'air-axis' }, text));
    });
    return h('div', { 'ref': ref, 'aria-hidden': 'true', style: { display: 'flex', height: 16 } },
      h('span', { style: { width: LEFT, flex: 'none' } }),
      h('svg', { width: W, height: 16, style: { marginRight: RIGHT, flex: 'none', overflow: 'visible' } }, ticks));
  }

  // ---- chart panels (memoised so the crosshair does not re-render Recharts) ----
  function Probe(props) {
    const active = props.active, label = props.label, cb = props.onActive;
    useEffect(function () { if (active && label != null) cb(label); }, [active, label]);
    return null;
  }

  function lastIndex(rows, key) {
    for (let i = rows.length - 1; i >= 0; i--) if (num(rows[i][key])) return i;
    return -1;
  }

  function endLabel(idx, text, dy) {
    return function (p) {
      if (p.index !== idx || !num(p.y)) return null;
      return h('text', { key: 'e' + text, x: p.x - 4, y: p.y + dy, textAnchor: 'end', className: 'air-endlabel' }, text);
    };
  }

  function refLine(value, text, k, narrow) {
    return h(R.ReferenceLine, { key: k, y: value, stroke: 'var(--bar)', strokeDasharray: '2 4', ifOverflow: 'hidden',
      label: { value: narrow || !text ? String(value) : text, position: 'insideTopLeft', fill: 'var(--t3)', fontSize: 12 } });
  }
  function zone(y1, y2, k) {
    return h(R.ReferenceArea, { key: k, y1: y1, y2: y2, fill: 'var(--hair)', stroke: 'none', ifOverflow: 'hidden' });
  }
  function maxOf(rows, keys) {
    let m = 0;
    rows.forEach(function (r) { keys.forEach(function (k) { if (num(r[k]) && r[k] > m) m = r[k]; }); });
    return m;
  }
  const PANEL_H = 160, PANEL_H_NARROW = 184;

  function chartBase(props, series, max, refs) {
    const phone = props.narrow;
    return h(R.ResponsiveContainer, { width: '100%', height: phone ? PANEL_H_NARROW : PANEL_H },
      h(R.LineChart, { data: props.rows, syncId: 'air', accessibilityLayer: true, margin: { top: 8, right: RIGHT, bottom: 8, left: 0 } },
        h(R.CartesianGrid, { vertical: false, stroke: 'var(--hair)' }),
        h(R.XAxis, { dataKey: 'i', hide: true }),
        h(R.YAxis, { width: LEFT, tick: { fontSize: 12, fill: 'var(--t3)' }, axisLine: false, tickLine: false, ticks: [0, max / 2, max], interval: 0, domain: [0, max], allowDecimals: false }),
        refs,
        h(R.Tooltip, { content: h(Probe, { onActive: props.onActive }), cursor: { stroke: 'var(--bar)', strokeWidth: 1 }, isAnimationActive: false }),
        series));
  }

  const PanelA = React.memo(function PanelA(props) {
    const hide = props.hidden.has('co2');
    const max = Math.max(1600, Math.ceil(maxOf(props.rows, ['co2']) / 100) * 100);
    const refs = [zone(1000, max, 'z')].concat(CO2_REF.map(function (r) { return refLine(r[0], r[1], 'r' + r[0], props.narrow); }));
    const line = h(R.Line, { key: 'co2', type: 'linear', dataKey: 'co2', stroke: 'var(--accent)', strokeWidth: 2, dot: false, activeDot: { r: 3, fill: 'var(--accent)', stroke: 'none' }, connectNulls: false, isAnimationActive: false, hide: hide });
    return h('div', { className: 'air-panel' }, chartBase(props, line,
      max, refs),
      hide ? h('div', { className: 'air-empty' }, '선택된 항목 없음') : null);
  });

  const PanelB = React.memo(function PanelB(props) {
    const hl = props.hidden.has('pm_living'), hb = props.hidden.has('pm_bedroom');
    const li = lastIndex(props.rows, 'pm_living'), bi = lastIndex(props.rows, 'pm_bedroom');
    const max = Math.max(80, Math.ceil(maxOf(props.rows, ['pm_living', 'pm_bedroom']) / 10) * 10);
    const refs = [zone(35, max, 'z')].concat(PM_REF.map(function (v) { return refLine(v, null, 'r' + v, props.narrow); }));
    // keep the two end labels at least 14px apart (approximate pixel scale of the plot)
    const ph = (props.narrow ? PANEL_H_NARROW : PANEL_H) - 16;
    const lv = li >= 0 ? props.rows[li].pm_living : null, bv = bi >= 0 ? props.rows[bi].pm_bedroom : null;
    let ldy = -6, bdy = -6;
    if (lv != null && bv != null && Math.abs(lv - bv) * ph / max < 14) {
      if (lv >= bv) bdy = 14; else ldy = 14;
    }
    const series = [
      h(R.Line, { key: 'pl', type: 'linear', dataKey: 'pm_living', stroke: 'var(--s-pm-living)', strokeWidth: 2, dot: false, activeDot: { r: 3, fill: 'var(--s-pm-living)', stroke: 'none' }, connectNulls: false, isAnimationActive: false, hide: hl, label: endLabel(li, '거실', ldy) }),
      h(R.Line, { key: 'pb', type: 'linear', dataKey: 'pm_bedroom', stroke: 'var(--s-pm-bedroom)', strokeWidth: 2, strokeDasharray: '4 3', dot: false, activeDot: { r: 3, fill: 'var(--s-pm-bedroom)', stroke: 'none' }, connectNulls: false, isAnimationActive: false, hide: hb, label: endLabel(bi, '침실', bdy) })
    ];
    return h('div', { className: 'air-panel' }, chartBase(props, series, max, refs),
      hl && hb ? h('div', { className: 'air-empty' }, '선택된 항목 없음') : null);
  });

  // ---- tooltip card, driven by the shared crosshair index ----
  function TipCard(props) {
    const r = props.row, hid = props.hidden;
    const rowsOut = [];
    const line = function (key, color, text, missing) {
      rowsOut.push(h('div', { key: key }, h('span', { className: 'dot', style: { background: color, opacity: 1 } }),
        missing ? h('span', { className: 'air-nodata' }, text + ' 데이터 없음') : h('span', null, text)));
    };
    if (!hid.has('co2')) line('co2', 'var(--accent)', 'CO2' + (num(r.co2) ? ' ' + fmt(r.co2) + ' ppm' : ''), !num(r.co2));
    if (!hid.has('pm_living')) line('pl', 'var(--s-pm-living)', 'PM2.5 거실' + (num(r.pm_living) ? ' ' + fmt(r.pm_living) + ' µg/m³' : ''), !num(r.pm_living));
    if (!hid.has('pm_bedroom')) line('pb', 'var(--s-pm-bedroom)', 'PM2.5 침실' + (num(r.pm_bedroom) ? ' ' + fmt(r.pm_bedroom) + ' µg/m³' : ''), !num(r.pm_bedroom));
    if (!hid.has('vent')) line('vent', 'var(--accent)', '환기 ' + (r.vent == null ? '' : VENT_LABEL[r.vent]), r.vent == null);
    if (!hid.has('purifier')) line('pur', PUR_COLOR, '청정기 ' + (r.purifier == null ? '' : PUR_LABEL[r.purifier]), r.purifier == null);
    const tipW = 196, p = props.ptr;
    if (!p) return null;
    const H = p.h, W = p.w;
    const tipH = 36 + rowsOut.length * 22;
    const x = p ? p.x : 0, y = p ? p.y : 0;
    let left = x + 12 + tipW > W ? x - 12 - tipW : x + 12;
    left = Math.min(Math.max(LEFT + 4, left), Math.max(0, W - tipW));
    let top = y + 12 + tipH > H ? y - 12 - tipH : y + 12;
    top = Math.min(Math.max(0, top), Math.max(0, H - tipH));
    return h('div', { className: 'air-tip', style: { left: left, top: top, width: tipW } },
      h('b', null, isFinite(r.t) ? headText(r.t) : r.label), rowsOut);
  }

  function Sample(props) {
    const k = props.k;
    if (k === 'co2') return h('span', { className: 'air-sample', style: { borderTop: '2px solid var(--accent)', height: 0 } });
    if (k === 'pm_living') return h('span', { className: 'air-sample', style: { borderTop: '2px solid var(--s-pm-living)', height: 0 } });
    if (k === 'pm_bedroom') return h('span', { className: 'air-sample', style: { borderTop: '2px dashed var(--s-pm-bedroom)', height: 0 } });
    const col = k === 'vent' ? 'var(--accent)' : PUR_COLOR, ops = k === 'vent' ? [0.30, 0.60, 1] : [0.20, 0.40, 0.65];
    return h('span', { className: 'air-sample', style: { display: 'inline-flex', gap: 1 } },
      ops.map(function (o, i) { return h('i', { key: i, style: { flex: 1, background: col, opacity: o, borderRadius: 2 } }); }));
  }

  function DataTable(props) {
    let rows = props.rows;
    if (props.hours === 72) rows = rows.filter(function (r) { return r.label.slice(3, 5) === '00'; });
    rows = rows.slice(-50).reverse();
    const cell = function (v, f) { return v == null ? '—' : f(v); };
    return h('div', { className: 'air-tablewrap' }, h('table', { className: 'air-table' },
      h('thead', null, h('tr', null, ['시각', 'CO2', '거실', '침실', '환기', '청정기'].map(function (t) { return h('th', { key: t, scope: 'col' }, t); }))),
      h('tbody', null, rows.map(function (r) {
        return h('tr', { key: r.i }, h('td', null, isFinite(r.t) ? headText(r.t) : r.label),
          h('td', null, cell(r.co2, fmt)), h('td', null, cell(r.pm_living, fmt)), h('td', null, cell(r.pm_bedroom, fmt)),
          h('td', null, cell(r.vent, function (v) { return VENT_LABEL[v]; })), h('td', null, cell(r.purifier, function (v) { return PUR_LABEL[v]; })));
      }))));
  }

  function App() {
    const s1 = useState(24), range = s1[0], setRange = s1[1];
    const s2 = useState(null), data = s2[0], setData = s2[1];
    const s3 = useState(true), loading = s3[0], setLoading = s3[1];
    const s4 = useState(false), error = s4[0], setError = s4[1];
    const s5 = useState(function () { return new Set(); }), hidden = s5[0], setHidden = s5[1];
    const s6 = useState(null), cur = s6[0], setCur = s6[1];
    const s7 = useState(window.innerWidth < 700), narrow = s7[0], setNarrow = s7[1];
    const s8 = useState(null), ptr = s8[0], setPtr = s8[1];
    const prev = useRef(''), seq = useRef(0), wrapRef = useRef(null), first = useRef(true);
    const wrapW = useWidth(wrapRef);

    useEffect(function () {
      const on = function () { setNarrow(window.innerWidth < 700); };
      window.addEventListener('resize', on);
      return function () { window.removeEventListener('resize', on); };
    }, []);

    const load = useCallback(function (hours) {
      const id = ++seq.current;
      return fetch('/api/air_chart?hours=' + hours, { cache: 'no-store' })
        .then(function (r) { if (!r.ok) throw new Error('http'); return r.text(); })
        .then(function (text) {
          if (id !== seq.current) return;
          setError(false); setLoading(false);
          if (text === prev.current) return;
          prev.current = text;
          setData(JSON.parse(text));
        })
        .catch(function () { if (id === seq.current) { setError(true); setLoading(false); } });
    }, []);

    useEffect(function () {
      prev.current = ''; setLoading(true); setCur(null);
      load(range);
      const t = setInterval(function () { load(range); }, 60000);
      return function () { clearInterval(t); };
    }, [range]);

    const rows = useMemo(function () { return data && data.labels ? buildRows(data) : null; }, [data]);
    const hasAny = rows && rows.some(function (r) { return num(r.co2) || num(r.pm_living) || num(r.pm_bedroom) || r.vent != null || r.purifier != null; });
    const sum = rows && hasAny ? summary(data, rows) : '';

    const toggle = function (k) {
      setHidden(function (p) { const q = new Set(p); if (q.has(k)) q.delete(k); else q.add(k); return q; });
    };
    const onTabKey = function (e) {
      const i = RANGES.indexOf(range);
      let ni = -1;
      if (e.key === 'ArrowRight') ni = (i + 1) % 3;
      else if (e.key === 'ArrowLeft') ni = (i + 2) % 3;
      if (ni < 0) return;
      e.preventDefault();
      setRange(RANGES[ni]);
      const btns = e.currentTarget.querySelectorAll('button');
      if (btns[ni]) btns[ni].focus();
    };

    const header = h('div', { className: 'air-hd' },
      h('h2', null, '공기질과 기기 가동'),
      h('div', { className: 'air-tabs', role: 'tablist', 'aria-label': '기간', onKeyDown: onTabKey },
        RANGES.map(function (r) {
          const sel = r === range;
          return h('button', { key: r, type: 'button', role: 'tab', 'aria-selected': sel ? 'true' : 'false', tabIndex: sel ? 0 : -1, onClick: function () { setRange(r); },
            onKeyDown: function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setRange(r); } } }, RANGE_LABEL[r]);
        })));

    if (!rows || !hasAny) {
      const msg = rows
        ? h('div', null, h('b', { style: { fontWeight: 600 } }, '기록이 아직 없음'), h('div', { style: { color: 'var(--t2)' } }, '이 기간에 저장된 공기질 값이 없습니다 센서 연결을 확인하세요'))
        : loading ? null
          : h('div', { className: 'air-err' }, h('span', { className: 'dot bad' }), '공기질 기록을 불러오지 못했습니다 잠시 뒤 다시 시도하세요 ',
            h('button', { type: 'button', className: 'air-retry', onClick: function () { load(range); } }, '다시 시도'));
      return h('div', null, header, msg);
    }

    const n = rows.length;
    const chips = h('div', { className: 'air-chips' }, SERIES.map(function (s) {
      const on = !hidden.has(s[0]);
      return h('button', { key: s[0], type: 'button', className: 'air-chip', 'aria-pressed': on ? 'true' : 'false', onClick: function () { toggle(s[0]); } },
        h(Sample, { k: s[0] }), s[1]);
    }));
    const common = { rows: rows, hidden: hidden, narrow: narrow, onActive: setCur };
    const curRow = cur != null && rows[cur] ? rows[cur] : null;
    const onMove = function (e) {
      const b = e.currentTarget.getBoundingClientRect();
      const px = e.clientX - b.left;
      setPtr({ x: px, y: e.clientY - b.top, w: b.width, h: b.height });
      if (px < LEFT) setCur(null);
      else if (n > 1) {
        const pw = Math.max(1, b.width - LEFT - RIGHT);
        setCur(Math.min(n - 1, Math.max(0, Math.round((px - LEFT) / pw * (n - 1)))));
      }
    };

    const cv = lastVal(rows, 'co2'), lv = lastVal(rows, 'pm_living'), bv = lastVal(rows, 'pm_bedroom');
    const stat = function (label, v, unit, lvl) {
      return h('div', { className: 'air-kpi', key: label },
        h('div', { className: 'air-kpilabel' }, label),
        h('div', null, h('span', { className: 'air-kpinum' }, v == null ? '—' : fmt(v)), v == null ? null : h('span', { className: 'air-kpiunit' }, ' ' + unit)),
        v == null ? null : h('div', { className: 'air-kpist' }, h(StatDot, { level: lvl }), STATUS[lvl]));
    };
    const kpis = h('div', { className: 'air-kpis' },
      stat('CO2', cv, 'ppm', cv == null ? 0 : co2Level(cv)),
      stat('PM2.5 거실', lv, 'µg/m³', lv == null ? 0 : pmLevel(lv)),
      stat('PM2.5 침실', bv, 'µg/m³', bv == null ? 0 : pmLevel(bv)));
    const adv = [];
    if (cv != null) adv.push('CO2 ' + STATUS[co2Level(cv)]);
    if (lv != null && pmLevel(lv) > 0) adv.push('PM2.5 거실 ' + STATUS[pmLevel(lv)]);
    if (bv != null && pmLevel(bv) > 0) adv.push('PM2.5 침실 ' + STATUS[pmLevel(bv)]);
    const vs = lastState(rows, 'vent'), ps = lastState(rows, 'purifier');
    if (vs != null) adv.push('환기 ' + VENT_LABEL[vs]);
    if (ps != null) adv.push('청정기 ' + PUR_LABEL[ps]);

    return h('div', null, header, kpis, adv.length ? h('div', { className: 'air-advice' }, adv.join(' · ')) : null, chips,
      h('div', { className: 'air-fade' + (loading ? ' air-loading' : ''), role: 'group', 'aria-label': sum },
        h('div', { className: 'air-wrap', 'ref': wrapRef, onPointerMove: onMove, onPointerLeave: function () { setCur(null); } },
          h('div', { className: 'air-title', style: { fontSize: 12, color: 'var(--t3)' } }, 'CO2 (ppm)'),
          h(PanelA, common),
          h(Band, { kind: 'vent', title: '환기', values: rows.map(function (r) { return r.vent; }), hidden: hidden.has('vent'), cur: cur, onCur: setCur }),
          h('div', { className: 'air-title', style: { fontSize: 12, color: 'var(--t3)' } }, 'PM2.5 (µg/m³)'),
          h(PanelB, common),
          h(Band, { kind: 'purifier', title: '청정기', values: rows.map(function (r) { return r.purifier; }), hidden: hidden.has('purifier'), cur: cur, onCur: setCur }),
          h(Axis, { rows: rows, hours: data.hours, narrow: narrow }),
          curRow ? h(TipCard, { row: curRow, hidden: hidden, ptr: ptr }) : null),
        h('div', { className: 'air-sum' }, sum)),
      error ? h('div', { className: 'air-err' }, h('span', { className: 'dot bad' }), '불러오지 못함 · ',
        h('button', { type: 'button', className: 'air-retry', onClick: function () { load(range); } }, '다시 시도')) : null,
      h('details', null, h('summary', null, '표로 보기'), h(DataTable, { rows: rows, hours: data.hours })));
  }

  ReactDOM.createRoot(el).render(h(App));
})();
