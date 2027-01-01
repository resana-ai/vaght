import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { type ReactNode } from "react";
import { afterAll, beforeAll, expect, it, vi } from "vitest";
import { features } from "@/lib/features";
import { MESSAGES } from "@/test/intl";
import { FeatureMenu } from "./feature-menu";
import { ProductGuide } from "./product-guide";
import { chapters } from "./feature-chapters";
import GuideArt from "./guide-art";
import { GuideBrowser } from "./guide-browser";
import { guideTerms } from "./guide-search-keys";

// Localized navigation is handled by the app router in Chromium. Keep its raw
// destinations visible when checking the guide's own selection and focus.
vi.mock("@/i18n/navigation", () => ({ Link: "a" }));

const scroll = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollIntoView");
beforeAll(() => {
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
});
afterAll(() => {
  if (scroll) Object.defineProperty(HTMLElement.prototype, "scrollIntoView", scroll);
  else Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
});

const locales = ["fa", "en"] as const;
type Locale = (typeof locales)[number];
function show(locale: Locale, children: ReactNode = <GuideBrowser title="Guide" description="Steps" />) {
  return render(
    <NextIntlClientProvider locale={locale} messages={{}} timeZone="Asia/Tehran">
      {children}
    </NextIntlClientProvider>,
  );
}

it.each(locales)("shows changed results after closing a previous search (%s)", (lang) => {
  show(lang);
  const input = screen.getByRole("searchbox");
  fireEvent.change(input, { target: { value: "missing-987654321" } });
  const noMatch = screen.getByRole("status");
  const disclosure = noMatch.closest("details")!;
  fireEvent.click(disclosure.querySelector("summary")!);
  expect(disclosure.open).toBe(false);
  const item = features(lang === "fa")[0]!;
  fireEvent.change(input, { target: { value: item.label } });
  const match = screen.getByRole("navigation").querySelector('a[href="#guide-steps"]')!;
  expect(match).toHaveTextContent(item.label);
  expect(match.closest("details")?.open).toBe(true);
  expect(match).toBeVisible();
  expect(noMatch).not.toBeInTheDocument();
});

it.each(locales)("ignores empty words and half-spaces without hiding the introduction (%s)", (lang) => {
  const { container } = show(lang);
  const input = screen.getByRole("searchbox");
  fireEvent.change(input, { target: { value: "  \u200c " } });
  expect(container.querySelector('a[href="#intro"]')).toBeVisible();
  expect(container.querySelector("#guide-first-chapter")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: lang === "fa" ? "پاک کردن" : "Clear" }));
  expect(input).toHaveFocus();
  expect(input).toHaveValue("");
});

it.each(locales)(
  "respects composing text, chooses the first match and returns through both focus stops (%s)",
  (lang) => {
    const { container } = show(lang);
    const origin = container.querySelector<HTMLButtonElement>("#topic-2")!;
    const details = screen.getByRole("article");
    const input = screen.getByRole("searchbox");
    const item = features(lang === "fa")[0]!;
    origin.focus();
    for (const options of [{ ctrlKey: true }, { metaKey: true }, { altKey: true }, { isComposing: true }]) {
      fireEvent.keyDown(origin, { key: "/", ...options });
      expect(origin).toHaveFocus();
    }
    fireEvent.keyDown(origin, { key: "/" });
    expect(input).toHaveFocus();
    const text = item.label.replaceAll("ی", "ي").replaceAll("ک", "ك").replaceAll("\u200c", " ");
    fireEvent.change(input, { target: { value: text } });
    for (const key of ["Enter", "Escape"]) {
      fireEvent.keyDown(input, { key, isComposing: true });
      expect(input).toHaveFocus();
      expect(input).toHaveValue(text);
    }
    fireEvent.keyDown(input, { key: "Enter" });
    expect(details).toHaveFocus();
    expect(within(details).getByRole("link")).toHaveAttribute("href", item.href);
    fireEvent.keyDown(details, { key: "Escape" });
    expect(input).toHaveFocus();
    fireEvent.keyDown(input, { key: "Escape" });
    expect(input).toHaveValue("");
    fireEvent.keyDown(input, { key: "Escape" });
    expect(origin).toHaveFocus();
  },
);

it.each(locales)("keeps each picture, text tile, and directory step synchronized (%s)", (lang) => {
  const { container } = show(lang);
  const article = screen.getByRole("article");
  const items = features(lang === "fa");
  const directory = screen.getByRole("navigation");
  for (const [index, item] of items.entries()) {
    const row = directory.querySelectorAll<HTMLAnchorElement>('a[href="#guide-steps"]')[index]!;
    expect(row).toHaveTextContent(item.label);
    const pin = container.querySelector<HTMLButtonElement>('.guide-map [data-pin="' + index + '"]')!;
    const tile = container.querySelector<HTMLButtonElement>("#topic-" + index)!;
    for (const trigger of [row, tile, pin]) {
      fireEvent.click(trigger);
      expect(article).toHaveFocus();
      expect(within(article).getByRole("heading")).toHaveTextContent(item.label);
      expect(article).toHaveTextContent(item.instructions);
      expect(row).toHaveAttribute("aria-current", "step");
      expect(pin).toHaveAttribute("aria-pressed", "true");
      expect(tile).toHaveAttribute("aria-pressed", "true");
      fireEvent.keyDown(article, { key: "Escape" });
      expect(trigger).toHaveFocus();
    }
  }
});

it.each(locales)("offers the chapter link when only the handbook has a match (%s)", (lang) => {
  show(lang);
  const items = features(lang === "fa");
  const chapter = chapters.find(
    (c) => !items.some((item) => guideTerms(item.label + " " + item.instructions).includes(guideTerms(c[lang]))),
  )!;
  const input = screen.getByRole("searchbox");
  fireEvent.change(input, { target: { value: chapter[lang] } });
  const link = document.getElementById("guide-first-chapter")!;
  expect(link).toHaveAttribute(
    "href",
    "/reference/index.html?lang=" + lang + "&section=handbook&item=" + encodeURIComponent(chapter.id),
  );
  const click = vi.fn((event: Event) => event.preventDefault());
  link.addEventListener("click", click);
  fireEvent.keyDown(input, { key: "Enter" });
  expect(click).toHaveBeenCalledTimes(1);
});

it.each(locales)("moves through illustrated references in reading order without losing link parity (%s)", (lang) => {
  const { container } = show(lang, <GuideArt locale={lang} />);
  const links = container.querySelectorAll<HTMLAnchorElement>("ol a");
  const pins = container.querySelectorAll<HTMLAnchorElement>("a[data-pin]");
  const sections = ["handbook", "workflows", "api"];
  expect(pins).toHaveLength(sections.length);
  for (const [index, section] of sections.entries()) {
    const line = links[index]!;
    const pin = pins[index]!;
    expect(pin).toHaveAttribute("href", "/reference/index.html?lang=" + lang + "&section=" + section);
    expect(line).toHaveAttribute("href", pin.getAttribute("href"));
    expect(line).toHaveAccessibleName(pin.getAttribute("aria-label")!);
    fireEvent.pointerOver(line);
    expect(pin).toHaveAttribute("data-near", "true");
    fireEvent.pointerOut(line);
    expect(pin).not.toHaveAttribute("data-near");
  }
  const forward = lang === "fa" ? "ArrowLeft" : "ArrowRight";
  const back = lang === "fa" ? "ArrowRight" : "ArrowLeft";
  const [first, second, last] = [pins[0]!, pins[1]!, pins[2]!];
  act(() => first.focus());
  fireEvent.keyDown(first, { key: forward, isComposing: true });
  fireEvent.keyDown(first, { key: forward, shiftKey: true });
  expect(first).toHaveFocus();
  fireEvent.keyDown(first, { key: forward });
  expect(second).toHaveFocus();
  expect(links[1]).toHaveAttribute("data-active", "true");
  fireEvent.keyDown(second, { key: "End" });
  expect(last).toHaveFocus();
  fireEvent.keyDown(last, { key: forward });
  expect(first).toHaveFocus();
  fireEvent.keyDown(first, { key: back });
  expect(last).toHaveFocus();
  fireEvent.keyDown(last, { key: "Home" });
  expect(first).toHaveFocus();
});

it.each(locales)("the landing guide starts with one open step, and each step expands independently (%s)", (lang) => {
  const { container } = show(lang, <ProductGuide fa={lang === "fa"} />);
  const parts = container.querySelectorAll("details");
  expect([...parts].map((p) => p.open)).toEqual([true, false, false]);
  for (const part of parts) {
    const trigger = part.querySelector("summary")!;
    if (!part.open) fireEvent.click(trigger);
    expect(part.querySelector("p")).toBeVisible();
    fireEvent.click(trigger);
    expect(part.open).toBe(false);
  }
  expect(screen.getByRole("link")).toHaveAttribute("href", expect.stringMatching(/^\/[^/]/));
});

it.each(locales)("qualifies calendar conflicts, private links and room setup in %s", (lang) => {
  const fa = lang === "fa";
  const [availability, event, links] = features(fa);
  expect(availability.instructions).toContain(MESSAGES[lang].calendars.checkConflicts);
  expect(availability.instructions).toContain(fa ? "خالی" : "blank");
  expect(MESSAGES[lang].calendars.connectHint).toContain(fa ? "جداگانه" : "separately");
  expect(event.instructions).toContain(fa ? "مکان جلسه" : "meeting location");
  expect(MESSAGES[lang].eventTypes.roomHint).toContain(fa ? "چند بسته" : "multiple kits");
  expect(links.instructions).toContain(fa ? "یک‌بارمصرف" : "single-use");
  expect(links.instructions).toContain(fa ? "سه بار" : "three times");
  expect(links.instructions).toContain(fa ? "مهلت" : "deadline");
  expect(MESSAGES[lang].holidays.description).toContain(fa ? "منطقه" : "region");
  const { container } = show(lang, <ProductGuide fa={fa} />);
  const guide = container.querySelector(".product-guide")!;
  expect(guide).toHaveTextContent(fa ? "بستهٔ مصاحبه" : "interview kit");
  expect(guide).toHaveTextContent(fa ? "لینک مدیریت" : "management link");
  expect(guide).toHaveTextContent(fa ? "میلادی" : "Gregorian");
});

it.each(locales)("the feature menu exposes the localized handbook and live product routes (%s)", async (lang) => {
  const { container } = show(lang, <FeatureMenu />);
  const trigger = container.querySelector<HTMLButtonElement>(".feature-menu-trigger")!;
  fireEvent.keyDown(trigger, { key: "Enter" });
  const menu = await screen.findByRole("menu");
  const links = [...menu.querySelectorAll("a")].map((a) => a.getAttribute("href"));
  for (const item of features(lang === "fa")) expect(links).toContain(item.href);
  const reference = "/reference/index.html?lang=" + lang;
  for (const section of ["events", "workflows", "api", "handbook"]) {
    expect(links).toContain(reference + "&section=" + section);
  }
  for (const chapter of chapters) {
    const target = reference + "&section=handbook&item=" + encodeURIComponent(chapter.id);
    const row = [...menu.querySelectorAll("a")].find((a) => a.getAttribute("href") === target);
    expect(row).toHaveAccessibleName(chapter[lang]);
  }
  fireEvent.keyDown(menu, { key: "Escape" });
  expect(trigger).toHaveAttribute("aria-expanded", "false");
});
