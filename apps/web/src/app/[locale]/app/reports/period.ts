export type ReportQuery = { group?: string; cal?: string; days?: string };

export function reportPeriod(query: ReportQuery, defaultCal: "jalali" | "gregorian", now = Date.now()) {
  const group = query.group === "day" || query.group === "month" ? query.group : "week";
  const cal = query.cal === "jalali" || query.cal === "gregorian" ? query.cal : defaultCal;
  const days = query.days === "7" || query.days === "30" ? query.days : "90";
  // Match the minute precision of the host-facing labels. A booking at the cutoff is upcoming.
  const cutoff = Math.floor(now / 60000) * 60000;
  const from = new Date(cutoff - Number(days) * 86400000).toISOString();
  const to = new Date(cutoff).toISOString();
  const until = new Date(cutoff + 30 * 86400000).toISOString();
  return { group, cal, days, from, to, until, fields: { from, to, group_by: group, cal } } as const;
}
