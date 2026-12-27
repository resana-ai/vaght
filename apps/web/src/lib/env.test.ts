import { afterEach, expect, it, vi } from "vitest";

vi.mock("@vercel/otel", () => ({ registerOTel: () => undefined }));

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
  vi.resetModules();
});

async function start(ENVIRONMENT: string, APP_URL?: string, SESSION_SECRET?: string) {
  vi.resetModules();
  for (const [name, value] of Object.entries({ ENVIRONMENT, APP_URL, SESSION_SECRET, NEXT_RUNTIME: "nodejs" }))
    vi.stubEnv(name, value);
  vi.spyOn(process, "exit").mockImplementation(() => undefined as never); // the server ends; the test goes on
  await (await import("@/instrumentation")).register();
}

const OWN = "s".repeat(40);

it("asks for Core review when signing in to the main app", async () => {
  vi.stubEnv("OIDC_SCOPES", undefined);
  const requested = (await import("./env")).env().OIDC_SCOPES.split(" ");
  expect(requested).toEqual(expect.arrayContaining(["core.agents:write", "core.approvals:write"]));
  expect(requested.filter((scope) => scope === "core.approvals:write")).toHaveLength(1);
});

it("preserves an installation's explicit scope restriction", async () => {
  const restricted = "openid profile core.ai:use core.agents:write";
  vi.stubEnv("OIDC_SCOPES", restricted);
  expect((await import("./env")).env().OIDC_SCOPES).toEqual(restricted);
});

it("does not start in production with a development secret, a short one or none", async () => {
  await expect(start("production", "https://product.test")).rejects.toThrow("SESSION_SECRET");
  expect(process.exit).toHaveBeenCalledWith(1);
  await expect(start("production", "https://product.test", "dev-only-session-secret-dev-only-session")).rejects.toThrow(
    "SESSION_SECRET",
  );
  await expect(start("production", "https://product.test", "short")).rejects.toThrow("SESSION_SECRET");
  await expect(start("production", "https://product.test", OWN)).resolves.toBeUndefined();
});

it("does not start in production without its public https address", async () => {
  await expect(start("production", undefined, OWN)).rejects.toThrow("APP_URL");
  await expect(start("production", "http://product.test", OWN)).rejects.toThrow("APP_URL");
});

it("treats a public address as production even when the environment is not named", async () => {
  await expect(start("", "https://product.test")).rejects.toThrow("SESSION_SECRET");
  await expect(start("", "http://localhost:3000")).resolves.toBeUndefined();
});
