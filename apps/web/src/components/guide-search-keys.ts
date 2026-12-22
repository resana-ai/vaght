"use client";

import { type KeyboardEvent as InputKey, useEffect, useRef } from "react";

/** Only the guide handles its shortcut. Typing and open menus keep their own keystrokes. */
export function useGuideSearch(query: string, clear: () => void, choose: () => HTMLElement | null) {
  const field = useRef<HTMLInputElement>(null);
  const source = useRef<HTMLElement | null>(null);
  const result = useRef<HTMLElement | null>(null);
  const trigger = useRef<HTMLElement | null>(null);

  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if (
        event.defaultPrevented ||
        event.isComposing ||
        event.altKey ||
        event.metaKey ||
        event.ctrlKey ||
        !(event.target instanceof HTMLElement) ||
        event.target.closest(
          'input,textarea,select,[contenteditable],dialog,[role="dialog"],[role="menu"],[role="listbox"]',
        )
      )
        return;
      if (event.key === "Escape" && result.current?.contains(event.target)) {
        event.preventDefault();
        result.current = null;
        (trigger.current?.isConnected ? trigger.current : field.current)?.focus();
        trigger.current = null;
      } else if (event.key === "/" && field.current) {
        event.preventDefault();
        source.current = event.target === document.body ? null : event.target;
        result.current = null;
        field.current.focus();
        field.current.select();
      }
    }
    document.addEventListener("keydown", shortcut);
    return () => document.removeEventListener("keydown", shortcut);
  }, []);

  function open(target: HTMLElement | null, from: HTMLElement | null = field.current) {
    trigger.current = from;
    result.current = target;
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: "nearest", behavior: "instant" });
  }

  function onKeyDown(event: InputKey<HTMLInputElement>) {
    if (event.nativeEvent.isComposing || event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey)
      return;
    if (event.key === "Escape") {
      event.preventDefault();
      result.current = null;
      if (query) clear();
      else if (source.current?.isConnected) {
        source.current.focus();
        source.current = null;
      }
    } else if (event.key === "Enter") {
      event.preventDefault();
      open(choose());
    }
  }

  return { field, onKeyDown, open };
}

/** Match Arabic and Persian keyboard variants and avoid splitting half-space words. */
export function guideTerms(value: string) {
  return value
    .toLowerCase()
    .replaceAll("ي", "ی")
    .replaceAll("ك", "ک")
    .replace(/[\s\u200c]+/g, " ")
    .trim();
}
