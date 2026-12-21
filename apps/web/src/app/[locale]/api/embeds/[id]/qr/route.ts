import { cookies } from "next/headers";
import { ORG_COOKIE, SESSION_COOKIE } from "@/lib/constants";
import { env } from "@/lib/env";

/** The QR code of an embed's page (SVG), fetched with the signed-in person's own token. */
export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const jar = await cookies();
  const token = jar.get(SESSION_COOKIE)?.value;
  if (!token || !/^emb_[A-Za-z0-9]+$/.test(id)) return new Response("not found", { status: 404 });
  const upstream = await fetch(new URL(`/v1/embeds/${id}/qr?format=svg`, env().API_INTERNAL_URL), {
    headers: { Authorization: `Bearer ${token}`, "X-Resana-Org": jar.get(ORG_COOKIE)?.value ?? "" },
    cache: "no-store",
  });
  return new Response(await upstream.arrayBuffer(), {
    status: upstream.status,
    headers: { "content-type": upstream.headers.get("content-type") ?? "image/svg+xml" },
  });
}
