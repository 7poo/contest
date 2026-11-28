/** Calendar-date helpers. Asia/Ho_Chi_Minh has no DST, so plain UTC-anchored
 * date math on the YYYY-MM-DD components is safe here — this never touches
 * wall-clock time, only the calendar date the backend already works in. */

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;

export function isIsoDate(value: string): boolean {
  return ISO_DATE.test(value);
}

export function addDays(isoDate: string, days: number): string {
  const [year, month, day] = isoDate.split("-").map(Number);
  const next = new Date(Date.UTC(year, month - 1, day));
  next.setUTCDate(next.getUTCDate() + days);
  return next.toISOString().slice(0, 10);
}
