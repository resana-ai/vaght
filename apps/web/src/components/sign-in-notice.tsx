"use client";

import { Alert } from "@resana/ui/alert";
import { useSyncExternalStore } from "react";

const never = () => () => undefined;
const failed = () => new URLSearchParams(window.location.search).get("auth") === "failed";

/** Somebody was sent back here because signing in did not work: say so. Read in the browser, so the page stays cacheable. */
export function SignInNotice({ fa }: { fa: boolean }) {
  if (!useSyncExternalStore(never, failed, () => false)) return null;
  return (
    <Alert tone="danger" className="my-5" title={fa ? "ورود انجام نشد" : "Signing in did not work"}>
      {fa ? "چند لحظه بعد یک بار دیگر تلاش کنید." : "Wait a moment and try once more."}
      <a
        className="flex min-h-11 w-fit items-center font-semibold underline underline-offset-4"
        href={fa ? "/api/auth/login?retry=fa" : "/api/auth/login?retry=en"}
        referrerPolicy="no-referrer"
      >
        {fa ? "تلاش دوباره برای ورود" : "Retry sign-in"}
      </a>
    </Alert>
  );
}
