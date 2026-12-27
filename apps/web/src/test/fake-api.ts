import { vi } from "vitest";

export interface Call {
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  path: string;
  init: {
    params?: { path?: Record<string, unknown>; query?: Record<string, unknown> };
    body?: unknown;
    headers?: Record<string, string>;
  };
}

type Responder = (call: Call) => { status?: number; data?: unknown; error?: unknown };

/**
 * Stand-in for the typed openapi-fetch client: records every call and answers with `respond`
 * (200 with `{}` by default), shaped like openapi-fetch's `{data, error, response}`.
 */
export function fakeClient(respond: Responder = () => ({})) {
  const calls: Call[] = [];
  const handler = (method: Call["method"]) =>
    vi.fn(async (path: string, init: Call["init"] = {}) => {
      const call = { method, path, init };
      calls.push(call);
      const { status = 200, data = {}, error } = respond(call);
      const ok = status < 400;
      return {
        data: ok ? data : undefined,
        error: ok ? undefined : error,
        response: new Response(null, { status: status === 204 ? 204 : status }),
      };
    });
  return {
    calls,
    client: {
      GET: handler("GET"),
      POST: handler("POST"),
      PUT: handler("PUT"),
      PATCH: handler("PATCH"),
      DELETE: handler("DELETE"),
    },
  };
}

export function form(fields: Record<string, string | string[]>): FormData {
  const data = new FormData();
  for (const [key, value] of Object.entries(fields)) {
    for (const v of Array.isArray(value) ? value : [value]) data.append(key, v);
  }
  return data;
}
