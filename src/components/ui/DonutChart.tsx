/** Donut jenis garapan — port v1 DonutChart (stroke-dasharray, nol lib). */
"use client";

export interface Segment {
  label: string;
  value: number;
  color: string;
}

const GAP = 0.8;

export default function DonutChart({ title, segments }: { title: string; segments: Segment[] }) {
  const total = segments.reduce((n, s) => n + s.value, 0);
  const geo = segments.map((s) => ({ pct: total ? (s.value / total) * 100 : 0, off: 0 }));
  let acc = 0;
  for (const g of geo) {
    g.off = acc;
    acc += g.pct;
  }
  const rings = segments.map((s, i) => (
    <circle
      key={s.label}
      cx="21" cy="21" r="15.9155" fill="none" stroke={s.color} strokeWidth="5"
      strokeDasharray={`${Math.max(0, geo[i].pct - GAP)} ${100 - Math.max(0, geo[i].pct - GAP)}`}
      strokeDashoffset={25 - geo[i].off + GAP / 2}
    >
      <title>{`${s.label}: ${s.value} (${Math.round(geo[i].pct)}%)`}</title>
    </circle>
  ));

  return (
    <div className="rounded-xl border border-line bg-panel p-4">
      <div className="flex items-center justify-between">
        <h3 className="font-mono text-[10px] font-semibold uppercase tracking-widest text-dim">{title}</h3>
        <span className="rounded bg-panel2 px-1.5 py-0.5 font-mono text-[10px] font-bold tabular-nums text-dim">{total} total</span>
      </div>
      <div className="mt-2.5 flex items-center gap-4">
        <svg viewBox="0 0 42 42" className="size-[76px] shrink-0" role="img" aria-label={`${title} per jenis`}>
          <circle cx="21" cy="21" r="15.9155" fill="none" stroke="var(--color-panel2)" strokeWidth="5" />
          {rings}
          <text x="21" y="23.5" textAnchor="middle" fontSize="7" fontWeight="700" fill="var(--color-ink)" fontFamily="var(--font-jetbrains), monospace">
            {total}
          </text>
        </svg>
        <ul className="min-w-0 flex-1 space-y-1">
          {segments.map((s, i) => (
            <li key={s.label} className="flex items-center gap-1.5 text-[11px] text-dim">
              <span className="size-2 shrink-0 rounded-sm" style={{ background: s.color }} />
              <span className="flex-1 truncate">{s.label}</span>
              <span className="font-mono tabular-nums text-ink">{s.value}</span>
              <span className="hidden font-mono tabular-nums sm:inline">{Math.round(geo[i].pct)}%</span>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
