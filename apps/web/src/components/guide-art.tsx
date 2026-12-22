"use client";

import { productGuide } from "@resana/ui/iso/devices";
import { IsoPicture } from "@resana/ui/iso/picture";
import { ArrowUpRight } from "lucide-react";
import { type KeyboardEvent, useState } from "react";
import styles from "./guide-art.module.css";

const stations = [
  ["handbook", "Feature guides", "راهنمای امکانات"],
  ["workflows", "AI workflows", "کارهای دستیار"],
  ["api", "API reference", "مستندات API"],
] as const;
const scene = productGuide("vaght");

/** The ways into the handbook. A device in the picture opens the same page as its line in the list. */
export default function GuideArt({ locale }: { locale: string }) {
  const fa = locale === "fa";
  const [hover, setHover] = useState<string | null>(null);
  const [focused, setFocused] = useState<string | null>(null);
  const active = hover ?? focused;
  const route = (section: string) => `/reference/index.html?lang=${fa ? "fa" : "en"}&section=${section}`;
  const show = (id: string) => ({
    onPointerEnter: () => setHover(id),
    onPointerLeave: () => setHover(null),
    onFocus: () => {
      setHover(null);
      setFocused(id);
    },
    onBlur: () => setFocused(null),
  });

  function move(event: KeyboardEvent<HTMLAnchorElement>, index: number) {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.nativeEvent.isComposing) return;
    const pins = event.currentTarget.parentElement?.querySelectorAll<HTMLAnchorElement>("a[data-pin]");
    if (!pins?.length) return;
    const forward = fa ? "ArrowLeft" : "ArrowRight";
    const back = fa ? "ArrowRight" : "ArrowLeft";
    let next: number;
    if (event.key === forward) next = (index + 1) % pins.length;
    else if (event.key === back) next = (index + pins.length - 1) % pins.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = pins.length - 1;
    else return;
    event.preventDefault();
    pins[next]?.focus();
  }

  return (
    <section
      className={styles.hub}
      id="resource-map"
      tabIndex={-1}
      dir={fa ? "rtl" : "ltr"}
      aria-labelledby="resource-map-title"
    >
      <div className={styles.copy}>
        <h2 id="resource-map-title">{fa ? "راهنمای محصول" : "Product resources"}</h2>
        <ol>
          {stations.map(([id, en, persian], i) => (
            <li key={id}>
              <a href={route(id)} data-active={active === id || undefined} {...show(id)}>
                <span aria-hidden="true">{(i + 1).toLocaleString(fa ? "fa" : "en")}</span>
                {fa ? persian : en}
                <ArrowUpRight size={16} aria-hidden="true" />
              </a>
            </li>
          ))}
        </ol>
      </div>
      <IsoPicture
        scene={scene}
        active={active}
        className={styles.scene}
        onHover={(id) => setHover(stations.some(([name]) => name === id) ? id : null)}
        onPress={(id) => {
          if (stations.some(([name]) => name === id)) window.location.assign(route(id));
        }}
      >
        {stations.map(([id, en, persian], i) => (
          <a
            key={id}
            href={route(id)}
            className="iso-pin"
            data-pin={id}
            data-near={active === id || undefined}
            aria-label={fa ? persian : en}
            title={fa ? persian : en}
            onKeyDown={(event) => move(event, i)}
            {...show(id)}
          >
            {(i + 1).toLocaleString(fa ? "fa" : "en")}
          </a>
        ))}
      </IsoPicture>
    </section>
  );
}
