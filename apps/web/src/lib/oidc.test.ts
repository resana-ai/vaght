import { describe, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));
vi.stubEnv("SESSION_SECRET", "test-session-secret-test-session-secret");
vi.stubEnv("OIDC_ISSUER", "http://core.test");
vi.stubEnv("OIDC_PUBLIC_ISSUER", "http://core.localhost:8080");

const { pkceChallenge, publicUrl, randomToken, safeReturnTo, seal, unseal } = await import("./oidc");

describe("Sign in with Resana, on the server", () => {
  it("only returns to a path of this site", () => {
    expect(safeReturnTo("/app/bookings?status=past")).toBe("/app/bookings?status=past");
    expect(safeReturnTo("//evil.example")).toBe("/app");
    expect(safeReturnTo("/\\evil.example")).toBe("/app");
    expect(safeReturnTo("https://evil.example")).toBe("/app");
    expect(safeReturnTo(null)).toBe("/app");
  });

  it("makes the RFC 7636 challenge of a verifier", async () => {
    // the example of RFC 7636 appendix B
    expect(await pkceChallenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk")).toBe(
      "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
    );
  });

  it("makes long random tokens", () => {
    const a = randomToken();
    expect(a.length).toBeGreaterThanOrEqual(43);
    expect(a).not.toBe(randomToken());
  });

  it("seals a value and refuses a tampered one", async () => {
    const sealed = await seal({ state: "s", verifier: "v", returnTo: "/app" });
    expect(await unseal(sealed)).toEqual({ state: "s", verifier: "v", returnTo: "/app" });
    const [payload] = sealed.split(".");
    expect(await unseal(`${payload}.AAAA`)).toBeNull();
    expect(await unseal(undefined)).toBeNull();
    expect(await unseal("nodot")).toBeNull();
  });

  it("shows the browser the public origin of Core, not the in-cluster one", () => {
    expect(publicUrl("http://core.test/oauth/authorize?x=1")).toBe("http://core.localhost:8080/oauth/authorize?x=1");
    expect(publicUrl("http://other.test/x")).toBe("http://other.test/x");
  });
});
