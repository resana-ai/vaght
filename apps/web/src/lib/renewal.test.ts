// @vitest-environment node
import { afterEach, describe, expect, it, vi } from "vitest";
import { shareRenewal } from "./renewal";

describe("renewal store settings", () => {
  afterEach(() => vi.unstubAllEnvs());

  it("uses the process-local exchange when both deployment settings are empty", async () => {
    vi.stubEnv("RESANA_RENEWAL_REDIS_URL", "");
    vi.stubEnv("RESANA_RENEWAL_SECRET", "");
    const exchange = vi.fn(async () => null);
    await expect(shareRenewal("local-example", exchange)).resolves.toBeNull();
    expect(exchange).toHaveBeenCalledOnce();
  });

  it.each([
    ["redis://127.0.0.1:1", ""],
    ["", "x".repeat(32)],
    ["redis://127.0.0.1:1", "short"],
  ])("rejects incomplete replica settings before any exchange", async (url, value) => {
    vi.stubEnv("RESANA_RENEWAL_REDIS_URL", url);
    vi.stubEnv("RESANA_RENEWAL_SECRET", value);
    const exchange = vi.fn(async () => null);
    await expect(shareRenewal("example", exchange)).rejects.toThrow("Incomplete renewal store configuration");
    expect(exchange).not.toHaveBeenCalled();
  });
});
