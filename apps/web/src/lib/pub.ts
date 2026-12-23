import "server-only";
import { headers } from "next/headers";
import { getLocale } from "next-intl/server";
import { env } from "./env";

/** Server-side reads of the public API for the booking pages (no sign-in, no token). */
export interface PubResult<T> {
  status: number;
  body: T;
  location?: string | null;
}

export async function pub<T>(
  path: string,
  query?: Record<string, string | undefined>,
  root = false,
): Promise<PubResult<T>> {
  const incoming = await headers();
  const url = new URL(root ? `/v1/${path}` : `/v1/public/${path}`, env().API_INTERNAL_URL);
  for (const [k, v] of Object.entries(query ?? {})) if (v) url.searchParams.set(k, v);
  const forwarded = incoming.get("x-forwarded-for");
  const response = await fetch(url, {
    headers: { "Accept-Language": await getLocale(), ...(forwarded ? { "x-forwarded-for": forwarded } : {}) },
    cache: "no-store",
    redirect: "manual",
  });
  // a busy or broken API is not a missing page: the error page offers another try
  if (response.status === 429 || response.status >= 500)
    throw new Error(`The booking pages got no answer (${response.status})`);
  const text = await response.text();
  let body: unknown = {};
  try {
    body = text ? JSON.parse(text) : {};
  } catch {
    body = {};
  }
  return { status: response.status, body: body as T, location: response.headers.get("location") };
}
