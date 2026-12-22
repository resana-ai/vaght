import Image from "next/image";
import type { ReactNode } from "react";

const files = new Map([
  ["google", "google-calendar"],
  ["meet", "google-meet"],
  ["microsoft", "outlook"],
  ["outlook", "outlook"],
  ["jitsi", "jitsi"],
  ["zoom", "zoom"],
  ["zoom_managed", "zoom"],
  ["teams", "teams"],
  ["sohbat", "sohbat"],
]);

/** The adjacent translated name labels this provider. Always load the artwork locally. */
export function IntegrationMark({
  provider,
  size = 20,
  fallback = null,
}: {
  provider?: string;
  size?: number;
  fallback?: ReactNode;
}) {
  const file = provider && files.get(provider);
  if (!file) return fallback;
  return (
    <Image
      unoptimized
      src={`/integrations/${file}.svg`}
      width={size}
      height={size}
      alt=""
      aria-hidden="true"
      className={`inline-block shrink-0 align-middle object-contain ${file === "jitsi" || file === "sohbat" ? "rounded bg-white p-0.5" : ""}`}
    />
  );
}
