import { beforeEach, describe, expect, it, vi } from "vitest";

const refresh = vi.fn();
const redirect = vi.fn((to: string) => {
  throw new Error(`redirect:${to}`);
});
vi.mock("server-only", () => ({}));
vi.mock("next/cache", () => ({ refresh }));
vi.mock("next/navigation", () => ({ redirect }));
vi.mock("next-intl/server", () => ({ getTranslations: async () => (key: string) => `errors.${key}` }));

const { idempotency, settle } = await import("./actions");

beforeEach(() => {
  refresh.mockClear();
  redirect.mockClear();
});

describe("turning an API answer into what a form shows", () => {
  it("refreshes the page's data after a success", async () => {
    expect(await settle({ ok: true, status: 200, data: { id: 1 } }, "ذخیره شد")).toEqual({
      ok: true,
      data: { id: 1 },
      message: "ذخیره شد",
    });
    expect(refresh).toHaveBeenCalled();
  });

  it("keeps the problem's title and the message of each field", async () => {
    const result = await settle({
      ok: false,
      status: 422,
      problem: {
        type: "t",
        title: "اطلاعات نامعتبر",
        status: 422,
        code: "validation_error",
        errors: [
          { loc: ["body", "slug"], msg: "taken" },
          { loc: ["body"], msg: "" },
        ],
      },
    });
    expect(result).toEqual({
      ok: false,
      error: {
        status: 422,
        title: "اطلاعات نامعتبر",
        detail: undefined,
        code: "validation_error",
        fields: { slug: "taken" },
      },
    });
    expect(refresh).not.toHaveBeenCalled();
  });

  it("falls back to the generic title and signs in again when the session is gone", async () => {
    expect(await settle({ ok: false, status: 500 })).toMatchObject({
      ok: false,
      error: { title: "errors.genericTitle" },
    });
    await expect(settle({ ok: false, status: 401 })).rejects.toThrow("redirect:/api/auth/refresh");
  });

  it("repeats the key the form rendered with, so a double submit is one request", () => {
    const form = new FormData();
    form.set("_idem", "same-key");
    expect(idempotency(form)).toEqual({ "Idempotency-Key": "same-key" });
    expect(idempotency()["Idempotency-Key"]).toMatch(/[0-9a-f-]{36}/);
  });
});
