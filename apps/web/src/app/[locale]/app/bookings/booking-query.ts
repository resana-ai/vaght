import { listQuery } from "@/components/list-filters-server";

const fields = ["q", "location", "conflict", "max_minutes", "sort"];
const active = "confirmed,pending_approval,pending_payment";

export function bookingQuery(params: Record<string, string | undefined>, now: string) {
  const status = params.status === "past" || params.status === "cancelled" ? params.status : "upcoming";
  const scope = params.scope === "team" ? "team" : "mine";
  // A confirmed meeting may still need attendance recorded after its start.
  const range =
    status === "upcoming"
      ? { status: active, from: now }
      : status === "past"
        ? { status: active + ",completed,no_show", to: now }
        : { status: "cancelled,rescheduled,expired" };
  const first = status === "upcoming" ? "start" : "-start";
  return {
    status,
    scope,
    first,
    query: { sort: first, ...listQuery(params, [...fields, "cursor"]), ...range, scope, limit: 50 },
    // Changing tab restarts at page one while keeping the user's search and filters.
    tab: { ...listQuery(params, fields), scope, status },
  };
}
