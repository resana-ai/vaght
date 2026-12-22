"use client";

import { ManualLinks } from "./manual-links";
import { ArrowLeft, BookOpenText, ChevronDown, LibraryBig, Plug, Search, X } from "lucide-react";
import { type Device, deviceScene } from "@resana/ui/iso/devices";
import { renderScene, VIEW } from "@resana/ui/iso/engine";
import { useLocale } from "next-intl";
import { useMemo, useState } from "react";
import { guideTerms as normalize, useGuideSearch } from "./guide-search-keys";
import { Link } from "@/i18n/navigation";
import { IsoPicture } from "@resana/ui/iso/picture";
import { features } from "@/lib/features";
import { chapters } from "./feature-chapters";

/** What each guide is about, drawn as its own small device. */
function GuideTile({ device }: { device: Device }) {
  return (
    <svg
      aria-hidden
      className="iso-scene guide-tile"
      viewBox={`0 0 ${VIEW[0]} ${VIEW[1]}`}
      dangerouslySetInnerHTML={{ __html: renderScene(deviceScene([device])) }}
    />
  );
}

/** A linked set of steps in the guide. Every button has a text equivalent below. */
function GuideScene({
  items,
  selected,
  select,
  fa,
}: {
  items: readonly { device: Device; label: string }[];
  selected: number;
  select: (index: number, from?: HTMLElement) => void;
  fa: boolean;
}) {
  const start = Math.min(3 * Math.floor(selected / 3), Math.max(0, items.length - 3));
  const stations = useMemo(
    () =>
      items.slice(start, start + 3).map((item, offset) => ({
        ...item,
        index: start + offset,
        id: String(start + offset),
      })),
    [items, start],
  );
  const scene = useMemo(() => deviceScene(stations), [stations]);
  return (
    <IsoPicture
      scene={scene}
      active={String(selected)}
      onPress={(id) => {
        const target = stations.find((station) => station.id === id);
        if (target) select(target.index);
      }}
      className="guide-map"
    >
      {stations.map(({ id, index, label }) => (
        <button
          key={id}
          type="button"
          className="iso-pin"
          data-pin={id}
          aria-label={fa ? "نمایش راهنمای " + label : "Show guide for " + label}
          aria-controls="instructions"
          title={label}
          onClick={(event) => select(index, event.currentTarget)}
          aria-pressed={selected === index}
        >
          {(index + 1).toLocaleString(fa ? "fa-IR" : "en")}
        </button>
      ))}
    </IsoPicture>
  );
}

export function GuideBrowser({ title, description }: { title: string; description: string }) {
  const fa = useLocale() === "fa";
  const items = useMemo(() => features(fa), [fa]);
  const [selected, select] = useState(0);
  const [query, setQuery] = useState("");
  const lang = fa ? "fa" : "en";
  const reference = "/reference/index.html?lang=" + lang;
  const handbook = reference + "&section=handbook";
  const terms = normalize(query);
  const guides = terms ? chapters.filter((chapter) => normalize(chapter[lang]).includes(terms)) : [];
  const current = items[selected] ?? items[0];
  const matches = items
    .map((item, index) => ({ ...item, index }))
    .filter((item) => normalize(item.label + " " + item.instructions).includes(terms));

  const { field, onKeyDown, open } = useGuideSearch(
    query,
    () => setQuery(""),
    () => {
      if (matches[0]) {
        select(matches[0].index);
        return document.getElementById("instructions");
      }
      if (guides[0]) document.getElementById("guide-first-chapter")?.click();
      return null;
    },
  );

  function explain(index: number, from?: HTMLElement) {
    select(index);
    open(document.getElementById("instructions"), from ?? document.getElementById("topic-" + index));
  }

  const search = fa ? "جست‌وجو در راهنما" : "Search guides";
  const group = fa ? "راهنمای امکانات" : "Feature guides";
  return (
    <div className="guide-browser">
      <aside>
        <div className="guide-search">
          <Search aria-hidden className="size-4 shrink-0" />
          <input
            ref={field}
            value={query}
            type="search"
            aria-label={search}
            placeholder={search}
            aria-keyshortcuts="/"
            autoComplete="off"
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={onKeyDown}
          />
          {query ? (
            <button
              aria-label={fa ? "پاک کردن" : "Clear"}
              onClick={() => {
                setQuery("");
                field.current?.focus();
              }}
            >
              <X className="size-4" />
            </button>
          ) : (
            <kbd dir="ltr">/</kbd>
          )}
        </div>
        <nav aria-label={group}>
          {!terms && (
            <details open>
              <summary>
                {fa ? "شروع کار" : "Getting started"}
                <ChevronDown aria-hidden />
              </summary>
              <a href="#intro">
                <BookOpenText aria-hidden />
                {fa ? "معرفی محصول" : "Overview"}
              </a>
              <a href="#resource-map">
                <LibraryBig className="shrink-0" aria-hidden />
                {fa ? "راهنما، کارهای دستیار و API" : "Guides, AI workflows and API"}
              </a>
              <a href={reference + "&section=events"}>
                <Plug className="shrink-0" aria-hidden />
                {fa ? "اتصال به برنامه‌های دیگر" : "Integrations"}
              </a>
            </details>
          )}
          <details open key={terms}>
            <summary>
              {terms ? (fa ? "نتایج جست‌وجو" : "Results") : group}
              <ChevronDown aria-hidden />
            </summary>
            {matches.map(({ href, Icon, label, index }) => (
              <a
                key={href}
                href="#guide-steps"
                aria-current={index === selected ? "step" : undefined}
                onClick={(event) => {
                  if (event.altKey || event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
                  event.preventDefault();
                  explain(index, event.currentTarget);
                }}
              >
                <Icon aria-hidden />
                {label}
              </a>
            ))}
            {guides.map((chapter, index) => (
              <a
                key={chapter.id}
                id={index === 0 ? "guide-first-chapter" : undefined}
                href={handbook + "&item=" + encodeURIComponent(chapter.id)}
              >
                <LibraryBig className="shrink-0" aria-hidden />
                {chapter[lang]}
              </a>
            ))}
            {!matches.length && !guides.length && (
              <p role="status">{fa ? "راهنمایی پیدا نشد." : "No matching guide."}</p>
            )}
          </details>
        </nav>
      </aside>
      <div className="min-w-0">
        <section id="intro" className="guide-head">
          <div>
            <div className="flex items-center gap-2 text-sm font-semibold text-product-fg">
              <BookOpenText aria-hidden className="size-5" />
              {group}
            </div>
            <h1>{title}</h1>
            <p>{description}</p>
          </div>
          <GuideScene items={items} selected={selected} select={explain} fa={fa} />
        </section>
        <ManualLinks fa={fa} />
        <section id="guide-steps" aria-label={group}>
          <div className="guide-tiles">
            {items.map(({ device, label, href }, i) => (
              <button
                key={href}
                type="button"
                id={`topic-${i}`}
                aria-pressed={selected === i}
                aria-controls="instructions"
                onClick={(event) => explain(i, event.currentTarget)}
              >
                <GuideTile device={device} />
                {label}
              </button>
            ))}
          </div>
          <article id="instructions" tabIndex={-1} aria-labelledby="instruction-title" aria-live="polite">
            <h2 id="instruction-title">
              <current.Icon aria-hidden />
              {current.label}
            </h2>
            <p>{current.instructions}</p>
            <Link className="product-step" href={current.href}>
              {current.label}
              <ArrowLeft aria-hidden className="size-4 ltr:rotate-180" />
            </Link>
          </article>
        </section>
      </div>
    </div>
  );
}
