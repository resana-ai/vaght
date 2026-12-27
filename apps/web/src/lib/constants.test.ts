import { describe, expect, it } from "vitest";
import { BRAND_ID, ORG_COOKIE, OIDC_COOKIE, PRODUCT, REFRESH_COOKIE, SESSION_COOKIE } from "./constants";

describe("names this product owns", () => {
  it("prefixes every cookie with the product, never Core's names", () => {
    for (const name of [SESSION_COOKIE, REFRESH_COOKIE, ORG_COOKIE, OIDC_COOKIE]) {
      expect(name.startsWith("vaght_")).toBe(true);
      expect(name.startsWith("resana_")).toBe(false); // cookies ignore ports: Core's would be overwritten
    }
  });

  it("uses its own brand art", () => {
    expect(PRODUCT).toBe("vaght");
    expect(BRAND_ID).toBe("vaght");
  });
});
