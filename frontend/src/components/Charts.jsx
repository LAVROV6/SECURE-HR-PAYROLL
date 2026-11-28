import { useState } from 'react'
import { Table, fmtMoney } from './ui.jsx'

// Plain-SVG charts. Colours come from the validated --c1..--c3 theme tokens (light/dark),
// every chart has a legend (>= 2 series), a hover tooltip per mark, and a table view.

const niceMax = (v) => {
  if (v <= 0) return 1
  const p = 10 ** Math.floor(Math.log10(v))
  return [1, 2, 2.5, 5, 10].map((m) => m * p).find((m) => m >= v)
}
const short = (v) => (v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(v >= 1e4 ? 0 : 1)}k` : String(Math.round(v)))

function useTip() {
  const [tip, setTip] = useState(null)
  const show = (e, lines) => setTip({ x: e.clientX + 12, y: e.clientY + 12, lines })
  const el = tip && (
    <div className="tip" style={{ left: Math.min(tip.x, window.innerWidth - 220), top: tip.y }}>
      {tip.lines.map((l, i) => <div key={i}>{l}</div>)}
    </div>
  )
  return [el, show, () => setTip(null)]
}

function Legend({ series }) {
  return <div className="legend">{series.map((s) => <span key={s.key}><i style={{ background: s.color }} />{s.label}</span>)}</div>
}

function ChartFrame({ title, children, table, actions }) {
  const [asTable, setAsTable] = useState(false)
  return (
    <section className="card">
      <div className="card-head">
        <h3>{title}</h3>
        <div>{actions}<button className="small ghost" onClick={() => setAsTable(!asTable)}>{asTable ? 'Show chart' : 'Show table'}</button></div>
      </div>
      {asTable ? table : children}
    </section>
  )
}

/** Vertical stacked bars. rows: [{label, ...values}], series: [{key, label, color}] */
export function StackedBars({ title, rows, series, total = (r) => series.reduce((a, s) => a + Number(r[s.key] || 0), 0), actions }) {
  const [tipEl, show, hide] = useTip()
  const W = 720, H = 260, L = 48, B = 26, T = 10
  const max = niceMax(Math.max(0, ...rows.map(total)))
  const bw = Math.min(34, ((W - L) / rows.length) * 0.6)
  const x = (i) => L + ((W - L) / rows.length) * (i + 0.5)
  const y = (v) => T + (H - T - B) * (1 - v / max)
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * max)
  const table = <Table rows={rows.map((r, i) => ({ ...r, id: i }))} columns={[{ key: 'label', label: 'Period' },
    ...series.map((s) => ({ label: s.label, num: true, render: (r) => fmtMoney(r[s.key]) })),
    { label: 'Total', num: true, render: (r) => fmtMoney(total(r)) }]} />
  return (
    <ChartFrame title={title} table={table} actions={actions}>
      <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title} onMouseLeave={hide}>
        {ticks.map((t) => <g key={t}><line className="grid-line" x1={L} x2={W} y1={y(t)} y2={y(t)} /><text x={L - 6} y={y(t) + 4} textAnchor="end">{short(t)}</text></g>)}
        {rows.map((r, i) => {
          let acc = 0
          const segs = series.map((s) => { const v = Number(r[s.key] || 0); const seg = { s, v, y0: acc, y1: acc + v }; acc += v; return seg }).filter((g) => g.v > 0)
          return (
            <g key={r.label} onMouseMove={(e) => show(e, [r.label, ...series.map((s) => `${s.label}: ${fmtMoney(r[s.key])}`), `Total: ${fmtMoney(total(r))}`])}>
              <rect x={x(i) - ((W - L) / rows.length) / 2} y={T} width={(W - L) / rows.length} height={H - T - B} fill="transparent" />
              {segs.map((g, k) => {
                const top = k === segs.length - 1
                const h = Math.max(0, y(g.y0) - y(g.y1) - (k > 0 ? 2 : 0))
                return top
                  ? <path key={g.s.key} fill={g.s.color} d={`M${x(i) - bw / 2},${y(g.y0) - (k > 0 ? 2 : 0)} v${-Math.max(0, h - 4)} q0,-4 4,-4 h${bw - 8} q4,0 4,4 v${Math.max(0, h - 4)} z`} />
                  : <rect key={g.s.key} x={x(i) - bw / 2} y={y(g.y1)} width={bw} height={h} fill={g.s.color} />
              })}
              <text x={x(i)} y={H - 8} textAnchor="middle">{r.label}</text>
            </g>
          )
        })}
        <line className="axis" x1={L} x2={W} y1={y(0)} y2={y(0)} />
      </svg>
      <Legend series={series} />
      {tipEl}
    </ChartFrame>
  )
}

/** Horizontal bars, one series, sorted by value. rows: [{label, value}] */
export function HBars({ title, rows, color = 'var(--c1)', valueLabel = 'Value', actions }) {
  const [tipEl, show, hide] = useTip()
  const max = niceMax(Math.max(0, ...rows.map((r) => Number(r.value))))
  const rowH = 30, L = 150, W = 720, R = 80
  const H = rows.length * rowH + 10
  const table = <Table rows={rows.map((r, i) => ({ ...r, id: i }))} columns={[{ key: 'label', label: 'Department' }, { label: valueLabel, num: true, render: (r) => fmtMoney(r.value) }]} />
  return (
    <ChartFrame title={title} table={table} actions={actions}>
      {rows.length === 0 ? <p className="muted">No approved payroll in this period.</p> : (
        <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title} onMouseLeave={hide}>
          {rows.map((r, i) => {
            const w = ((W - L - R) * Number(r.value)) / max
            return (
              <g key={r.label} onMouseMove={(e) => show(e, [r.label, `${valueLabel}: ${fmtMoney(r.value)}`])}>
                <rect x={0} y={i * rowH} width={W} height={rowH} fill="transparent" />
                <text x={L - 8} y={i * rowH + 19} textAnchor="end">{r.label.length > 22 ? `${r.label.slice(0, 21)}…` : r.label}</text>
                {w > 0 && <path fill={color} d={`M${L},${i * rowH + 7} h${Math.max(0, w - 4)} q4,0 4,4 v8 q0,4 -4,4 h${-Math.max(0, w - 4)} z`} />}
                <text x={L + w + 6} y={i * rowH + 19}>{fmtMoney(r.value)}</text>
              </g>
            )
          })}
        </svg>
      )}
      {tipEl}
    </ChartFrame>
  )
}
