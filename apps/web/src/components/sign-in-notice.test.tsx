import { render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { SignInNotice } from "./sign-in-notice";

afterEach(() => window.history.replaceState(null, "", "/"));

it("tells somebody that signing in did not work, and nobody else", () => {
  const { container, unmount } = render(<SignInNotice fa />);
  expect(container).toBeEmptyDOMElement();
  unmount();
  window.history.replaceState(null, "", "/?auth=failed");
  const { rerender } = render(<SignInNotice fa />);
  expect(screen.getByText("ورود انجام نشد")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "تلاش دوباره برای ورود" })).toHaveAttribute(
    "href",
    "/api/auth/login?retry=fa",
  );
  rerender(<SignInNotice fa={false} />);
  expect(screen.getByText("Signing in did not work")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Retry sign-in" })).toHaveAttribute("href", "/api/auth/login?retry=en");
});
