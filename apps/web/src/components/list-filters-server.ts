/** The server's half of {@link ListFilters}: reads the choices back out of the page's address. */
export { ListFilters } from "./list-filters";

type Params = Record<string, string | string[] | undefined>;
const LIST = [
  "q",
  "status",
  "language",
  "level",
  "lang",
  "coding",
  "type",
  "overdue",
  "max_minutes",
  "max_price",
  "sort",
  "cursor",
];

/** The named choices that are set, ready for the API; the API checks their values. */
export function listQuery(params: Params, names: string[] = LIST): Record<string, never> {
  const picked = names.flatMap((name) => {
    const value = params[name];
    const raw = Array.isArray(value) ? value[0] : value;
    // A title-sort cursor can contain an entire Persian title. Only the API decodes it.
    const first = name === "cursor" ? raw : raw?.trim().slice(0, name === "q" ? 100 : 80);
    return first ? [[name, first]] : [];
  });
  return Object.fromEntries(picked) as Record<string, never>;
}

/** Whether the person narrowed the list: an empty result is then "nothing matches", not "nothing yet". */
export function filtered(params: Params, tabs: string[] = []): boolean {
  return Object.entries(params).some(([name, value]) => value && name !== "sort" && !tabs.includes(name));
}
