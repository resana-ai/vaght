import { afterEach, expect, it, vi } from "vitest";
import { assistantHeader } from "./assistant-header";
import { copilotContext } from "./copilot";

afterEach(() => vi.unstubAllEnvs());

it("offers no handoff for a missing membership or an untrusted endpoint", () => {
  for (const target of [
    "http://outside.invalid/copilot",
    "https://core.invalid/copilot?role=x",
    "https://core.invalid/copilot#private",
  ]) {
    vi.stubEnv("RESANA_COPILOT_URL", target);
    expect(assistantHeader(copilotContext("org_a", ["org_a"]), "en")).toBeUndefined();
  }
  vi.stubEnv("RESANA_COPILOT_URL", "https://core.invalid/copilot");
  expect(assistantHeader(copilotContext("org_b", ["org_a"]), "fa")).toBeUndefined();
});

it.each(["en", "fa"])("limits the %s header to the current organisation and a reviewable task", (lang) => {
  vi.stubEnv("RESANA_COPILOT_URL", "https://core.invalid/copilot");
  const entry = assistantHeader(copilotContext("org_active", [{ id: "org_active" }]), lang);
  expect(entry?.href).toBe(
    `https://core.invalid/copilot?org=org_active&lang=${lang}&playbook=vaght_calendar&guidance=actions`,
  );
});
