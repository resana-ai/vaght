"use client";

import { useEffect } from "react";

/** Tells the embedding page how tall the widget is, so the iframe never scrolls inside itself. */
export function EmbedResizer({ id }: { id: string }) {
  useEffect(() => {
    const send = () =>
      parent.postMessage({ type: "vaght:height", id, height: document.documentElement.scrollHeight }, "*");
    const observer = new ResizeObserver(send);
    observer.observe(document.body);
    send();
    return () => observer.disconnect();
  }, [id]);
  return null;
}
