import { io } from "next/cache";
import { LoadingScreen } from "@resana/ui/loading";
import { redirect } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { type ReactNode, Suspense } from "react";
import { Brand } from "@/components/brand";
import { Shell } from "@/components/shell";
import { copilotContext } from "@/lib/copilot";
import { getMe } from "@/lib/session";

async function SignedIn({ children }: { children: ReactNode }) {
  // Load the authenticated host and their current schedule only for this request.
  await io();
  const me = await getMe();
  if (!me) redirect("/api/auth/refresh");
  return (
    <Shell
      brand={<Brand org={me.host?.display_name ?? null} />}
      userName={me.host?.display_name ?? ""}
      copilot={copilotContext(me.org_id, me.orgs)}
      canCoordinate={me.can_coordinate}
    >
      {children}
    </Shell>
  );
}

export default async function AppLayout({
  children,
  params,
}: {
  children: ReactNode;
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("common");
  return (
    <Suspense fallback={<LoadingScreen label={t("loading")} />}>
      <SignedIn>{children}</SignedIn>
    </Suspense>
  );
}
