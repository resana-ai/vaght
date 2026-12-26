import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MESSAGES, renderUI } from "@/test/intl";

vi.mock("next-intl/server", () => ({
  getTranslations: async () => (key: string) => (key === "name" ? MESSAGES.fa.meta.name : key),
}));
const { Brand } = await import("./brand");

describe("the product's mark in the shell", () => {
  it("shows the name and, for a host, their page's name", async () => {
    renderUI(await Brand({ org: "نگار احمدی" }));
    expect(screen.getByText(MESSAGES.fa.meta.name)).toBeInTheDocument();
    expect(screen.getByText("نگار احمدی")).toBeInTheDocument();
  });

  it("shows only the name without one", async () => {
    render(await Brand({}));
    expect(screen.getByText(MESSAGES.fa.meta.name)).toBeInTheDocument();
  });
});
