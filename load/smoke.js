// Read-only smoke check. Use a seeded staging instance and a published test host.
// BASE_URL=http://127.0.0.1:3000 API_URL=http://127.0.0.1:8000 HOST_SLUG=demo k6 run load/smoke.js
import { check, sleep } from "k6";
import http from "k6/http";

const web = (__ENV.BASE_URL || "http://localhost:3000").replace(/\/+$/, "");
const api = (__ENV.API_URL || `${web}/api`).replace(/\/+$/, "");
const host = __ENV.HOST_SLUG;
if (!host || !/^[a-z0-9_-]+$/i.test(host)) throw new Error("Provide HOST_SLUG for a public test host");

export const options = {
  scenarios: {
    smoke: { executor: "per-vu-iterations", vus: 2, iterations: 3, maxDuration: "1m" },
  },
  thresholds: {
    checks: ["rate==1"],
    http_req_failed: ["rate==0"],
    "http_req_duration{kind:api}": ["p(95)<1000"],
    "http_req_duration{kind:page}": ["p(95)<2000"],
  },
};

function read(path, locale, status = 200) {
  const result = http.get(api + path, {
    headers: { "Accept-Language": locale },
    tags: { kind: "api", locale },
    redirects: 0,
    responseCallback: http.expectedStatuses(status),
  });
  if (result.status !== status) return null;
  try {
    return result.json();
  } catch {
    return null;
  }
}

export default function () {
  const locale = __VU % 2 ? "fa" : "en";
  const page = http.get(web + (locale === "fa" ? "/" : "/en"), {
    headers: { "Accept-Language": locale },
    tags: { kind: "page", locale },
  });
  check(page, {
    "localized vaght landing": (res) =>
      res.status === 200 && res.body.includes(`lang="${locale}"`) && res.body.includes('data-product="vaght"'),
  });
  for (const path of ["/livez", "/readyz"]) {
    check(read(path, locale), { [path]: (data) => data?.status === "ok" });
  }
  const result = read(`/v1/public/pages/${host}`, locale);
  check(result, {
    "published schedule": (data) =>
      data?.host &&
      data.host.username === host &&
      data.host.time_zone &&
      Array.isArray(data.event_types) &&
      data.event_types.some((item) => item.slug && item.durations.length > 0),
  });
  check(read("/v1/me", locale, 401), {
    "sign-in required": (data) => data?.status === 401 && typeof data.type === "string",
  });
  sleep(1);
}
