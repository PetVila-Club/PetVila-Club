/**
 * Gráficos do painel em SVG puro (sem biblioteca). Um eixo só, linhas finas, legenda sempre presente com 2+ séries,
 * tooltip com todas as séries na posição do cursor. Cores por entidade (box/origem), nunca pela posição.
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';

export interface Series { key: string; name: string; color: string; values: number[] }

/** Cores fixas por entidade. Ordem validada para daltonismo (3 primeiras passam todos os pares). */
export const SERIES_COLORS = ['var(--s1)', 'var(--s2)', 'var(--s3)', 'var(--s4)', 'var(--s5)'];
export const BOX_COLOR: Record<string, string> = {
  happy: 'var(--s1)', essential: 'var(--s2)', care: 'var(--s3)',
  'vila-happy': 'var(--s1)', 'vila-essential': 'var(--s2)', 'vila-care': 'var(--s3)',
};
export const SOURCE_COLOR = { club: 'var(--s1)', store: 'var(--s2)', food: 'var(--s3)' } as const;
export function boxColor(code: string, index: number): string {
  return BOX_COLOR[code] || SERIES_COLORS[index % SERIES_COLORS.length];
}

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(640);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setWidth(Math.max(260, Math.floor(entry.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return { ref, width };
}

function niceStep(range: number, ticks: number): number {
  const raw = range / ticks;
  const mag = 10 ** Math.floor(Math.log10(raw || 1));
  const norm = raw / mag;
  const step = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10;
  return step * mag;
}

function scale(min: number, max: number, ticks = 4) {
  if (min === max) max = min + 1;
  const step = niceStep(max - min, ticks);
  const lo = Math.floor(min / step) * step;
  const hi = Math.ceil(max / step) * step;
  const values: number[] = [];
  for (let v = lo; v <= hi + step / 2; v += step) values.push(Number(v.toFixed(6)));
  return { lo, hi, values };
}

export function Legend({ items, shape = 'rect' }: { items: { name: string; color: string }[]; shape?: 'rect' | 'line' }) {
  if (items.length < 2) return null;
  return (
    <ul className="adm-legend">
      {items.map((it) => (
        <li key={it.name}><span className={`adm-legend__key adm-legend__key--${shape}`} style={{ background: it.color }} />{it.name}</li>
      ))}
    </ul>
  );
}

interface TipState { x: number; index: number }

function Tooltip({ title, rows, left, width }: { title: ReactNode; rows: { name: string; color: string; value: string }[]; left: number; width: number }) {
  const flip = left > width * 0.6;
  return (
    <div className="adm-tip" style={flip ? { right: width - left + 12 } : { left: left + 12 }}>
      <div className="adm-tip__title">{title}</div>
      {rows.map((r) => (
        <div key={r.name} className="adm-tip__row">
          <span className="adm-tip__key" style={{ background: r.color }} />
          <strong>{r.value}</strong>
          <span>{r.name}</span>
        </div>
      ))}
    </div>
  );
}

const PAD = { top: 12, right: 12, bottom: 26, left: 64 };

export function LineChart({ labels, series, format, height = 240, area = false, labelEvery, xFormat, totalLabel }: {
  labels: string[]; series: Series[]; format: (v: number) => string; height?: number; area?: boolean;
  labelEvery?: number; xFormat?: (l: string) => string; totalLabel?: string;
}) {
  const { ref, width } = useWidth<HTMLDivElement>();
  const [tip, setTip] = useState<TipState | null>(null);
  const all = series.flatMap((s) => s.values);
  const { lo, hi, values: ticks } = useMemo(() => scale(Math.min(0, ...all), Math.max(0, ...all)), [all.join(',')]); // eslint-disable-line
  const innerW = width - PAD.left - PAD.right;
  const innerH = height - PAD.top - PAD.bottom;
  const n = labels.length;
  const x = (i: number) => PAD.left + (n <= 1 ? innerW / 2 : (i / (n - 1)) * innerW);
  const y = (v: number) => PAD.top + innerH - ((v - lo) / (hi - lo)) * innerH;
  const every = labelEvery || Math.max(1, Math.ceil(n / Math.max(2, Math.floor(innerW / 70))));

  const onMove = (e: React.PointerEvent<SVGRectElement>) => {
    const rect = (e.currentTarget.ownerSVGElement as SVGSVGElement).getBoundingClientRect();
    const px = e.clientX - rect.left;
    const index = Math.max(0, Math.min(n - 1, Math.round(((px - PAD.left) / innerW) * (n - 1))));
    setTip({ x: x(index), index });
  };

  return (
    <div className="adm-chart" ref={ref}>
      <Legend items={series} shape={area ? 'rect' : 'line'} />
      <div className="adm-chart__plot">
        <svg width={width} height={height} role="img" aria-label={series.map((s) => s.name).join(', ')}>
          {ticks.map((t) => (
            <g key={t}>
              <line x1={PAD.left} x2={width - PAD.right} y1={y(t)} y2={y(t)} className={t === 0 ? 'adm-axis-zero' : 'adm-grid'} />
              <text x={PAD.left - 8} y={y(t)} className="adm-axis-label" textAnchor="end" dominantBaseline="middle">{format(t)}</text>
            </g>
          ))}
          {labels.map((l, i) => (i % every === 0) && (
            <text key={l + i} x={x(i)} y={height - 6} className="adm-axis-label" textAnchor="middle">{xFormat ? xFormat(l) : l}</text>
          ))}
          {series.map((s) => {
            const pts = s.values.map((v, i) => `${x(i)},${y(v)}`).join(' ');
            return (
              <g key={s.key}>
                {area && <polygon points={`${x(0)},${y(0)} ${pts} ${x(n - 1)},${y(0)}`} fill={s.color} opacity={0.12} />}
                <polyline points={pts} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
                {n <= 16 && s.values.map((v, i) => (
                  <circle key={i} cx={x(i)} cy={y(v)} r={tip?.index === i ? 5 : 3} fill={s.color} className="adm-dot" />
                ))}
              </g>
            );
          })}
          {tip && <line x1={tip.x} x2={tip.x} y1={PAD.top} y2={PAD.top + innerH} className="adm-crosshair" />}
          <rect x={PAD.left} y={PAD.top} width={innerW} height={innerH} fill="transparent"
            onPointerMove={onMove} onPointerLeave={() => setTip(null)} />
        </svg>
        {tip && (
          <Tooltip left={tip.x} width={width} title={xFormat ? xFormat(labels[tip.index]) : labels[tip.index]}
            rows={[
              ...series.map((s) => ({ name: s.name, color: s.color, value: format(s.values[tip.index]) })),
              ...(totalLabel && series.length > 1
                ? [{ name: totalLabel, color: 'transparent', value: format(series.reduce((a, s) => a + s.values[tip.index], 0)) }]
                : []),
            ]} />
        )}
      </div>
    </div>
  );
}

/** Barras verticais. Com várias séries, empilha (só valores ≥ 0). Com uma série, aceita negativos. */
export function BarChart({ labels, series, format, height = 240, xFormat, totalLabel, highlightNegative }: {
  labels: string[]; series: Series[]; format: (v: number) => string; height?: number; xFormat?: (l: string) => string;
  totalLabel?: string; highlightNegative?: boolean;
}) {
  const { ref, width } = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const n = labels.length;
  const stacked = series.length > 1;
  const totals = labels.map((_, i) => series.reduce((a, s) => a + Math.max(0, s.values[i] || 0), 0));
  const minV = stacked ? 0 : Math.min(0, ...series[0].values);
  const maxV = stacked ? Math.max(0, ...totals) : Math.max(0, ...series[0].values);
  const { lo, hi, values: ticks } = scale(minV, maxV);
  const innerW = width - PAD.left - PAD.right;
  const innerH = height - PAD.top - PAD.bottom;
  const band = innerW / Math.max(1, n);
  const barW = Math.max(4, Math.min(44, band * 0.62));
  const y = (v: number) => PAD.top + innerH - ((v - lo) / (hi - lo)) * innerH;
  const every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(innerW / 60))));

  return (
    <div className="adm-chart" ref={ref}>
      <Legend items={series} />
      <div className="adm-chart__plot">
        <svg width={width} height={height} role="img" aria-label={series.map((s) => s.name).join(', ')}>
          {ticks.map((t) => (
            <g key={t}>
              <line x1={PAD.left} x2={width - PAD.right} y1={y(t)} y2={y(t)} className={t === 0 ? 'adm-axis-zero' : 'adm-grid'} />
              <text x={PAD.left - 8} y={y(t)} className="adm-axis-label" textAnchor="end" dominantBaseline="middle">{format(t)}</text>
            </g>
          ))}
          {labels.map((l, i) => {
            const cx = PAD.left + band * i + band / 2;
            let acc = 0;
            return (
              <g key={l + i} className={hover === i ? 'is-hover' : ''}>
                {hover === i && <rect x={PAD.left + band * i} y={PAD.top} width={band} height={innerH} className="adm-bar-hover" />}
                {series.map((s, si) => {
                  const v = s.values[i] || 0;
                  if (stacked && v <= 0) return null;
                  const from = stacked ? acc : 0;
                  const to = stacked ? acc + v : v;
                  acc = to;
                  const top = y(Math.max(from, to));
                  const h = Math.max(0, Math.abs(y(from) - y(to)) - (stacked && si < series.length - 1 ? 2 : 0));
                  const isTop = !stacked || si === series.length - 1 || series.slice(si + 1).every((o) => (o.values[i] || 0) <= 0);
                  const r = isTop && h > 4 ? 4 : 0;
                  const neg = !stacked && v < 0;
                  const fill = neg && highlightNegative ? 'var(--danger-s)' : s.color;
                  return h > 0 ? (
                    <path key={s.key} fill={fill}
                      d={neg ? roundedBottom(cx - barW / 2, y(0), barW, h, r) : roundedTop(cx - barW / 2, top + (stacked ? 0 : 0), barW, h, r)} />
                  ) : null;
                })}
                {(i % every === 0) && (
                  <text x={cx} y={height - 6} className="adm-axis-label" textAnchor="middle">{xFormat ? xFormat(l) : l}</text>
                )}
                <rect x={PAD.left + band * i} y={PAD.top} width={band} height={innerH} fill="transparent" tabIndex={0}
                  onPointerEnter={() => setHover(i)} onPointerLeave={() => setHover(null)} onFocus={() => setHover(i)} onBlur={() => setHover(null)} />
              </g>
            );
          })}
        </svg>
        {hover !== null && (
          <Tooltip left={PAD.left + band * hover + band / 2} width={width} title={xFormat ? xFormat(labels[hover]) : labels[hover]}
            rows={[
              ...series.map((s) => ({ name: s.name, color: s.color, value: format(s.values[hover] || 0) })),
              ...(totalLabel && stacked ? [{ name: totalLabel, color: 'transparent', value: format(totals[hover]) }] : []),
            ]} />
        )}
      </div>
    </div>
  );
}

function roundedTop(x: number, y: number, w: number, h: number, r: number): string {
  r = Math.min(r, h, w / 2);
  return `M${x},${y + h} L${x},${y + r} Q${x},${y} ${x + r},${y} L${x + w - r},${y} Q${x + w},${y} ${x + w},${y + r} L${x + w},${y + h} Z`;
}

function roundedBottom(x: number, y: number, w: number, h: number, r: number): string {
  r = Math.min(r, h, w / 2);
  return `M${x},${y} L${x + w},${y} L${x + w},${y + h - r} Q${x + w},${y + h} ${x + w - r},${y + h} L${x + r},${y + h} Q${x},${y + h} ${x},${y + h - r} Z`;
}

/** Barra horizontal de parte-do-todo (mix por box ou modalidade), com rótulos diretos e legenda. */
export function ShareBar({ items, format }: { items: { name: string; value: number; color: string }[]; format?: (v: number) => string }) {
  const total = items.reduce((a, it) => a + it.value, 0);
  const [hover, setHover] = useState<number | null>(null);
  return (
    <div className="adm-share">
      <div className="adm-share__bar">
        {total === 0 ? <span className="adm-share__empty" /> : items.map((it, i) => it.value > 0 && (
          <span key={it.name} style={{ flexGrow: it.value, background: it.color }} className={hover === i ? 'is-hover' : ''}
            onPointerEnter={() => setHover(i)} onPointerLeave={() => setHover(null)}
            title={`${it.name}: ${format ? format(it.value) : it.value} (${Math.round((it.value / total) * 100)}%)`} />
        ))}
      </div>
      <ul className="adm-share__legend">
        {items.map((it, i) => (
          <li key={it.name} className={hover === i ? 'is-hover' : ''}>
            <span className="adm-legend__key adm-legend__key--rect" style={{ background: it.color }} />
            <span>{it.name}</span>
            <strong>{format ? format(it.value) : it.value}</strong>
            <span className="adm-muted">{total ? `${Math.round((it.value / total) * 100)}%` : '—'}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Mini gráfico de tendência para cartões. */
export function Sparkline({ values, color = 'var(--s1)' }: { values: number[]; color?: string }) {
  if (values.length < 2) return null;
  const w = 120, h = 32;
  const min = Math.min(...values), max = Math.max(...values);
  const span = max - min || 1;
  const pts = values.map((v, i) => `${(i / (values.length - 1)) * w},${h - 3 - ((v - min) / span) * (h - 6)}`).join(' ');
  return (
    <svg width={w} height={h} className="adm-spark" aria-hidden="true">
      <polyline points={pts} fill="none" stroke={color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}
