import { Badge } from "@resana/ui/badge";
import { Card } from "@resana/ui/card";
import { Field } from "@resana/ui/field";
import { Input } from "@resana/ui/input";
import { NativeSelect } from "@resana/ui/select";
import { PageHeader } from "@resana/ui/page-header";
import { Progress } from "@resana/ui/progress";
import { SectionTitle } from "@resana/ui/section-title";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { ActionButton, ActionForm, SubmitButton } from "@/components/action-form";
import { DateTimeField } from "@/components/date-time-field";
import { Link } from "@/i18n/navigation";
import { formatter } from "@/lib/format";
import { tehranWallClock } from "@/lib/tz";
import type { Pool } from "@/lib/types";
import { get } from "@/lib/v";
import { addMember, approveNoBusy, createPool, removeMember, updateMember, updatePool } from "../actions";

type Props = { params: Promise<{ locale: string }> };
interface Fair {
  pool_id: string;
  total: number;
  members: {
    host_id: string;
    bookings: number;
    target: number;
    deviation: number;
  }[];
}
interface Member {
  user_id: string;
  name: string;
  host_id: string | null;
  calendar_ready: boolean;
  time_zone: string | null;
}

export default async function PoolsPage({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations("team");
  const f = formatter(locale);
  const [{ items: pools }, { items: people }] = await Promise.all([
    get<{ items: Pool[] }>("/v1/pools"),
    get<{ items: Member[] }>("/v1/org/members"),
  ]);
  const fairness = new Map(
    (await Promise.all(pools.map((p) => get<Fair>(`/v1/pools/${p.id}/fairness`)))).map((x) => [x.pool_id, x]),
  );
  const hosts = people.filter((m) => m.host_id);
  return (
    <>
      <PageHeader title={t("pools")} description={t("poolsDescription")} />
      <div className="space-y-6">
        {pools.map((p) => {
          const fair = fairness.get(p.id);
          const inPool = new Set(p.members.map((m) => m.host_id));
          return (
            <Card key={p.id} className="space-y-4 p-5">
              <ActionForm action={updatePool}>
                <input type="hidden" name="id" value={p.id} />
                <input type="hidden" name="version" value={p.version} />
                <div className="grid items-end gap-3 sm:grid-cols-3">
                  <Field label={t("poolName")}>
                    <Input name="name" defaultValue={p.name} required />
                  </Field>
                  <Field label={t("strategy")}>
                    <NativeSelect name="strategy" defaultValue={p.strategy}>
                      {(["balanced", "max_availability", "priority"] as const).map((s) => (
                        <option key={s} value={s}>
                          {t(`strategies.${s}`)}
                        </option>
                      ))}
                    </NativeSelect>
                  </Field>
                  <SubmitButton variant="outline">{t("save")}</SubmitButton>
                </div>
              </ActionForm>
              <ul className="divide-y divide-line">
                {p.members.map((m) => {
                  const row = fair?.members.find((x) => x.host_id === m.host_id);
                  return (
                    <li key={m.host_id} className="space-y-2 py-3">
                      <div className="flex flex-wrap items-center gap-3">
                        <span className="min-w-0 flex-1 font-medium">
                          {m.display_name}
                          <span className="ms-2 text-sm font-normal text-muted">{m.time_zone}</span>
                        </span>
                        {m.no_busy ? (
                          <Badge tone="warning">{t("noBusy")}</Badge>
                        ) : (
                          <Badge tone="success" dot>
                            {t("ready")}
                          </Badge>
                        )}
                        {m.no_busy && !m.no_busy_approved ? (
                          <ActionButton
                            size="sm"
                            variant="outline"
                            action={approveNoBusy}
                            fields={{ pool_id: p.id, host_id: m.host_id }}
                          >
                            {t("approveNoBusy")}
                          </ActionButton>
                        ) : null}
                        {row ? (
                          <span className="w-56 text-sm">
                            <Progress
                              value={fair && fair.total ? Math.round((row.bookings / fair.total) * 100) : 0}
                              label={`${f.number(row.bookings)} / ${f.number(Math.round(row.target))}`}
                            />
                          </span>
                        ) : null}
                      </div>
                      {m.paused_until && (
                        <Link
                          className="inline-flex text-sm font-medium underline underline-offset-4"
                          href={`/app/team/pools/${p.id}/leave-review/${m.host_id}`}
                          prefetch={false}
                        >
                          {t("coverage")} · {m.display_name}
                        </Link>
                      )}
                      <ActionForm action={updateMember}>
                        <input type="hidden" name="pool_id" value={p.id} />
                        <input type="hidden" name="host_id" value={m.host_id} />
                        <div className="flex flex-wrap items-end gap-3">
                          <Field label={t("weight")}>
                            <Input
                              name="weight"
                              ltr
                              type="number"
                              min={1}
                              max={10}
                              defaultValue={m.weight}
                              className="w-20"
                            />
                          </Field>
                          <Field label={t("priority")}>
                            <Input
                              name="priority"
                              ltr
                              type="number"
                              min={1}
                              max={5}
                              defaultValue={m.priority}
                              className="w-20"
                            />
                          </Field>
                          <Field label={t("dailyCap")}>
                            <Input
                              name="daily_cap"
                              ltr
                              type="number"
                              min={1}
                              defaultValue={m.daily_cap ?? ""}
                              className="w-24"
                            />
                          </Field>
                          <Field label={t("weeklyCap")}>
                            <Input
                              name="weekly_cap"
                              ltr
                              type="number"
                              min={1}
                              defaultValue={m.weekly_cap ?? ""}
                              className="w-24"
                            />
                          </Field>
                          <Field label={t("pausedUntil")}>
                            <DateTimeField
                              name="paused_until"
                              defaultValue={m.paused_until ? tehranWallClock(m.paused_until) : ""}
                            />
                          </Field>
                          <SubmitButton size="sm" variant="outline">
                            {t("save")}
                          </SubmitButton>
                          <ActionButton
                            size="sm"
                            variant="danger-ghost"
                            action={removeMember}
                            fields={{ pool_id: p.id, host_id: m.host_id }}
                          >
                            {t("remove")}
                          </ActionButton>
                        </div>
                      </ActionForm>
                    </li>
                  );
                })}
              </ul>
              <ActionForm action={addMember} reset>
                <input type="hidden" name="pool_id" value={p.id} />
                <div className="grid items-end gap-3 sm:grid-cols-4">
                  <Field label={t("addMember")}>
                    <NativeSelect name="host_id" required>
                      {hosts
                        .filter((h) => !inPool.has(h.host_id ?? ""))
                        .map((h) => (
                          <option key={h.host_id} value={h.host_id ?? ""}>
                            {h.name}
                          </option>
                        ))}
                    </NativeSelect>
                  </Field>
                  <Field label={t("weight")}>
                    <Input name="weight" ltr type="number" min={1} max={10} defaultValue={1} />
                  </Field>
                  <Field label={t("dailyCap")} optional>
                    <Input name="daily_cap" ltr type="number" min={1} />
                  </Field>
                  <SubmitButton variant="outline">{t("add")}</SubmitButton>
                </div>
              </ActionForm>
            </Card>
          );
        })}
        <Card className="p-5">
          <SectionTitle className="mb-3 font-semibold">{t("newPool")}</SectionTitle>
          <ActionForm action={createPool} reset>
            <div className="grid items-end gap-3 sm:grid-cols-3">
              <Field label={t("poolName")} required>
                <Input name="name" required />
              </Field>
              <Field label={t("strategy")}>
                <NativeSelect name="strategy">
                  {(["balanced", "max_availability", "priority"] as const).map((s) => (
                    <option key={s} value={s}>
                      {t(`strategies.${s}`)}
                    </option>
                  ))}
                </NativeSelect>
              </Field>
              <SubmitButton>{t("create")}</SubmitButton>
            </div>
          </ActionForm>
        </Card>
      </div>
    </>
  );
}
