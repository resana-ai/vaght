import "server-only";
import { cookies, headers as nextHeaders } from "next/headers";
import { notFound, redirect } from "next/navigation";
import { getLocale } from "next-intl/server";
import { ORG_COOKIE, SESSION_COOKIE } from "./constants";
import { env } from "./env";

/**
 * The host dashboard's view of the API: plain JSON calls with the signed-in person's token (kept
 * in an httpOnly cookie, never sent to the browser) and their active organisation. Pages use the
 * typed shapes of `lib/types.ts`; the API's OpenAPI document is the contract (`lib/api/schema.d.ts`).
 */

export interface Problem {
  type: string;
  title: string;
  status: number;
  detail?: string | null;
  code: string;
  trace_id?: string;
  errors?: { loc?: (string | number)[]; msg?: string }[];
  [extra: string]: unknown;
}

export interface Result<T> {
  ok: boolean;
  status: number;
  data?: T;
  problem?: Problem;
  etag?: string | null;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly problem?: Problem,
  ) {
    super(problem?.title ?? `API request failed (${status})`);
    this.name = "ApiError";
  }
}

type Query = Record<string, string | number | boolean | undefined | null>;

export async function call<T>(
  method: "GET" | "POST" | "PATCH" | "PUT" | "DELETE",
  path: string,
  options: { body?: unknown; query?: Query; headers?: Record<string, string> } = {},
): Promise<Result<T>> {
  const jar = await cookies();
  const token = jar.get(SESSION_COOKIE)?.value;
  const org = jar.get(ORG_COOKIE)?.value;
  const url = new URL(path, env().API_INTERNAL_URL);
  for (const [key, value] of Object.entries(options.query ?? {})) {
    if (value !== undefined && value !== null && value !== "") url.searchParams.set(key, String(value));
  }
  const headers: Record<string, string> = { "Accept-Language": await getLocale(), ...options.headers };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (org) headers["X-Resana-Org"] = org;
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(url, {
    method,
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    cache: "no-store",
  });
  const text = await response.text();
  let json: unknown;
  try {
    json = text ? JSON.parse(text) : undefined;
  } catch {
    json = undefined;
  }
  const etag = response.headers.get("ETag");
  if (response.ok) return { ok: true, status: response.status, data: json as T, etag };
  return { ok: false, status: response.status, problem: json as Problem | undefined, etag };
}

/** A successful answer's body: a gone session signs in again, a missing thing is a 404. */
export function unwrap<T>(result: Result<T>): T {
  if (result.status === 401) redirect("/api/auth/refresh");
  if (result.status === 404) notFound();
  if (!result.ok) throw new ApiError(result.status, result.problem);
  return result.data as T;
}

/** Like {@link unwrap}, but 403/404 become null so a page can hide what the caller may not see. */
export function optional<T>(result: Result<T>): T | null {
  if (result.status === 403 || result.status === 404) return null;
  return unwrap(result);
}

export const get = async <T>(path: string, query?: Query) => unwrap(await call<T>("GET", path, { query }));
export const maybe = async <T>(path: string, query?: Query) => optional(await call<T>("GET", path, { query }));

export function ifMatch(version: number): Record<string, string> {
  return { "If-Match": `"${version}"` };
}

export async function clientAddress(): Promise<string> {
  return (await nextHeaders()).get("x-forwarded-for") ?? "";
}
