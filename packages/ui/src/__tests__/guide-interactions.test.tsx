import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { type Device, devices, deviceScene, productGuide, products } from "../iso/devices";
import { renderScene } from "../iso/engine";
import { IsoFigure, type IsoStep } from "../iso/figure";
import { IsoPicture } from "../iso/picture";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const destinations: IsoStep[] = [
  { id: "handbook", label: "Handbook", description: "Read the guide", href: "/guide", icon: () => null },
  { id: "workflows", label: "Tasks", description: "Review the steps", href: "/tasks", icon: () => null },
  { id: "api", label: "API", description: "See requests", href: "/reference", icon: () => null },
];

function motion(reduced: boolean) {
  vi.useFakeTimers();
  const query = Object.assign(new EventTarget(), { matches: reduced });
  vi.stubGlobal("matchMedia", () => query);
  return query;
}

function tick() {
  act(() => { vi.advanceTimersByTime(38); });
}

function guide() {
  const { container, unmount } = render(
    <IsoFigure
      scene={productGuide("fori")}
      steps={destinations}
      label="Workspace tour"
      hint="Choose a step"
      renderLink={(step) => <a href={step.href}>{step.label}</a>}
    />,
  );
  const section = screen.getByRole("group", { name: "Workspace tour" });
  const buttons = within(section).getAllByRole("button");
  const svg = container.querySelector("svg")!;
  const pin = (id: string) => svg.querySelector<SVGGElement>(`[data-part="${id}"][data-i]`)!;
  return { buttons, svg, pin, unmount };
}

describe("illustrated product guides", () => {
  it("draws every device with finite geometry and one projected piece per solid", () => {
    for (const name of Object.keys(devices) as Device[]) {
      const scene = deviceScene([name]);
      const rendered = renderScene(scene);
      expect(rendered, name).toContain(`data-part="${name}"`);
      expect(rendered, name).not.toMatch(/NaN|Infinity|undefined/);
      expect(rendered.match(/class="iso-piece"/g)?.length, name).toBe(
        scene.parts.reduce((n, part) => n + part.solids.length, 0),
      );
      expect(scene.parts[1]!.pin?.every(Number.isFinite), name).toBe(true);
    }
  });

  it("keeps stable route names when the product artwork changes", () => {
    const guides = new Set<string>();
    for (const product of Object.keys(products)) {
      const scene = productGuide(product);
      expect(scene.parts.slice(1, 4).map((part) => part.id)).toEqual(destinations.map((d) => d.id));
      const svg = renderScene(scene);
      for (const item of destinations) expect(svg).toContain(`data-part="${item.id}"`);
      guides.add(svg);
    }
    expect(guides.size).toBe(Object.keys(products).length);
    expect(productGuide("constructor")).toEqual(productGuide("unregistered"));
  });

  it("distinguishes multiple instances of the same object and caps a row at four", () => {
    const scene = deviceScene(["a", "b", "c", "d", "e"].map((id) => ({ id, device: "board" as const })));
    const items = scene.parts.slice(1);
    expect(items.map((p) => p.id)).toEqual(["a", "b", "c", "d"]);
    expect(new Set(items.map((p) => p.pin?.join("/"))).size).toBe(4);
    expect(renderScene(scene)).not.toContain('data-part="e"');
  });

  it.each(["ltr", "rtl"])("cycles with arrow keys in %s and offers the same links without the drawing", (direction) => {
    motion(true);
    const { buttons, pin } = guide();
    for (const button of buttons) button.style.direction = direction;
    const first = buttons[0]!;
    const next = buttons[1]!;
    act(() => first.focus());
    fireEvent.keyDown(first, { key: direction === "ltr" ? "ArrowLeft" : "ArrowRight" });
    expect(buttons[2]).toHaveFocus();
    act(() => first.focus());
    fireEvent.keyDown(first, { key: direction === "ltr" ? "ArrowRight" : "ArrowLeft" });
    expect(next).toHaveFocus();
    expect(first).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(next);
    expect(next).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByText("Review the steps")).toHaveAttribute("aria-live", "polite");
    for (const item of destinations) {
      const link = screen.getByRole("link", { name: item.label });
      expect(link).toHaveAttribute("href", item.href);
      act(() => link.focus());
      expect(link.closest("li")).toHaveAttribute("data-active", "true");
      expect(pin(item.id)).toHaveAttribute("data-near");
      expect(screen.getByText(item.description!)).toBeVisible();
      act(() => link.blur());
    }
    expect(screen.getByText("Review the steps")).toBeVisible();
  });

  it("previews on hover and selects on touch without navigating or moving reduced-motion geometry", () => {
    motion(true);
    const { buttons, pin, svg } = guide();
    tick();
    const geometry = () => [...svg.querySelectorAll("path")].map((path) => path.getAttribute("d"));
    const before = geometry();
    fireEvent.pointerEnter(buttons[1]!);
    expect(screen.getByText("Review the steps")).toBeVisible();
    fireEvent.pointerLeave(buttons[1]!);
    expect(screen.getByText("Read the guide")).toBeVisible();
    fireEvent.pointerMove(pin("api"), { clientX: 50, clientY: 20 });
    expect(pin("api")).toHaveAttribute("data-near");
    fireEvent.pointerDown(pin("api"), { pointerType: "touch", button: 0 });
    fireEvent.pointerUp(pin("api"), { pointerType: "touch", button: 0 });
    expect(buttons[2]).toHaveAttribute("aria-pressed", "true");
    expect(pin("api")).not.toHaveAttribute("data-near");
    fireEvent.keyDown(buttons[2]!, { key: "ArrowLeft", shiftKey: true });
    tick();
    expect(geometry()).toEqual(before);
    expect(screen.getByText("See requests")).toBeVisible();
    expect(screen.getAllByRole("link")).toHaveLength(3);
  });

  it("restores the original view on a motion preference change and removes listeners on unmount", () => {
    const media = motion(false);
    const { buttons, svg, pin, unmount } = guide();
    const path = pin("api").querySelector("path")!;
    const home = path.getAttribute("d");
    fireEvent.keyDown(buttons[1]!, { key: "ArrowRight", shiftKey: true });
    tick();
    expect(path.getAttribute("d")).not.toBe(home);
    media.matches = true;
    media.dispatchEvent(new Event("change"));
    tick();
    expect(path.getAttribute("d")).toBe(home);
    const element = pin("api");
    unmount();
    fireEvent.pointerMove(element, { clientX: 80 });
    expect(svg.getAttribute("data-part")).not.toBe("api");
    expect(vi.getTimerCount()).toBe(0);
  });

  it("treats dragging and cancellation differently from a click, and uses the latest callbacks", () => {
    motion(false);
    const oldPress = vi.fn();
    const onPress = vi.fn();
    const onHover = vi.fn();
    const scene = deviceScene(["board", "search"]);
    const view = render(<IsoPicture scene={scene} onPress={oldPress} />);
    view.rerender(
      <IsoPicture scene={scene} active="board" onPress={onPress} onHover={onHover}>
        <span data-pin="search">Find</span>
      </IsoPicture>,
    );
    const svg = view.container.querySelector("svg")!;
    const part = svg.querySelector('[data-part="board"][data-key]')!;
    const capture = vi.fn();
    Object.defineProperty(svg, "setPointerCapture", { value: capture });
    fireEvent.pointerMove(part, { clientX: 50 });
    expect(onHover).toHaveBeenCalledWith("board");
    fireEvent.pointerDown(part, { pointerId: 9, button: 0, clientX: 50 });
    fireEvent.pointerMove(part, { pointerId: 9, clientX: 120 });
    tick();
    expect(capture).toHaveBeenCalledWith(9);
    expect(svg).toHaveAttribute("data-turning");
    fireEvent.pointerUp(part, { pointerId: 9, clientX: 120 });
    expect(svg).not.toHaveAttribute("data-turning");
    fireEvent.pointerDown(part, { button: 0 });
    fireEvent.pointerCancel(part);
    expect(onPress).not.toHaveBeenCalled();
    fireEvent.pointerDown(part, { button: 0 });
    fireEvent.pointerUp(part);
    expect(onPress).toHaveBeenCalledExactlyOnceWith("board");
    expect(oldPress).not.toHaveBeenCalled();
    fireEvent.pointerLeave(svg);
    expect(onHover).toHaveBeenLastCalledWith(null);
  });
});
