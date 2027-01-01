"use client";

import { IntegrationMark } from "@/components/integration-mark";
import { formatter } from "@/lib/format";
import { Field } from "@resana/ui/field";
import { Input } from "@resana/ui/input";
import { CalendarDays, Camera, Check, Headphones, Link2, MapPin, Phone, UsersRound, Video } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import {
  availability,
  isVideo,
  jitsiOrigin,
  locationKinds,
  roomUrl,
  type MeetingAccess,
  type Place,
} from "@/lib/meeting-locations";
import type { LocationOption } from "@/lib/types";

const icons = {
  meet: CalendarDays,
  jitsi: Video,
  zoom_managed: Camera,
  zoom: Camera,
  teams: UsersRound,
  sohbat: Headphones,
  in_person: MapPin,
  phone: Phone,
  custom: Link2,
};

type Props = {
  access: MeetingAccess;
  value: Place;
  onChange: (place: Place) => void;
  existing?: LocationOption;
  enteredUrl: string;
  onUrl: (url: string) => void;
};

export function LocationPicker({ access, value, onChange, existing, enteredUrl, onUrl }: Props) {
  const t = useTranslations("eventTypes");
  const calendar = useTranslations("calendars");
  const locale = useLocale();
  const prefix = locale === "en" ? "/en" : "";
  const check = access.calendarCheck;
  const alternatives = (["teams", "zoom"] as const).filter((place) => availability(place, access) === "ready");
  const status = availability(value, access);
  const external = value === "zoom" || value === "teams";
  const invalid = external && enteredUrl.trim() && !roomUrl(value, enteredUrl.trim());
  const [drafts, setDrafts] = useState<Partial<Record<Place, Partial<LocationOption>>>>({});
  const details = { ...(existing?.kind === value ? existing : {}), ...drafts[value] };
  const edit = (patch: Partial<LocationOption>) =>
    setDrafts((all) => ({ ...all, [value]: { ...all[value], ...patch } }));
  const base = jitsiOrigin(access.providers.jitsi_base_url);
  return (
    <fieldset className="grid min-w-0 gap-4 border-y border-line py-5">
      <legend className="pe-2 font-semibold">{t("place")}</legend>
      <div className="grid grid-cols-2 gap-2 lg:grid-cols-3">
        {locationKinds.map((place) => {
          const Icon = icons[place];
          const state = availability(place, access);
          const note =
            state === "restricted"
              ? t("restricted")
              : state === "disabled"
                ? t("unavailable")
                : state === "setup"
                  ? t("needsAccess")
                  : place === "zoom" || place === "teams"
                    ? t("supplyUrl")
                    : isVideo(place)
                      ? t("automaticRoom")
                      : t("available");
          return (
            <label
              key={place}
              className="relative grid min-w-0 cursor-pointer gap-1 rounded-lg border border-line p-3 has-checked:border-current has-checked:bg-surface-2 has-focus-visible:outline-2"
            >
              <input
                className="sr-only"
                type="radio"
                name="location_kind"
                value={place}
                checked={value === place}
                onChange={() => onChange(place)}
              />
              <span className="flex items-center gap-2 text-sm font-semibold">
                <IntegrationMark
                  provider={place}
                  fallback={<Icon size={16} strokeWidth={1.6} aria-hidden className="shrink-0" />}
                />
                <span>{t(`kinds.${place}`)}</span>
                {value === place && <Check className="ms-auto shrink-0" size={14} aria-hidden />}
              </span>
              <span className="text-xs leading-5 text-muted">{note}</span>
            </label>
          );
        })}
      </div>
      <div aria-live="polite" className="space-y-1 text-sm leading-6 text-muted">
        {status === "restricted" ? (
          <>
            <p>{t("blockedHint")}</p>
            {access.admin && (
              <a className="underline" href={prefix + "/app/team/page"} target="_blank" rel="noopener noreferrer">
                {t("policyLink")}
              </a>
            )}
          </>
        ) : status === "disabled" ? (
          <p>
            {value === "jitsi"
              ? t("jitsiDisabled")
              : value === "zoom_managed"
                ? access.team
                  ? t("zoomTeam")
                  : t("zoomSetup")
                : t("providerOff")}
          </p>
        ) : value === "zoom_managed" ? (
          <p>{t("zoomReady")}</p>
        ) : value === "meet" ? (
          <>
            {check && (
              <div className="space-y-1">
                <p className="font-semibold text-ink">
                  Google Calendar · <bdi>{check.label}</bdi>
                </p>
                <p>{calendar(`checkResults.${check.result}`)}</p>
                {check.lastSynced && (
                  <p className="text-xs">
                    {calendar("lastSync")} ·{" "}
                    <time dateTime={check.lastSynced}>
                      {formatter(locale, { tz: check.zone }).dateTime(check.lastSynced)}
                    </time>{" "}
                    · <bdi dir="ltr">{check.zone}</bdi>
                  </p>
                )}
              </div>
            )}
            {access.meetReady ? (
              <p>{calendar("meetAvailable")}</p>
            ) : (
              <>
                {(!check || check.result === "passed") && <p>{calendar("meetNeedsSetup")}</p>}
                <div className="flex flex-wrap gap-3 pt-2">
                  <a
                    href={prefix + "/app/calendars"}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="underline underline-offset-4"
                  >
                    {calendar(check?.result === "reconnect" ? "reconnect" : "meetSettings")}
                  </a>
                  {alternatives.map((place) => (
                    <button
                      key={place}
                      type="button"
                      className="inline-flex min-h-9 items-center gap-2 rounded-control border border-line px-3 hover:bg-surface-2"
                      onClick={() => onChange(place)}
                    >
                      <IntegrationMark provider={place} size={16} />
                      {calendar(place === "teams" ? "useTeams" : "useZoom")}
                    </button>
                  ))}
                </div>
              </>
            )}
          </>
        ) : value === "jitsi" && base ? (
          <p>
            {t("jitsiReady")}{" "}
            <bdi className="break-all font-medium" dir="ltr">
              {base}
            </bdi>
          </p>
        ) : value === "sohbat" ? (
          <p>{t("roomHint")}</p>
        ) : external ? (
          <p>{t("providedPrivacy")}</p>
        ) : null}
      </div>
      <div className="grid gap-4 sm:grid-cols-2" key={value}>
        <Field label={t("placeLabel")} optional>
          <Input
            name="location_label"
            maxLength={80}
            value={details.label ?? ""}
            onChange={(e) => edit({ label: e.target.value })}
          />
        </Field>
        {external ? (
          <Field
            required
            label={t("joinAddress")}
            error={invalid ? t("invalidLink") : undefined}
            hint={value === "zoom" ? t("zoomHint") : t("teamsHint")}
          >
            <Input
              name="url"
              ltr
              type="url"
              required
              autoComplete="off"
              spellCheck={false}
              placeholder={value === "zoom" ? "https://zoom.us/j/…" : "https://teams.microsoft.com/meet/…"}
              value={enteredUrl}
              onChange={(event) => onUrl(event.target.value)}
              maxLength={500}
            />
          </Field>
        ) : !isVideo(value) && value !== "phone" ? (
          <>
            <Field label={t("address")} optional>
              <Input
                name="address"
                maxLength={300}
                value={details.address ?? ""}
                onChange={(e) => edit({ address: e.target.value })}
              />
            </Field>
            <Field label={t("link")} optional hint={t("linkHint")}>
              <Input
                name="url"
                ltr
                type="url"
                maxLength={500}
                value={enteredUrl}
                onChange={(e) => onUrl(e.target.value)}
              />
            </Field>
            <Field label={t("mapLink")} optional>
              <Input
                name="map_url"
                ltr
                type="url"
                maxLength={300}
                value={details.map_url ?? ""}
                onChange={(e) => edit({ map_url: e.target.value })}
              />
            </Field>
          </>
        ) : value === "phone" ? (
          <Field label={t("caller")}>
            <select
              name="phone_by"
              value={details.phone_by ?? "host"}
              onChange={(e) => edit({ phone_by: e.target.value as "host" | "guest" })}
              className="rounded-lg border border-line bg-surface p-2 text-sm"
            >
              <option value="host">{t("hostCalls")}</option>
              <option value="guest">{t("guestCalls")}</option>
            </select>
          </Field>
        ) : null}
      </div>
    </fieldset>
  );
}
