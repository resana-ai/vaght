/** A wall-clock time typed in a zone ("2026-10-03T10:30" in Asia/Tehran) as an instant (UTC ISO). */
export function zonedToUtcIso(local: string, tz: string): string {
  const [datePart, timePart = "00:00"] = local.split("T");
  const [y, mo, d] = (datePart ?? "").split("-").map(Number) as [number, number, number];
  const [h, mi] = timePart.split(":").map(Number) as [number, number];
  const requested = Date.UTC(y, mo - 1, d, h, mi);
  const clock = new Intl.DateTimeFormat("en-CA", {
    timeZone: tz,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });
  let guess = requested;
  for (let i = 0; i <= 3; i += 1) {
    const shown = clock.formatToParts(new Date(guess));
    const get = (type: string) => Number(shown.find((p) => p.type === type)?.value);
    const asUtc = Date.UTC(get("year"), get("month") - 1, get("day"), get("hour"), get("minute"));
    if (asUtc === requested) return new Date(guess).toISOString().replace(".000Z", "Z");
    guess += requested - asUtc;
  }
  // Across a forward clock change the guesses alternate around a time that never occurs.
  throw new RangeError("No matching local time");
}

/** The Tehran wall clock of an instant, `YYYY-MM-DDTHH:MM`: what a date-time field starts with. */
export function tehranWallClock(iso: string): string {
  return new Date(new Date(iso).getTime() + 210 * 60000).toISOString().slice(0, 16);
}
