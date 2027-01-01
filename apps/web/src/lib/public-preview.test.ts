import { expect, it } from "vitest";
import { publicPreviewPath } from "./public-preview";

it.each([
  ["en", "/cedarworks", "/en/cedarworks"],
  ["fa", "/cedarworks", "/cedarworks"],
  ["en", "/en/cedarworks", "/en/cedarworks"],
  ["en", "/engineering", "/en/engineering"],
  ["en", "https://example.org/cedarworks", "https://example.org/cedarworks"],
  ["en", "//example.org/cedarworks", "//example.org/cedarworks"],
])("opens View page in %s without rewriting other origins or existing prefixes (%s)", (locale, page, expected) => {
  expect(publicPreviewPath(locale, page)).toBe(expected);
});
