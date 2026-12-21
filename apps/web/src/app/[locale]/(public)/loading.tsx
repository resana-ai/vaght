import { LoadingScreen } from "@resana/ui/loading";
import { useTranslations } from "next-intl";

export default function Loading() {
  const t = useTranslations("common");
  return <LoadingScreen label={t("loading")} />;
}
