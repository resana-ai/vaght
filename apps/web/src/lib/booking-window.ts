import type { Booking } from "./types";

/** Match the host decision and no-show windows enforced by the bookings service. */
export function bookingWindow(booking: Pick<Booking, "start" | "end" | "status">, now: number) {
  const start = Date.parse(booking.start);
  const end = Date.parse(booking.end);
  const confirmed = booking.status === "confirmed";
  const waiting = booking.status === "pending_approval";
  const open = now <= end + 48 * 60 * 60 * 1000;
  return {
    expired: waiting && now >= start,
    upcoming: (confirmed || waiting) && now < start,
    attendance: confirmed && now >= start,
    noShow: (confirmed || booking.status === "completed") && now >= start + 5 * 60 * 1000 && open,
    undo: booking.status === "no_show" && open,
  };
}
