/** Shapes of what the API returns, as the dashboard reads them. */

export interface Me {
  user_id: string;
  org_id: string;
  orgs?: { id: string }[];
  roles: string[];
  is_admin: boolean;
  can_coordinate: boolean;
  host: {
    id: string;
    username: string;
    display_name: string;
    time_zone: string;
    locale: string;
    calendar_system: "jalali" | "gregorian";
  } | null;
  plan: string | null;
  limits: Record<string, number>;
  features: string[];
  providers: Record<string, boolean | string | null>;
  allowed_locations?: string[];
  public_url: string;
}

export interface Host {
  id: string;
  username: string;
  display_name: string;
  headline: string | null;
  time_zone: string;
  locale: "fa" | "en";
  calendar_system: "jalali" | "gregorian";
  status: string;
  email: string | null;
  phone: string | null;
  version: number;
}

export interface Question {
  id: string;
  label_fa: string;
  label_en?: string | null;
  type: "text" | "long_text" | "choice" | "multi_choice" | "phone" | "link";
  required: boolean;
  options: string[];
}

export interface LocationOption {
  kind: "in_person" | "phone" | "meet" | "teams" | "custom" | "sohbat" | "jitsi" | "zoom" | "zoom_managed";
  label?: string | null;
  address?: string | null;
  map_url?: string | null;
  url?: string | null;
  phone_by?: "host" | "guest" | null;
}

export interface EventType {
  id: string;
  owner: "host" | "team";
  host_id: string | null;
  slug: string;
  title: string;
  description: string | null;
  kind: "one_on_one" | "round_robin" | "collective" | "group";
  status: "active" | "hidden" | "archived";
  durations: number[];
  slot_step_min: number;
  locations: LocationOption[];
  buffer_before: number;
  buffer_after: number;
  min_notice_min: number;
  window_days: number;
  daily_cap: number | null;
  weekly_cap: number | null;
  questions: Question[];
  require_phone_otp: boolean;
  schedule_id: string | null;
  self_service_cutoff_min: number;
  allow_agent_bookings: boolean;
  requires_approval: boolean;
  stale_calendar_policy: "accept" | "block" | null;
  host_note: string | null;
  privacy_note: string | null;
  contact_required: "any" | "phone" | "email";
  accent: string | null;
  pool_id: string | null;
  required_host_ids: string[];
  pool_any_of: { pool_id: string; min: number }[];
  coordinator_ids: string[];
  version: number;
  preview?: { next_slots: string[]; stale: boolean; hosts: string[] };
}

export interface PublicEventType {
  id: string;
  slug: string;
  title: string;
  description: string | null;
  kind: string;
  durations: number[];
  locations: { kind: LocationOption["kind"]; label?: string | null }[];
  questions: Question[];
  require_phone_otp: boolean;
  requires_approval: boolean;
  contact_required: "any" | "phone" | "email";
  privacy_note: string | null;
  paid: boolean;
  accent: string | null;
  host: { display_name: string; username: string; headline: string | null; time_zone: string } | null;
  time_zone: string;
}

export interface HolidayLabel {
  kind: "official" | "lunar" | "sudden" | "org" | "possible";
  title: string;
  tentative: boolean;
}

export interface Slot {
  start: string;
  end: string;
  local: string;
  host_local: string;
}

export interface DayInfo {
  date: string;
  date_jalali: string;
  slots: number;
  holiday: HolidayLabel | null;
}

export interface Booking {
  can_reassign?: boolean;
  id: string;
  status: string;
  event_type: { id: string; title: string };
  hosts: { id: string; display_name: string }[];
  start: string;
  end: string;
  duration_min: number;
  source: string;
  external_ref: string | null;
  location_kind: string;
  guest_time_zone: string;
  location?: Record<string, string>;
  guest: {
    name: string | null;
    deleted: boolean;
    locale: string;
    phone?: string;
    email?: string;
    answers?: Record<string, unknown>;
  };
  questions?: { id: string; label_fa: string; label_en?: string | null }[];
  questions_as_asked?: boolean;
  attendance_confirmed_at: string | null;
  no_show_party: string | null;
  calendar_write: string;
  conflict: boolean;
  reschedule_count: number;
  previous_booking_id: string | null;
  agent_run_id: string | null;
  approval_id: string | null;
  history?: {
    type: string;
    actor: string;
    at: string;
    agent_run_id: string | null;
    approval_id: string | null;
    data: Record<string, unknown>;
  }[];
  version: number;
}

export interface Schedule {
  id: string;
  name: string;
  time_zone: string;
  rules: { weekday: number; start: string; end: string }[];
  is_default: boolean;
  active_from: string | null;
  active_to: string | null;
  region: string | null;
  respect_holidays: boolean;
  respect_sudden_closures: boolean;
  closure_scopes: string[];
  overrides?: {
    date: string;
    kind: "closed" | "add" | "replace";
    intervals: { start: string; end: string }[];
    note: string | null;
  }[];
  version: number;
}

export type CalendarCheck = "passed" | "failed" | "consent" | "reconnect" | "untested";
export interface CalendarList {
  items: CalendarLink[];
  google_reconnect?: Pick<CalendarLink, "label" | "last_synced_at">;
}

export interface CalendarLink {
  check_result?: CalendarCheck;
  id: string;
  provider: string;
  label: string;
  status: string;
  check_conflicts: boolean;
  write_target: boolean;
  pending_write_target?: boolean;
  scope_level: string;
  last_synced_at: string | null;
  last_error: string | null;
}

export interface Notice {
  id: string;
  kind: string;
  severity: string;
  subject_id: string | null;
  data: Record<string, unknown>;
  created_at: string;
}

export interface Hold {
  id: string;
  start: string;
  end: string;
  expires_at: string;
  status: string;
}

export interface SchedulingLink {
  id: string;
  event_type_id: string;
  status: string;
  expires_at: string;
  max_uses: number;
  uses: number;
  external_ref: string | null;
  sent_count: number;
  url: string | null;
  holds: Hold[];
  preferences?: { id: string; windows: { start: string; end: string }[]; submitted_at: string }[];
  suggestions?: string[];
}

export interface PoolMember {
  host_id: string;
  display_name: string;
  weight: number;
  priority: number;
  daily_cap: number | null;
  weekly_cap: number | null;
  paused_until: string | null;
  no_busy: boolean;
  no_busy_approved: boolean;
  time_zone: string;
}

export interface Pool {
  id: string;
  name: string;
  strategy: "balanced" | "max_availability" | "priority";
  coordinator_ids: string[];
  status: string;
  members: PoolMember[];
  version: number;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}
