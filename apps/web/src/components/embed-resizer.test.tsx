import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { EmbedResizer } from "./embed-resizer";

describe("the embedded widget", () => {
  it("tells the host's page how tall it is, so the iframe never scrolls inside itself", () => {
    const post = vi.spyOn(window.parent, "postMessage").mockImplementation(() => undefined);
    const { unmount } = render(<EmbedResizer id="emb_1" />);
    expect(post).toHaveBeenCalledWith(expect.objectContaining({ type: "vaght:height", id: "emb_1" }), "*");
    unmount();
  });
});
