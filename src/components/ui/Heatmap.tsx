/** GitHub-style activity heatmap — v1 port. A box lights up when that day has a logged task. */
const DAY_MS = 86_400_000;

function fmt(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export default function Heatmap({ days, weeks = 12, cell = 10 }: { days: string[]; weeks?: number; cell?: number }) {
  const set = new Set(days);
  const today = new Date();
  today.setHours(12, 0, 0, 0);
  const monday = new Date(today);
  monday.setDate(today.getDate() - ((today.getDay() + 6) % 7) - (weeks - 1) * 7);
  const cols: string[] = [];
  for (let d = new Date(monday); d.getTime() <= today.getTime(); d = new Date(d.getTime() + DAY_MS)) cols.push(fmt(d));

  return (
    <div className="flex gap-[2px] overflow-hidden" role="img" aria-label={`Active ${days.length} days in the last ${weeks} weeks`}>
      {Array.from({ length: weeks }, (_, w) => (
        <div key={w} className="flex flex-col gap-[2px]">
          {Array.from({ length: 7 }, (_, r) => {
            const date = w * 7 + r < cols.length ? cols[w * 7 + r] : null;
            const lit = date !== null && set.has(date);
            return (
              <span
                key={r}
                title={date ? `${date}${lit ? " (active)" : ""}` : undefined}
                className={`size-1.5 shrink-0 rounded-[3px] ${lit ? "bg-signal" : date ? "bg-panel2" : "bg-transparent"}`}
                style={{ width: cell, height: cell }}
              />
            );
          })}
        </div>
      ))}
    </div>
  );
}
