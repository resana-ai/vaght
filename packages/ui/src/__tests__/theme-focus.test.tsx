import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";
import { UIProvider } from "../provider";
import { ThemeToggle } from "../theme";

function setup() {
  render(
    <UIProvider locale="en">
      <ThemeToggle initial="dark" />
      <details>
        <summary>Onboarding</summary>
        <a href="/en/docs">Product guide</a>
      </details>
    </UIProvider>,
  );
  return screen.getByRole("button", { name: "Theme" });
}

it("keeps focus on the disclosure opened while the theme menu is closing", async () => {
  const toggle = setup();
  const summary = screen.getByText("Onboarding");
  await userEvent.click(toggle);
  fireEvent.click(await screen.findByRole("menuitemradio", { name: "Light" }));
  summary.focus();
  fireEvent.click(summary);
  // The menu restores focus in a later task after it unmounts.
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(document.documentElement.dataset.theme).toBe("light");
  expect(screen.queryByRole("menu")).toBeNull();
  expect(summary).toHaveFocus();
  expect(screen.getByRole("link", { name: "Product guide" })).toBeVisible();
});

it("returns focus to the trigger on Escape and on keyboard selection", async () => {
  const user = userEvent.setup();
  const toggle = setup();
  toggle.focus();
  await user.keyboard("{Enter}");
  expect(await screen.findByRole("menuitemradio", { name: "Light" })).toBeVisible();
  await user.keyboard("{Escape}");
  await waitFor(() => expect(toggle).toHaveFocus());
  await user.keyboard("{Enter}");
  await waitFor(() => expect(screen.getByRole("menuitemradio", { name: "Light" })).toHaveFocus());
  await user.keyboard("{Enter}");
  await waitFor(() => expect(toggle).toHaveFocus());
  expect(document.documentElement.dataset.theme).toBe("light");
});
