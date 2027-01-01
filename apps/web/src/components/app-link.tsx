import type { ComponentProps, ReactNode } from "react";
import { Link } from "@/i18n/navigation";

type Href = ComponentProps<typeof Link>["href"];

/** Locale-aware link that takes any app path as a string (dynamic ids, query strings). */
export function AppLink({ href, ...props }: Omit<ComponentProps<typeof Link>, "href"> & { href: string }) {
  return <Link href={href as Href} {...props} />;
}

export function crumbLink(crumb: { href: string }, children: ReactNode) {
  return (
    <AppLink href={crumb.href} className="rounded-sm hover:text-fg">
      {children}
    </AppLink>
  );
}
