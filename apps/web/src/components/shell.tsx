"use client";

import { CopilotTasks } from "./copilot-tasks";

import { FeatureMenu } from "@/components/feature-menu";
import type { copilotContext } from "@/lib/copilot";
import { assistantHeader } from "@/lib/assistant-header";
import { AppShell, type NavSection } from "@resana/ui/app-shell";
import { Avatar } from "@resana/ui/avatar";
import { initials } from "@resana/ui/format";
import { Button } from "@resana/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@resana/ui/dropdown-menu";
import { LocaleSwitcher } from "@resana/ui/locale-switcher";
import { ThemeToggle } from "@resana/ui/theme";
import {
  BarChart3,
  CalendarCheck,
  CalendarClock,
  CalendarDays,
  Link2,
  ListChecks,
  LayoutDashboard,
  LogOut,
  Settings,
  Users,
  UsersRound,
} from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import type { ComponentProps, ReactNode } from "react";
import { CommandField, CommandPalette } from "@/components/command-palette";
import { Link, usePathname, useRouter } from "@/i18n/navigation";

function ShellLink({ href, ...props }: Omit<ComponentProps<typeof Link>, "href"> & { href: string }) {
  return <Link href={href as ComponentProps<typeof Link>["href"]} {...props} />;
}

/** The host console: today first, then bookings, event types, availability and calendars. */
export function Shell({
  brand,
  userName,
  copilot = null,
  canCoordinate = false,
  children,
}: {
  brand: ReactNode;
  userName: string;
  /** Core's copilot on the Resana Hire Stack; the command menu then also asks Resana assistant. */
  copilot?: ReturnType<typeof copilotContext>;
  /** Admins, recruiters and coordinators also see the team pages. */
  canCoordinate?: boolean;
  children: ReactNode;
}) {
  const t = useTranslations("shell");
  const locale = useLocale();
  const pathname = usePathname();
  const router = useRouter();
  const nav: NavSection[] = [
    {
      items: [
        { href: "/app", label: t("today"), icon: <LayoutDashboard />, exact: true },
        { href: "/app/bookings", label: t("bookings"), icon: <CalendarCheck /> },
        { href: "/app/event-types", label: t("eventTypes"), icon: <ListChecks /> },
        { href: "/app/availability", label: t("availability"), icon: <CalendarClock /> },
        { href: "/app/calendars", label: t("calendars"), icon: <CalendarDays /> },
        { href: "/app/links", label: t("links"), icon: <Link2 /> },
      ],
    },
    ...(canCoordinate
      ? [
          {
            title: t("team"),
            items: [
              { href: "/app/team/pools", label: t("pools"), icon: <UsersRound /> },
              { href: "/app/team/members", label: t("members"), icon: <Users /> },
            ],
          },
        ]
      : []),
    {
      items: [
        { href: "/app/reports", label: t("reports"), icon: <BarChart3 /> },
        { href: "/app/settings", label: t("settings"), icon: <Settings /> },
      ],
    },
  ];
  const pages = nav.flatMap((section) => section.items.map((item) => ({ href: item.href, label: item.label })));
  return (
    <>
      <AppShell
        brand={brand}
        nav={nav}
        pathname={pathname}
        linkComponent={ShellLink}
        navLabel={t("navigation")}
        topbarStart={<CommandField locale={locale} copilot={Boolean(copilot)} product="vaght" pathname={pathname} />}
        copilot={assistantHeader(copilot, locale)}
        banner={<CopilotTasks locale={locale} context={copilot} />}
        topbarEnd={
          <>
            <CommandField locale={locale} copilot={Boolean(copilot)} compact />
            <FeatureMenu />
            <LocaleSwitcher
              options={[
                { locale: "fa", href: pathname },
                { locale: "en", href: `/en${pathname}` },
              ]}
            />
            <ThemeToggle />
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="icon" aria-label={`${t("account")} · ${initials(userName)}`}>
                  <Avatar name={userName} size="sm" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent>
                <DropdownMenuLabel>{userName}</DropdownMenuLabel>
                <DropdownMenuSeparator />
                <form action="/api/auth/logout" method="post">
                  <DropdownMenuItem asChild>
                    <button type="submit" className="w-full">
                      <LogOut /> {t("signOut")}
                    </button>
                  </DropdownMenuItem>
                </form>
              </DropdownMenuContent>
            </DropdownMenu>
          </>
        }
      >
        {children}
      </AppShell>
      <CommandPalette
        url={copilot?.url ?? null}
        org={copilot?.org ?? null}
        product="vaght"
        pathname={pathname}
        locale={locale}
        links={pages}
        onNavigate={(href) => router.push(href as Parameters<typeof router.push>[0])}
      />
    </>
  );
}
