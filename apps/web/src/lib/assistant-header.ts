import type { copilotContext } from "./copilot";

/** Only a server-checked membership may supply this link. Core still asks for review. */
export function assistantHeader(context: ReturnType<typeof copilotContext>, locale: string) {
  if (!context) return undefined;
  const url = new URL(context.url);
  const lang = locale === "fa" ? "fa" : "en";
  url.search = new URLSearchParams({
    org: context.org,
    lang,
    playbook: "vaght_calendar",
    guidance: "actions",
  }).toString();
  return {
    href: url.href,
    label: lang === "fa" ? "دستیار هوشمند رسانا" : "Resana AI assistant",
  };
}
