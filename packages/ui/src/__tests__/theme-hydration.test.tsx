import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { hydrateRoot } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { UIProvider } from "../provider";
import { ThemeToggle } from "../theme";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  document.cookie = "resana_theme=; path=/; max-age=0";
  delete document.documentElement.dataset.theme;
});

it("hydrates the server icon before reflecting a saved system preference", async () => {
  const media = Object.assign(new EventTarget(), { matches: true });
  vi.stubGlobal("matchMedia", () => media);
  const app = <UIProvider locale="en"><ThemeToggle initial="dark" /></UIProvider>;
  const node = document.createElement("div");
  node.innerHTML = renderToString(app);
  expect(node.querySelector(".lucide-moon")).toBeTruthy();
  document.cookie = "resana_theme=system; path=/";
  const recover = vi.fn();
  const root = await act(() => hydrateRoot(node, app, { onRecoverableError: recover }));
  expect(recover).not.toHaveBeenCalled();
  expect(node.querySelector(".lucide-monitor")).toBeTruthy();
  media.dispatchEvent(new Event("change"));
  expect(document.documentElement.dataset.theme).toBe("dark");
  media.matches = false;
  media.dispatchEvent(new Event("change"));
  expect(document.documentElement.dataset.theme).toBe("light");
  expect(document.cookie).toContain("resana_theme=system");
  await act(() => root.unmount());
});

it("keeps the theme menu usable and synchronized when cookies are disabled", async () => {
  const unavailable = () => { throw new DOMException("Storage disabled"); };
  vi.spyOn(document, "cookie", "get").mockImplementation(unavailable);
  vi.spyOn(document, "cookie", "set").mockImplementation(unavailable);
  render(<UIProvider locale="fa"><ThemeToggle /><ThemeToggle /></UIProvider>);
  const user = userEvent.setup();
  await user.click(screen.getAllByRole("button", { name: "پوسته" })[0]!);
  await user.click(await screen.findByRole("menuitemradio", { name: /روشن/ }));
  expect(document.documentElement.dataset.theme).toBe("light");
  expect(document.querySelectorAll("button .lucide-sun")).toHaveLength(2);
});
