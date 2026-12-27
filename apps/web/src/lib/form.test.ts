import { describe, expect, it } from "vitest";
import { flag, int, latin, list, rials, text } from "./form";

function form(entries: Record<string, string | string[]>): FormData {
  const data = new FormData();
  for (const [name, value] of Object.entries(entries)) for (const v of [value].flat()) data.append(name, v);
  return data;
}

describe("reading a form the way people type it in Iran", () => {
  it("trims text and treats empty as missing", () => {
    expect(text(form({ a: "  نگار  " }), "a")).toBe("نگار");
    expect(text(form({ a: "   " }), "a")).toBeUndefined();
    expect(text(form({}), "a")).toBeUndefined();
  });

  it("reads a switch", () => {
    expect(flag(form({ on: "on" }), "on")).toBe(true);
    expect(flag(form({ on: "true" }), "on")).toBe(true);
    expect(flag(form({}), "on")).toBe(false);
  });

  it("turns Persian and Arabic digits and separators into a number", () => {
    expect(latin("۱٬۲۳۴ ۵۶")).toBe("123456");
    expect(latin("٠٩٣٥")).toBe("0935");
    expect(int(form({ n: "۶۰" }), "n")).toBe(60);
    expect(int(form({ n: "12,500" }), "n")).toBe(12500);
    expect(int(form({ n: "abc" }), "n")).toBeUndefined();
    expect(int(form({}), "n")).toBeUndefined();
  });

  it("converts toman to rials for the API", () => {
    expect(rials(form({ p: "۱٬۵۰۰٬۰۰۰" }), "p")).toBe(15_000_000);
    expect(rials(form({}), "p")).toBeUndefined();
  });

  it("lists the non-empty values of a repeated field", () => {
    expect(list(form({ x: ["a", "", "b"] }), "x")).toEqual(["a", "b"]);
  });
});
