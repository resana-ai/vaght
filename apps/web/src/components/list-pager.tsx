import { Button } from "@resana/ui/button";
import { ChevronLeft } from "lucide-react";
import { AppLink } from "./app-link";

/** Next page and back to the first one, as plain links that keep the filters. */
export function ListPager({
  fa,
  path,
  params,
  next,
}: {
  fa: boolean;
  path: string;
  params: Record<string, string | undefined>;
  next?: string | null;
}) {
  const keep = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) if (value && name !== "cursor") keep.set(name, value);
  if (!next && !params.cursor) return null;
  const first = keep.toString();
  if (next) keep.set("cursor", next);
  return (
    <nav aria-label={fa ? "صفحه‌ها" : "Pages"} className="flex items-center justify-between gap-3 py-4">
      {params.cursor ? (
        <Button asChild variant="ghost" size="sm">
          <AppLink href={path + (first ? `?${first}` : "")}>{fa ? "صفحهٔ اول" : "First page"}</AppLink>
        </Button>
      ) : (
        <span />
      )}
      {next ? (
        <Button asChild variant="outline" size="sm">
          <AppLink href={`${path}?${keep}`}>
            {fa ? "صفحهٔ بعد" : "Next page"}
            <ChevronLeft aria-hidden className="ltr:rotate-180" />
          </AppLink>
        </Button>
      ) : null}
    </nav>
  );
}
