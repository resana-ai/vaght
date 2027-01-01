"use client";

import { Monitor, Moon, Sun } from "lucide-react";
import { useEffect, useSyncExternalStore } from "react";
import { Button } from "./button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from "./dropdown-menu";
import { useUI } from "./provider";

export type ThemePreference = "light" | "dark" | "system";

export const THEME_COOKIE = "resana_theme";

/**
 * Inline script for <head>: applies the saved theme before first paint (no flash of the wrong theme).
 * The server already renders data-theme for explicit choices; this resolves "system".
 */
export const themeScript = `(function(){try{var m=document.cookie.match(/(?:^|; )${THEME_COOKIE}=(light|dark|system)/);var p=m?m[1]:"dark";var d=p==="dark"||(p==="system"&&matchMedia("(prefers-color-scheme: dark)").matches);document.documentElement.dataset.theme=d?"dark":"light";}catch(e){}})();`;

const changed = "resana:theme-change";
let temporary: ThemePreference | undefined;

function saved(): ThemePreference | undefined {
  try {
    const value = document.cookie
      .split("; ")
      .find((item) => item.startsWith(THEME_COOKIE + "="))
      ?.split("=")[1];
    if (value === "system" || value === "dark" || value === "light") return value;
  } catch {
    // An embedded or private document can disallow even reading cookies.
  }
  return undefined;
}

function subscribe(refresh: () => void) {
  window.addEventListener(changed, refresh);
  window.addEventListener("pageshow", refresh);
  return () => {
    window.removeEventListener(changed, refresh);
    window.removeEventListener("pageshow", refresh);
  };
}

function paint(pref: ThemePreference) {
  const dark = pref === "dark" || (pref === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}

function apply(pref: ThemePreference) {
  paint(pref);
  try {
    document.cookie = `${THEME_COOKIE}=${pref}; path=/; max-age=31536000; samesite=lax`;
  } catch {
    // Keep this choice in the current document when persistence is unavailable.
  }
  temporary = saved() === pref ? undefined : pref;
  window.dispatchEvent(new Event(changed));
}

/** Light / dark / system menu. Remembers the choice in a cookie so the server renders it next time. */
export function ThemeToggle({ initial = "dark" }: { initial?: ThemePreference }) {
  const { t } = useUI();
  const pref = useSyncExternalStore(subscribe, () => temporary ?? saved() ?? initial, () => initial);

  useEffect(() => {
    if (pref !== "system") return;
    const media = matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => paint("system");
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, [pref]);

  const Icon = pref === "dark" ? Moon : pref === "light" ? Sun : Monitor;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" aria-label={t("theme")}>
          <Icon />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        onCloseAutoFocus={(event) => {
          // The exit animation can outlast the next tap. Keep the newly focused control.
          const menu = event.target;
          if (!(menu instanceof HTMLElement)) return;
          const { activeElement, body, documentElement } = menu.ownerDocument;
          if (
            activeElement &&
            activeElement !== body &&
            activeElement !== documentElement &&
            !menu.contains(activeElement)
          ) {
            event.preventDefault();
          }
        }}
      >
        <DropdownMenuRadioGroup
          value={pref}
          onValueChange={(value) => {
            const next = value as ThemePreference;
            apply(next);
          }}
        >
          <DropdownMenuRadioItem value="light">
            <Sun /> {t("themeLight")}
          </DropdownMenuRadioItem>
          <DropdownMenuRadioItem value="dark">
            <Moon /> {t("themeDark")}
          </DropdownMenuRadioItem>
          <DropdownMenuRadioItem value="system">
            <Monitor /> {t("themeSystem")}
          </DropdownMenuRadioItem>
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
