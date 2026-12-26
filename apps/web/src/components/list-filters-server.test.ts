import { expect, it } from "vitest";
import { listQuery } from "./list-filters-server";

it("forwards the entire search box value and a long page cursor", () => {
  const q = "کار".repeat(33);
  const cursor = "p".repeat(240);
  expect(listQuery({ q, cursor })).toEqual({ q, cursor });
});

it("keeps a long title-sort cursor intact while limiting the search text", () => {
  const text = "q".repeat(410);
  const cursor = "eyJ0aXRsZSI6".repeat(110) + "Q==";
  expect(listQuery({ q: text, cursor: [cursor, "ignored"], sort: "title" })).toEqual({
    q: text.slice(0, 100),
    cursor,
    sort: "title",
  });
});
