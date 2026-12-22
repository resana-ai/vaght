import { env } from "@/lib/env";

/** The public holiday calendar as an ICS feed (anyone may subscribe, no sign-in). */
export async function GET(_request: Request, { params }: { params: Promise<{ year: string; region: string }> }) {
  const { year, region } = await params;
  if (!/^\d{4}$/.test(year) || !/^[A-Za-z-]{2,20}$/.test(region)) return new Response("not found", { status: 404 });
  const upstream = await fetch(new URL(`/v1/holidays/${year}/${region}.ics`, env().API_INTERNAL_URL), {
    cache: "no-store",
  });
  return new Response(await upstream.text(), {
    status: upstream.status,
    headers: { "content-type": "text/calendar; charset=utf-8", "cache-control": "public, max-age=900" },
  });
}
