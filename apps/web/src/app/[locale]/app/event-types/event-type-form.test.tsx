import { fireEvent, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { EventType } from "@/lib/types";
import { renderUI } from "@/test/intl";
import { eventTypeBody } from "./event-type-body";
import { EventTypeForm } from "./event-type-form";

vi.mock("next/navigation", async (original) => ({
  ...(await original<object>()),
  useRouter: () => ({ refresh: vi.fn() }),
}));
vi.mock("@/components/refine", () => ({ Refine: () => null }));

const access = { providers: {}, allowed: ["phone", "in_person", "custom"], meetReady: false, admin: true };
const saved = {
  id: "evt_1",
  version: 3,
  owner: "host",
  slug: "talk",
  title: "گفتگو",
  description: null,
  status: "active",
  durations: [25, 60],
  slot_step_min: 15,
  min_notice_min: 90,
  self_service_cutoff_min: 45,
  window_days: 30,
  buffer_before: 5,
  buffer_after: 10,
  daily_cap: 3,
  weekly_cap: null,
  require_phone_otp: false,
  requires_approval: true,
  allow_agent_bookings: false,
  stale_calendar_policy: "block",
  schedule_id: "sch_2",
  host_note: null,
  privacy_note: "محرمانه",
  contact_required: "email",
  locations: [
    { kind: "custom", label: null, address: "دفتر", url: null, map_url: null, phone_by: null },
    { kind: "phone", label: null, address: null, url: null, map_url: null, phone_by: "guest" },
  ],
  questions: [
    { id: "topic", label_fa: "موضوع", label_en: "Topic", type: "multi_choice", required: true, options: ["الف", "ب"] },
    { id: "q7", label_fa: "شرح", label_en: null, type: "text", required: false, options: [] },
  ],
} as unknown as EventType;

const show = (et?: EventType) =>
  renderUI(
    <EventTypeForm
      action={vi.fn()}
      access={access}
      et={et}
      schedules={
        [
          { id: "sch_1", name: "عادی" },
          { id: "sch_2", name: "عصر" },
        ] as never
      }
    />,
    "en",
  );
const sent = () => eventTypeBody(new FormData(document.querySelector("form") as HTMLFormElement));

it("sends back everything it was given: no place, question, option or minute is lost", () => {
  show(saved);
  const body = sent() as unknown as Record<string, unknown>;
  for (const key of [
    "durations",
    "locations",
    "questions",
    "min_notice_min",
    "self_service_cutoff_min",
    "buffer_before",
    "buffer_after",
    "daily_cap",
    "weekly_cap",
    "requires_approval",
    "allow_agent_bookings",
    "stale_calendar_policy",
    "schedule_id",
    "privacy_note",
    "contact_required",
    "window_days",
  ] as const)
    expect(body[key], key).toEqual(saved[key]);
});

it("adds a question with options; a removed question's id is not used again", () => {
  show(saved);
  fireEvent.click(screen.getAllByRole("button", { name: "Remove question" })[1]!);
  fireEvent.click(screen.getByRole("button", { name: "Add a question" }));
  fireEvent.change(screen.getAllByRole("textbox", { name: /Question text/ })[1]!, { target: { value: "شهر" } });
  fireEvent.change(screen.getAllByRole("combobox", { name: "Kind of answer" })[1]!, { target: { value: "choice" } });
  for (const city of ["تهران", "شیراز"]) {
    fireEvent.change(screen.getAllByRole("textbox", { name: /New option/ })[1]!, { target: { value: city } });
    fireEvent.click(screen.getAllByRole("button", { name: /Add option/ })[1]!);
  }
  const { questions } = sent();
  expect(questions.map((q) => q.label_fa)).toEqual(["موضوع", "شهر"]);
  expect(["topic", "q7"]).not.toContain(questions[1]!.id);
  expect(questions[1]!.options).toEqual(["تهران", "شیراز"]);
});

it("offers other lengths in Persian digits, four at most and one at least", () => {
  show();
  const other = screen.getByRole("textbox", { name: "Another length" });
  const add = screen.getByRole("button", { name: "Add" });
  fireEvent.change(other, { target: { value: "۴۰" } });
  fireEvent.click(add);
  expect(sent().durations).toEqual([30, 40]);
  fireEvent.change(other, { target: { value: "700" } });
  fireEvent.click(add);
  expect(screen.getByRole("alert").textContent).toContain("480");
  fireEvent.click(screen.getByRole("button", { name: "40 min" }));
  fireEvent.click(screen.getByRole("button", { name: "30 min" }));
  expect(sent().durations).toEqual([30]);
});

it("keeps an unaccepted duration and keyboard focus when a choice must be removed first", () => {
  show();
  const other = screen.getByRole("textbox", { name: "Another length" });
  const toggle = (n: number) => fireEvent.click(screen.getByRole("button", { name: `${n} min` }));
  [15, 45, 60].forEach(toggle);
  fireEvent.change(other, { target: { value: "۷۵" } });
  fireEvent.keyDown(other, { key: "Enter" });
  expect(sent().durations).toEqual([15, 30, 45, 60]);
  expect(other).toHaveValue("۷۵");
  expect(other).toHaveAttribute("aria-describedby", screen.getByRole("alert").id);
  expect(other).toHaveFocus();
  toggle(15);
  fireEvent.keyDown(other, { key: "Enter" });
  expect(sent().durations).toEqual([30, 45, 60, 75]);
  expect(other).toHaveValue("");
  screen.getByRole("button", { name: "75 min" }).focus();
  toggle(75);
  expect(other).toHaveFocus();
  fireEvent.change(other, { target: { value: "5e1" } });
  fireEvent.keyDown(other, { key: "Enter" });
  expect(other).toHaveAttribute("aria-invalid", "true");
  fireEvent.keyDown(other, { key: "Escape" });
  expect(other).toHaveValue("");
  expect(other).toHaveAttribute("aria-invalid", "false");
  expect(sent().durations).toEqual([30, 45, 60]);
});

it("does not assign a removed question ID after reopening an edit", () => {
  show({ ...saved, questions: [] });
  fireEvent.click(screen.getByRole("button", { name: "Add a question" }));
  const first = sent().questions[0]!.id;
  expect(first).toMatch(/^q_[a-f0-9]{24}$/);
  expect(first).not.toBe("q1");
});

it("keeps an unlisted schedule, a non-preset interval and an address-only third place", () => {
  const locations: EventType["locations"] = [
    { kind: "in_person", address: "Head office" },
    { kind: "phone", phone_by: "guest" },
    { kind: "custom", label: "Branch", address: "Second office", map_url: "https://example.org/map" },
  ];
  show({ ...saved, locations, slot_step_min: 25, schedule_id: "sch_92" });
  const body = sent();
  expect(body.schedule_id).toBe("sch_92");
  expect(body.slot_step_min).toBe(25);
  expect(body.locations[2]).toMatchObject(locations[2]!);
  expect(screen.getByDisplayValue("Second office")).toBeVisible();
  expect(document.querySelector("form")!.checkValidity()).toBe(true);
});

it("remembers each place separately while comparing meeting options, including cleared values", () => {
  show({ ...saved, locations: [{ kind: "custom", label: "Old", url: "https://example.org/old" }] });
  const enter = (name: string, value: string) =>
    fireEvent.change(document.querySelector(`[name="${name}"]`)!, { target: { value } });
  const choose = (name: RegExp) => fireEvent.click(screen.getByRole("radio", { name }));
  enter("location_label", "Design review");
  enter("address", "اتاق ۳");
  enter("url", "https://example.org/new");
  enter("map_url", "https://example.org/map");
  choose(/Phone call/);
  expect(sent().locations[0]).toMatchObject({ label: null, url: null, address: null, map_url: null });
  enter("phone_by", "guest");
  choose(/Custom link or address/);
  expect(sent().locations[0]).toEqual({
    kind: "custom",
    label: "Design review",
    address: "اتاق ۳",
    url: "https://example.org/new",
    map_url: "https://example.org/map",
    phone_by: null,
  });
  enter("url", "");
  enter("location_label", "");
  choose(/Phone call/);
  expect(sent().locations[0]).toMatchObject({ kind: "phone", phone_by: "guest", url: null });
  choose(/Custom link or address/);
  expect(sent().locations[0]).toMatchObject({ url: null, label: null });
});

it("keeps an alternative place draft only on its own row and submits only the active kind", () => {
  show(saved);
  const choose = (value: string) =>
    fireEvent.change(screen.getByRole("combobox", { name: /Kind of place/ }), { target: { value } });
  choose("in_person");
  fireEvent.change(screen.getAllByRole("textbox", { name: /Map link/ })[1]!, {
    target: { value: "https://example.org/map" },
  });
  choose("phone");
  expect(sent().locations[1]).toEqual(saved.locations[1]);
  choose("in_person");
  expect(sent().locations[1]).toMatchObject({ kind: "in_person", map_url: "https://example.org/map" });
  fireEvent.click(screen.getByRole("button", { name: "Remove this place" }));
  expect(sent().locations).toEqual([saved.locations[0]]);
});

it("asks for a distinct guest choice when a new primary place duplicates an alternative", () => {
  show(saved);
  const form = document.querySelector("form")!;
  fireEvent.click(screen.getByRole("radio", { name: /Phone call/ }));
  const alternative = screen.getByRole("combobox", { name: /Kind of place/ });
  expect(alternative).toHaveAttribute("aria-invalid", "true");
  expect(form.checkValidity()).toBe(false);
  alternative.focus();
  fireEvent.change(alternative, { target: { value: "custom" } });
  expect(alternative).toHaveFocus();
  expect(alternative).not.toHaveAttribute("aria-invalid", "true");
  const address = screen.getByRole("textbox", { name: /Address or link/ });
  fireEvent.change(address, { target: { value: "Conference room" } });
  expect(form.checkValidity()).toBe(true);
  expect(sent().locations.map((location) => location.kind)).toEqual(["phone", "custom"]);
});

it("allows a title edit on an existing duplicate without silently discarding a place", () => {
  const phone = saved.locations[1]!;
  const locations = [
    { ...phone, label: "First" },
    { ...phone, label: "Second" },
  ];
  show({ ...saved, locations });
  fireEvent.change(document.querySelector('[name="title"]')!, { target: { value: "Revised interview" } });
  expect(screen.getByText("This place is listed twice.")).toBeVisible();
  expect(document.querySelector("form")!.checkValidity()).toBe(true);
  expect(sent()).toMatchObject({ title: "Revised interview", locations });
});

it("lets a host explicitly replace expired Meet with a permitted Teams link and preserve the rest", () => {
  const et = { ...saved, locations: [{ ...saved.locations[0]!, kind: "meet" as const }, saved.locations[1]!] };
  renderUI(
    <EventTypeForm
      action={vi.fn()}
      access={{
        ...access,
        allowed: ["meet", "teams", "phone"],
        providers: { google: true, teams: true },
        calendarCheck: { label: "Team calendar", result: "reconnect", lastSynced: null, zone: "UTC" },
      }}
      et={et}
      schedules={[]}
    />,
    "en",
  );
  expect(screen.getByRole("radio", { name: /Google Meet/ })).toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: /Use a Microsoft Teams link/ }));
  const url = "https://teams.microsoft.com/meet/1234567890";
  fireEvent.change(screen.getByRole("textbox", { name: /Meeting link/ }), { target: { value: url } });
  const next = sent();
  expect(next.locations[0]).toMatchObject({ kind: "teams", url });
  expect(next.locations[1]).toEqual(saved.locations[1]);
  expect(next.questions).toEqual(saved.questions);
});
