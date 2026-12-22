"use client";

import { ArrowUpDown, RotateCcw, Search, SearchX, SlidersHorizontal } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { type ReactNode, useEffect, useRef, useState, useTransition } from "react";

export type Choice = { value: string; label: string };
export type Select = { name: string; label: string; options: Choice[] };

type Props = {
  fa: boolean;
  title: string;
  /** What the search box covers, as its label. */
  search?: string;
  selects?: Select[];
  maximum?: { name: string; label: string };
  /** The first entry is the order of the page without a choice; its value is left out of the address. */
  sorts?: [Choice, ...Choice[]];
  /** Hits over all pages, counted by the server. */
  total: number;
  children: ReactNode;
};

/** Persian and Arabic digits and thousands separators to a plain number; null when it is not one. */
export function wholeNumber(input: string): string | null {
  const plain = input
    .trim()
    .replace(/[۰-۹]/g, (d) => String(d.charCodeAt(0) - 0x6f0))
    .replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 0x660))
    .replace(/[,٬\s]/g, "");
  return /^\d{1,9}$/.test(plain) ? String(Number(plain)) : null;
}

const control =
  "h-11 w-full min-w-0 rounded-lg border border-line bg-surface px-3 text-base sm:text-sm text-fg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-current";

/**
 * Search, filters and order of a list. The server does the work over the whole stock; this only writes the
 * choice into the address, so that reload, back and a shared link show the same list.
 */
export function ListFilters({ fa, title, search, selects = [], maximum, sorts, total, children }: Props) {
  const params = useSearchParams();
  const pathname = usePathname();
  const router = useRouter();
  const [pending, start] = useTransition();
  const text = (en: string, ir: string) => (fa ? ir : en);
  const inUrl = params.get("q") ?? "";
  const [typed, setTyped] = useState(inUrl);
  const [sent, setSent] = useState(inUrl);
  const top = maximum ? (params.get(maximum.name) ?? "") : "";
  const [limit, setLimit] = useState(top);
  const [seen, setSeen] = useState({ q: inUrl, top });
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const composing = useRef(false);
  useEffect(() => () => clearTimeout(timer.current), []);
  const current = params.toString();
  // Next may still be loading the previous selection when another control changes.
  const requested = useRef(current);
  useEffect(() => {
    requested.current = current;
  }, [current]);
  useEffect(() => {
    const cancel = () => clearTimeout(timer.current);
    window.addEventListener("popstate", cancel);
    return () => window.removeEventListener("popstate", cancel);
  }, []);

  // back, forward or "clear all" changed the address: the boxes follow; one's own typing is left alone
  if (seen.q !== inUrl || seen.top !== top) {
    setSeen({ q: inUrl, top });
    if (inUrl !== sent) {
      setTyped(inUrl);
      setSent(inUrl);
    }
    if (seen.top !== top && wholeNumber(limit) !== top) setLimit(top);
  }

  const names = ["q", "sort", ...selects.map((s) => s.name), ...(maximum ? [maximum.name] : [])];
  const applied = names.some((name) => params.get(name));
  const dirty = applied || typed !== inUrl || limit !== top;
  const invalid = limit.trim() !== "" && wholeNumber(limit) === null;

  function go(changes: Record<string, string>, how: "push" | "replace" = "push") {
    clearTimeout(timer.current);
    const next = new URLSearchParams(requested.current);
    if (search && !("q" in changes)) {
      changes.q = composing.current ? inUrl : typed.trim();
      setSent(changes.q);
    }
    for (const [name, value] of Object.entries(changes)) {
      if (value) next.set(name, value);
      else next.delete(name);
    }
    next.delete("cursor");
    const query = next.toString();
    if (query === requested.current) return;
    requested.current = query;
    start(() => router[how](`${pathname}${query ? `?${query}` : ""}`, { scroll: false }));
  }
  function find(value: string) {
    clearTimeout(timer.current);
    const wanted = value.trim();
    if (wanted === sent) return;
    setSent(wanted);
    go({ q: wanted }, "replace");
  }
  function type(value: string) {
    setTyped(value);
    clearTimeout(timer.current);
    if (!composing.current) timer.current = setTimeout(() => find(value), 400);
  }
  function cap(value: string) {
    const wanted = value.trim() === "" ? "" : wholeNumber(value);
    if (maximum && wanted !== null) go({ [maximum.name]: wanted });
  }

  return (
    <section className="min-w-0 space-y-3" aria-label={title} aria-busy={pending}>
      <form
        role="search"
        className="@container space-y-3 rounded-xl border border-line bg-surface/60 p-3 sm:p-4"
        onSubmit={(event) => {
          event.preventDefault();
          if (composing.current) return;
          if (maximum) cap(limit);
          else find(typed);
        }}
      >
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="inline-flex items-center gap-2 text-sm font-semibold">
            <SlidersHorizontal aria-hidden className="size-4" />
            {title}
          </span>
          <span
            aria-live="polite"
            aria-atomic="true"
            className="text-xs tabular-nums text-muted"
            data-testid="list-total"
          >
            {text(`${total.toLocaleString("en")} found`, `${total.toLocaleString("fa-IR")} مورد`)}
          </span>
          <button
            type="button"
            disabled={!dirty}
            onClick={() => {
              clearTimeout(timer.current);
              setTyped("");
              setSent("");
              setLimit("");
              go(Object.fromEntries(names.map((name) => [name, ""])));
            }}
            className="ms-auto inline-flex min-h-11 items-center gap-1.5 rounded-lg px-2 text-xs hover:bg-surface-2 disabled:opacity-50"
          >
            <RotateCcw className="size-3.5" aria-hidden />
            {text("Clear all", "پاک کردن همه")}
          </button>
        </div>
        <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,13rem),1fr))] gap-3">
          {search ? (
            <label className="grid min-w-0 content-end gap-1 text-xs text-muted @min-[28rem]:col-span-2">
              {search}
              <span className="relative">
                <Search aria-hidden className="pointer-events-none absolute start-3 top-3 size-4" />
                <input
                  type="search"
                  name="q"
                  autoComplete="off"
                  maxLength={100}
                  className={control + " ps-9"}
                  value={typed}
                  onCompositionStart={() => {
                    composing.current = true;
                    clearTimeout(timer.current);
                  }}
                  onCompositionEnd={(event) => {
                    composing.current = false;
                    type(event.currentTarget.value);
                  }}
                  onChange={(event) => type(event.target.value)}
                />
              </span>
            </label>
          ) : null}
          {selects.map((select) => (
            <label className="grid min-w-0 content-end gap-1 text-xs text-muted" key={select.name}>
              {select.label}
              <select
                className={control}
                name={select.name}
                value={params.get(select.name) ?? ""}
                onChange={(event) => go({ [select.name]: event.target.value })}
              >
                <option value="">{text("All", "همه")}</option>
                {select.options.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
          ))}
          {maximum ? (
            <label className="grid min-w-0 content-end gap-1 text-xs text-muted">
              {maximum.label}
              <input
                className={control}
                name={maximum.name}
                inputMode="numeric"
                value={limit}
                autoComplete="off"
                maxLength={20}
                placeholder={text("No limit", "بدون محدودیت")}
                aria-invalid={invalid}
                onChange={(event) => setLimit(event.target.value)}
                onBlur={(event) => cap(event.target.value)}
              />
            </label>
          ) : null}
          {sorts ? (
            <label className="grid min-w-0 content-end gap-1 text-xs text-muted">
              <span className="inline-flex items-center gap-1">
                <ArrowUpDown aria-hidden className="size-3" />
                {text("Sort by", "ترتیب نمایش")}
              </span>
              <select
                className={control}
                name="sort"
                value={params.get("sort") ?? ""}
                onChange={(event) => go({ sort: event.target.value })}
              >
                {sorts.map((option, i) => (
                  <option key={option.value} value={i ? option.value : ""}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
        </div>
        {invalid ? (
          <p role="alert" className="text-sm">
            {text("Enter a whole number of zero or more.", "عدد صحیح صفر یا بیشتر وارد کنید.")}
          </p>
        ) : null}
      </form>
      <div className={pending ? "opacity-60 transition-opacity" : undefined}>
        {!total && applied ? (
          <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed border-line p-6 text-center text-sm text-muted">
            <SearchX aria-hidden className="size-6" />
            <p>
              {text(
                "Nothing matches. Try fewer words or another spelling, or clear the filters.",
                "چیزی پیدا نشد. واژه‌های کمتر یا املای دیگری را امتحان کنید یا فیلترها را پاک کنید.",
              )}
            </p>
          </div>
        ) : (
          children
        )}
      </div>
    </section>
  );
}
