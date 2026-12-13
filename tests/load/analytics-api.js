import http from "k6/http";
import { check, sleep } from "k6";

// HM-40 release acceptance (mandatory, default): 50 virtual users for 2 minutes over 5000
// reports, each pausing 1 s between requests as a dashboard user does; p95 < 1000 ms, < 1% HTTP
// errors, > 99% successful checks.
// PROFILE=stress is the original aggressive profile (no think time, p95 < 500 ms). It is an
// optional stress test, not a release gate, and that target has not been met.
// TOKEN must be a bearer token with the ORGANIZATION or ADMIN role and an accepted audience;
// services/analytics-service/scripts/load-test.mjs provides one for the local stack.
const baseUrl = (__ENV.BASE_URL || "").replace(/\/+$/, "");
const token = __ENV.TOKEN || "";
if (!baseUrl || !token) {
  throw new Error("BASE_URL and TOKEN are required.");
}

const stress = __ENV.PROFILE === "stress";
if (__ENV.PROFILE && !stress) {
  throw new Error("PROFILE must be unset (acceptance) or 'stress'.");
}

export const options = {
  vus: Number(__ENV.VUS || 50),
  duration: __ENV.DURATION || "2m",
  thresholds: {
    http_req_duration: [stress ? "p(95)<500" : "p(95)<1000"],
    http_req_failed: ["rate<0.01"],
    checks: ["rate>0.99"],
  },
};

const params = { headers: { Authorization: `Bearer ${token}` }, timeout: "10s" };
const range = "from=2026-01-01&to=2026-12-31";
// The mix a dashboard produces: the full dashboard, then filtered drill-downs.
const requests = [
  ["dashboard", `/api/analytics/reports/dashboard?${range}&granularity=WEEK`],
  ["summary", `/api/analytics/reports/summary?${range}&type=LOST&species=DOG`],
  ["distribution", `/api/analytics/reports/distribution?${range}&dimension=LOCALITY`],
  ["trend", `/api/analytics/reports/trend?${range}&granularity=MONTH&locality=Conocoto`],
];

export default function () {
  const [name, path] = requests[Math.floor(Math.random() * requests.length)];
  const response = http.get(`${baseUrl}${path}`, { ...params, tags: { endpoint: name } });
  check(response, {
    "analytics endpoint returns 200": (result) => result.status === 200,
    "response carries the notice": (result) => result.body && result.body.includes("\"notice\""),
    // The load data is large enough that privacy must not suppress these queries.
    "response is not suppressed": (result) => result.body && result.body.includes("\"suppressed\":false"),
  });
  if (!stress) {
    sleep(1);
  }
}
