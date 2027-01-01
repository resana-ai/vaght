import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BookingFlow } from "./booking-flow";
import { MESSAGES, renderUI } from "@/test/intl";
import type { PublicEventType } from "@/lib/types";

const eventType: PublicEventType = {
  id: "evt_1",
  slug: "consult",
  title: "مشاوره",
  description: null,
  kind: "one_on_one",
  durations: [60],
  locations: [{ kind: "custom", label: "لینک" }],
  questions: [],
  require_phone_otp: false,
  requires_approval: false,
  contact_required: "any",
  privacy_note: null,
  paid: false,
  accent: null,
  host: {
    display_name: "نگار احمدی",
    username: "negar",
    headline: null,
    time_zone: "Asia/Tehran",
  },
  time_zone: "Asia/Tehran",
};

const missing: string[] = [];
const calls: { url: string; init?: RequestInit }[] = [];
const queued: Response[] = []; // answers a test wants the next booking POST to give first

function api(url: string, init?: RequestInit): Response {
  calls.push({ url, init });
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
  if (url.includes("tz=America%2FLos_Angeles")) {
    if (url.includes("/days?"))
      return json({
        days: [
          {
            date: "2026-10-02",
            date_jalali: "1405-07-10",
            slots: 1,
            holiday: null,
          },
        ],
        next_available: null,
      });
    if (url.includes("/slots?"))
      return json({
        stale: false,
        days: [
          {
            date: "2026-10-02",
            slots: [
              {
                start: "2026-10-03T06:00:00Z",
                end: "2026-10-03T07:00:00Z",
                local: "23:00",
                host_local: "09:30",
              },
            ],
          },
        ],
      });
  }
  if (url.includes("/days?")) {
    return json({
      days: [
        {
          date: "2026-10-03",
          date_jalali: "1405-07-11",
          slots: 3,
          holiday: null,
        },
        {
          date: "2026-10-04",
          date_jalali: "1405-07-12",
          slots: 0,
          holiday: { kind: "official", title: "تعطیل", tentative: false },
        },
      ],
      next_available: "2026-10-03T07:00:00Z",
    });
  }
  if (url.includes("/slots?")) {
    return json({
      stale: false,
      days: [
        {
          date: "2026-10-03",
          slots: [
            {
              start: "2026-10-03T06:00:00Z",
              end: "2026-10-03T07:00:00Z",
              local: "08:00",
              host_local: "09:30",
            },
          ],
        },
      ],
    });
  }
  if (url.endsWith("/slot-reservations")) return json({ id: "srv_1", expires_in: 300 }, 201);
  if ((url.endsWith("/bookings") || url.endsWith("/reschedule")) && queued.length) return queued.shift() as Response;
  if (url.endsWith("/otp")) return json({ otp_id: "otp_1", destination: "+98935***2233", channel: "sms" }, 201);
  if (url.endsWith("/bookings") || url.endsWith("/reschedule")) {
    return json(
      {
        id: "bkg_1",
        status: "confirmed",
        start: "2026-10-03T06:00:00Z",
        end: "2026-10-03T07:00:00Z",
        display: {
          guest: "شنبه ۱۱ مهر ۱۴۰۵، ساعت ۰۸:۰۰",
          host: "۰۹:۳۰",
          both: "",
        },
        location: {
          kind: "custom",
          label: "لینک",
          url: "https://meet.example/negar",
        },
        manage_url: "http://vaght.localhost:3500/b/TOKEN",
      },
      201,
    );
  }
  return json({});
}

beforeEach(() => {
  missing.length = 0;
  calls.length = 0;
  queued.length = 0;
  vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-10-01T06:00:00Z") });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => api(String(url), init)),
  );
  vi.spyOn(Intl.DateTimeFormat.prototype, "resolvedOptions").mockReturnValue({
    timeZone: "Europe/Berlin",
  } as Intl.ResolvedDateTimeFormatOptions);
  vi.spyOn(console, "error").mockImplementation((message: unknown) => {
    if (String(message).includes("MISSING_MESSAGE")) missing.push(String(message));
  });
  localStorage.clear();
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("the guest's three steps", () => {
  it("offers a calendar retry for a lost response and a slot retry for malformed data", async () => {
    const request = vi.mocked(fetch);
    request.mockRejectedValueOnce(new TypeError("offline"));
    renderUI(<BookingFlow eventType={eventType} lang="en" />, "en");
    const retry = () => screen.findByRole("button", { name: MESSAGES.en.errors.retry });
    await userEvent.click(await retry());
    const day = await screen.findByRole("button", { name: /Saturday 3 October/ });
    await waitFor(() => expect(day).toBeEnabled());
    request.mockResolvedValueOnce(new Response("unavailable", { status: 503 }));
    await userEvent.click(day);
    await userEvent.click(await retry());
    expect(await screen.findByRole("button", { name: /08:00/ })).toBeEnabled();
    expect(calls.some((c) => c.init?.method === "POST")).toBe(false);
  });

  it("never offers times from yesterday under the newly selected date", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(
      Response.json({
        days: ["2026-10-03", "2026-10-04"].map((date) => ({ date, slots: 1, holiday: null })),
      }),
    );
    renderUI(<BookingFlow eventType={eventType} lang="en" />, "en");
    const first = await screen.findByRole("button", { name: /Saturday 3 October/ });
    await waitFor(() => expect(first).toBeEnabled());
    await userEvent.click(first);
    expect(await screen.findByRole("button", { name: /08:00/ })).toBeEnabled();
    vi.mocked(fetch).mockImplementationOnce(() => new Promise(() => {}));
    await userEvent.click(screen.getByRole("button", { name: /Sunday 4 October/ }));
    expect(screen.queryByRole("button", { name: /08:00/ })).toBeNull();
    expect(screen.getByText(MESSAGES.en.common.loading)).toBeVisible();
  });

  it("keeps the contact fields and retries only on request when the code could not be sent", async () => {
    const t = MESSAGES.en.book;
    renderUI(<BookingFlow eventType={{ ...eventType, require_phone_otp: true }} lang="en" />, "en");
    const day = await screen.findByRole("button", { name: /Saturday 3 October/ });
    await waitFor(() => expect(day).toBeEnabled());
    await userEvent.click(day);
    await userEvent.click(await screen.findByRole("button", { name: /08:00/ }));
    const phone = screen.getByLabelText(new RegExp("^" + t.phone));
    await userEvent.type(phone, "09351112233");
    vi.mocked(fetch).mockRejectedValueOnce(new TypeError("offline"));
    await userEvent.click(screen.getByRole("button", { name: t.sendCode }));
    await screen.findByText(t.otpFailed);
    expect(phone).toHaveValue("09351112233");
    expect(screen.getByRole("button", { name: t.confirm })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: t.sendCode }));
    await screen.findByText(/98935\*\*\*2233/);
    await userEvent.clear(phone);
    expect(screen.queryByText(/98935\*\*\*2233/)).toBeNull();
    expect(screen.getByRole("button", { name: t.confirm })).toBeDisabled();
  });

  it("keeps an interrupted code check separate from a wrong code and ignores a stale success", async () => {
    const t = MESSAGES.en.book;
    renderUI(<BookingFlow eventType={{ ...eventType, require_phone_otp: true }} lang="en" />, "en");
    const day = await screen.findByRole("button", { name: /Saturday 3 October/ });
    await waitFor(() => expect(day).toBeEnabled());
    await userEvent.click(day);
    await userEvent.click(await screen.findByRole("button", { name: /08:00/ }));
    const phone = screen.getByLabelText(new RegExp("^" + t.phone));
    await userEvent.type(phone, "09351112233");
    await userEvent.click(screen.getByRole("button", { name: t.sendCode }));
    const code = await screen.findByLabelText(/98935\*\*\*2233/);
    vi.mocked(fetch).mockRejectedValueOnce(new TypeError("offline"));
    await userEvent.type(code, "12345");
    expect(await screen.findByText(t.otpUnavailable)).toBeVisible();
    expect(screen.queryByText(t.otpWrong)).toBeNull();
    await userEvent.clear(code);
    let complete!: (response: Response) => void;
    vi.mocked(fetch).mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          complete = resolve;
        }),
    );
    await userEvent.type(code, "56789");
    await userEvent.clear(phone);
    await act(async () => complete(Response.json({ otp_token: "late" })));
    expect(screen.queryByText(t.phoneConfirmed)).toBeNull();
    expect(screen.getByRole("button", { name: t.confirm })).toBeDisabled();
  });
  it("opens in the guest's own zone and calendar, not the host's", async () => {
    renderUI(<BookingFlow eventType={eventType} lang="fa" />);
    await waitFor(() => expect(screen.getByLabelText(MESSAGES.fa.book.timeZone)).toHaveValue("Europe/Berlin"));
    expect(screen.getByLabelText(MESSAGES.fa.book.calendar)).toHaveValue("jalali"); // Persian reads Jalali
    await waitFor(() => expect(calls.some((c) => c.url.includes("tz=Europe%2FBerlin"))).toBe(true));
    expect(missing).toEqual([]);
  });

  it("reads Gregorian in English and remembers a changed zone", async () => {
    renderUI(<BookingFlow eventType={eventType} lang="en" />, "en");
    await waitFor(() => expect(screen.getByLabelText(MESSAGES.en.book.calendar)).toHaveValue("gregorian"));
    await userEvent.selectOptions(screen.getByLabelText(MESSAGES.en.book.timeZone), "America/Toronto");
    expect(localStorage.getItem("vaght:tz")).toBe("America/Toronto");
  });

  it("books: a day, a time in both zones, the form, the confirmation with the manage link", async () => {
    renderUI(<BookingFlow eventType={eventType} lang="fa" />);
    const day = await screen.findByRole("button", { name: /۱۱ مهر/ });
    await waitFor(() => expect(day).toBeEnabled());
    await userEvent.click(day);
    const slot = await screen.findByRole("button", { name: /۰۸:۰۰/ });
    expect(slot).toHaveAccessibleName(/۰۹:۳۰/); // the host's hour is beside the guest's
    await userEvent.click(slot);

    await userEvent.type(await screen.findByLabelText(new RegExp(`^${MESSAGES.fa.book.name}`)), "سامان احمدی");
    await userEvent.type(screen.getByLabelText(new RegExp(`^${MESSAGES.fa.book.phone}`)), "09351112233");
    // a bot cannot write to a phone number: a guest is offered only what can reach them
    expect(screen.getByLabelText(MESSAGES.fa.book.channel.sms)).toBeInTheDocument();
    expect(screen.queryByLabelText(MESSAGES.fa.book.channel.bale)).toBeNull();
    expect(screen.queryByLabelText(MESSAGES.fa.book.channel.telegram)).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: MESSAGES.fa.book.confirm }));

    expect(await screen.findByText(MESSAGES.fa.book.booked)).toBeInTheDocument();
    const post = calls.find((c) => c.url.endsWith("/bookings") && c.init?.method === "POST");
    expect(post).toBeDefined();
    const sent = JSON.parse(String(post?.init?.body));
    expect(sent.start).toBe("2026-10-03T06:00:00Z");
    expect(sent.guest).toMatchObject({
      name: "سامان احمدی",
      phone: "09351112233",
      time_zone: "Europe/Berlin",
      locale: "fa",
    });
    expect((post?.init?.headers as Record<string, string>)["Idempotency-Key"]).toBeDefined();
    expect(screen.getByRole("link", { name: MESSAGES.fa.book.manage })).toHaveAttribute("href", "/b/TOKEN");
    expect(missing).toEqual([]);
  });

  it.each([
    ["en", "host", /Saturday 3 October/, /08:00/],
    ["fa", "guest", /۱۱ مهر/, /۰۸:۰۰/],
  ] as const)("shows who calls instead of promising a meeting link in %s", async (lang, caller, date, time) => {
    const { book, eventTypes } = MESSAGES[lang];
    queued.push(
      Response.json(
        {
          id: "bkg_phone",
          status: "confirmed",
          start: "2026-10-03T06:00:00Z",
          end: "2026-10-03T07:00:00Z",
          display: { guest: "08:00", host: "09:30", both: "08:00 / 09:30" },
          location: { kind: "phone", phone_by: caller },
          manage_url: "/b/phone",
        },
        { status: 201 },
      ),
    );
    renderUI(<BookingFlow eventType={{ ...eventType, locations: [{ kind: "phone" }] }} lang={lang} />, lang);
    const day = await screen.findByRole("button", { name: date });
    await waitFor(() => expect(day).toBeEnabled());
    await userEvent.click(day);
    await userEvent.click(await screen.findByRole("button", { name: time }));
    await userEvent.type(await screen.findByLabelText(new RegExp("^" + book.name)), "Sam");
    await userEvent.type(screen.getByLabelText(new RegExp("^" + book.phone)), "09351112233");
    await userEvent.click(screen.getByRole("button", { name: book.confirm }));
    await screen.findByText(book.booked);
    expect(screen.getByText(caller === "host" ? eventTypes.hostCalls : eventTypes.guestCalls)).toBeVisible();
    expect(screen.queryByText(book.linkLater)).toBeNull();
    const managePath = lang === "en" ? "/en/b/phone" : "/b/phone";
    expect(screen.getByRole("link", { name: book.manage })).toHaveAttribute("href", managePath);
  });

  it("labels a holiday and keeps it from being chosen", async () => {
    renderUI(<BookingFlow eventType={eventType} lang="en" />, "en");
    const holiday = await screen.findByRole("button", {
      name: /Sunday 4 October/,
    });
    await waitFor(() => expect(holiday).toHaveAccessibleName(new RegExp(MESSAGES.en.book.holiday.official)));
    expect(holiday).toBeDisabled();
  });

  it("moves an existing booking with the manage token and says it moved", async () => {
    renderUI(<BookingFlow eventType={eventType} lang="en" mode="reschedule" manageToken="TOKEN" />, "en");
    const day = await screen.findByRole("button", {
      name: /Saturday 3 October/,
    });
    await waitFor(() => expect(day).toBeEnabled());
    await userEvent.click(day);
    await userEvent.click(await screen.findByRole("button", { name: /08:00/ }));
    await userEvent.click(await screen.findByRole("button", { name: MESSAGES.en.book.move }));
    expect(await screen.findByText(MESSAGES.en.book.moved)).toBeInTheDocument();
    const post = calls.find((c) => c.url.endsWith("/bookings/TOKEN/reschedule"));
    expect(JSON.parse(String(post?.init?.body))).toEqual({
      start: "2026-10-03T06:00:00Z",
      time_zone: "Europe/Berlin",
      calendar: "gregorian",
      locale: "en",
    });
    expect(calls.some((c) => c.url.endsWith("/slot-reservations"))).toBe(false); // a move reserves nothing first
  });

  it("offers the booking to the guest's own calendar app", async () => {
    renderUI(<BookingFlow eventType={eventType} lang="en" />, "en");
    const day = await screen.findByRole("button", {
      name: /Saturday 3 October/,
    });
    await waitFor(() => expect(day).toBeEnabled());
    await userEvent.click(day);
    await userEvent.click(await screen.findByRole("button", { name: /08:00/ }));
    await userEvent.type(await screen.findByLabelText(new RegExp(`^${MESSAGES.en.book.name}`)), "Saman");
    await userEvent.type(screen.getByLabelText(new RegExp(`^${MESSAGES.en.book.phone}`)), "09351112233");
    await userEvent.click(screen.getByRole("button", { name: MESSAGES.en.book.confirm }));
    await screen.findByText(MESSAGES.en.book.booked);
    const hrefs = screen.getAllByRole("link").map((a) => a.getAttribute("href") ?? "");
    expect(hrefs.some((h) => h.startsWith("https://calendar.google.com/calendar/render?"))).toBe(true);
    expect(hrefs.some((h) => h.startsWith("https://outlook.live.com/calendar/0/deeplink/compose?"))).toBe(true);
    expect(hrefs.some((h) => h.includes("/ics"))).toBe(true);
    expect(missing).toEqual([]);
  });

  it("when the time was just taken says so and offers the alternatives the API found", async () => {
    queued.push(
      new Response(
        JSON.stringify({
          code: "slot_unavailable",
          title: "taken",
          alternatives: [{ start: "2026-10-03T07:00:00Z" }],
        }),
        { status: 409 },
      ),
    );
    renderUI(<BookingFlow eventType={eventType} lang="en" />, "en");
    const day = await screen.findByRole("button", {
      name: /Saturday 3 October/,
    });
    await waitFor(() => expect(day).toBeEnabled());
    await userEvent.click(day);
    await userEvent.click(await screen.findByRole("button", { name: /08:00/ }));
    await userEvent.type(await screen.findByLabelText(new RegExp(`^${MESSAGES.en.book.name}`)), "Saman");
    await userEvent.type(screen.getByLabelText(new RegExp(`^${MESSAGES.en.book.phone}`)), "09351112233");
    await userEvent.click(screen.getByRole("button", { name: MESSAGES.en.book.confirm }));
    expect(await screen.findByText(MESSAGES.en.book.taken)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Saturday 3 October · /i })).toBeInTheDocument(); // an alternative
    expect(document.querySelector("[data-step]")?.getAttribute("data-step")).toBe("pick");
  });

  it("solves the proof-of-work challenge after a burst and tries again", async () => {
    queued.push(
      new Response(JSON.stringify({ challenge: { nonce: "n1", bits: 4 } }), {
        status: 428,
      }),
    );
    renderUI(<BookingFlow eventType={eventType} lang="en" />, "en");
    const day = await screen.findByRole("button", {
      name: /Saturday 3 October/,
    });
    await waitFor(() => expect(day).toBeEnabled());
    await userEvent.click(day);
    await userEvent.click(await screen.findByRole("button", { name: /08:00/ }));
    await userEvent.type(await screen.findByLabelText(new RegExp(`^${MESSAGES.en.book.name}`)), "Saman");
    await userEvent.type(screen.getByLabelText(new RegExp(`^${MESSAGES.en.book.phone}`)), "09351112233");
    await userEvent.click(screen.getByRole("button", { name: MESSAGES.en.book.confirm }));
    expect(await screen.findByText(MESSAGES.en.book.booked)).toBeInTheDocument();
    const posts = calls.filter((c) => c.url.endsWith("/bookings") && c.init?.method === "POST");
    expect(posts).toHaveLength(2);
    expect((posts[1]?.init?.headers as Record<string, string>)["X-Vaght-Pow"]).toMatch(/^n1:\d+$/);
    expect((posts[0]?.init?.headers as Record<string, string>)["Idempotency-Key"]).toBe(
      (posts[1]?.init?.headers as Record<string, string>)["Idempotency-Key"],
    );
  });

  it("asks for a code to the guest's phone when the host wants one", async () => {
    renderUI(<BookingFlow eventType={{ ...eventType, require_phone_otp: true }} lang="en" />, "en");
    const day = await screen.findByRole("button", {
      name: /Saturday 3 October/,
    });
    await waitFor(() => expect(day).toBeEnabled());
    await userEvent.click(day);
    await userEvent.click(await screen.findByRole("button", { name: /08:00/ }));
    await userEvent.type(await screen.findByLabelText(new RegExp(`^${MESSAGES.en.book.name}`)), "Saman");
    await userEvent.type(screen.getByLabelText(new RegExp(`^${MESSAGES.en.book.phone}`)), "09351112233");
    await userEvent.click(await screen.findByRole("button", { name: MESSAGES.en.book.sendCode }));
    expect(await screen.findByText(/98935\*\*\*2233/)).toBeInTheDocument();
    expect(calls.some((c) => c.url.endsWith("/otp") && c.init?.method === "POST")).toBe(true);
    expect(missing).toEqual([]);
  });
});

it("shows the previous guest date and sends the selected calendar and zone for a move", async () => {
  vi.setSystemTime(new Date("2026-10-01T13:00:00Z"));
  renderUI(<BookingFlow eventType={eventType} lang="en" mode="reschedule" manageToken="guest" />, "en");
  await userEvent.selectOptions(screen.getByLabelText(MESSAGES.en.book.timeZone), "America/Los_Angeles");
  const day = await screen.findByRole("button", { name: /Friday 2 October/ });
  await waitFor(() => expect(day).toBeEnabled());
  await userEvent.click(day);
  await userEvent.click(await screen.findByRole("button", { name: /23:00/ }));
  const form = screen.getByRole("form");
  expect(form).toHaveTextContent("Friday 2 October");
  expect(form).toHaveTextContent("23:00");
  expect(form).toHaveTextContent("America/Los_Angeles");
  expect(form).toHaveTextContent("Saturday 3 October");
  expect(form).toHaveTextContent("Asia/Tehran");
  await userEvent.click(screen.getByRole("button", { name: MESSAGES.en.book.move }));
  await screen.findByText(MESSAGES.en.book.moved);
  const moved = calls.find((c) => c.url.endsWith("/reschedule"));
  expect(JSON.parse(String(moved?.init?.body))).toMatchObject({
    time_zone: "America/Los_Angeles",
    calendar: "gregorian",
    locale: "en",
  });
  expect((moved?.init?.headers as Record<string, string>)["Idempotency-Key"]).toBeTruthy();
});

it("keeps answers after a hold expires and confirms the selected replacement once", async () => {
  const starts = ["07", "08", "09"].map((h) => ({
    start: "2026-10-03T" + h + ":00:00Z",
  }));
  queued.push(
    new Response(
      JSON.stringify({
        code: "slot_reservation_expired",
        alternatives: starts,
      }),
      { status: 410 },
    ),
  );
  renderUI(<BookingFlow eventType={eventType} lang="en" />, "en");
  const day = await screen.findByRole("button", { name: /Saturday 3 October/ });
  await waitFor(() => expect(day).toBeEnabled());
  await userEvent.click(day);
  await userEvent.click(await screen.findByRole("button", { name: /08:00/ }));
  await userEvent.type(await screen.findByLabelText(/^Name/), "Arman");
  await userEvent.type(screen.getByLabelText(new RegExp("^" + MESSAGES.en.book.phone)), "09351112233");
  await userEvent.click(screen.getByRole("button", { name: MESSAGES.en.book.confirm }));
  await screen.findByText(MESSAGES.en.book.reservationExpired);
  const offered = screen.getAllByRole("button", {
    name: /Saturday 3 October · /,
  });
  expect(offered).toHaveLength(3);
  await userEvent.click(offered[0]!);
  expect(await screen.findByDisplayValue("Arman")).toBeInTheDocument();
  expect(screen.getByDisplayValue("09351112233")).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: MESSAGES.en.book.confirm }));
  await screen.findByText(MESSAGES.en.book.booked);
  const posts = calls.filter((c) => c.url.endsWith("/bookings"));
  expect(posts).toHaveLength(2);
  expect(JSON.parse(String(posts[1]?.init?.body)).start).toBe(starts[0]?.start);
  expect(posts.map((c) => (c.init?.headers as Record<string, string>)["Idempotency-Key"])[0]).not.toBe(
    (posts[1]?.init?.headers as Record<string, string>)["Idempotency-Key"],
  );
});
