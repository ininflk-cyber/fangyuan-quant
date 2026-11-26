import archive from "./market-calendar.json";
import type { Bar } from "./engine";

const days = new Set(archive.dates);
const first = archive.dates[0], last = archive.dates.at(-1)!;

export function calendarReview(bars: Bar[]) {
  const available = new Set(bars.map(bar => bar.date));
  const start = bars[0].date, end = bars.at(-1)!.date;
  const unexpected = bars.filter(b => b.date >= first && b.date <= last && !days.has(b.date)).map(b => b.date);
  const missing = archive.dates.filter(day => day >= start && day <= end && !available.has(day));
  return { start: first, end: last, source: archive.source, missingCount: missing.length,
    missingDates: missing.slice(-12), unexpected, partial: start < first || end > last };
}
