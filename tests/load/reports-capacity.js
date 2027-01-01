// The public list and the detail of Reports for 50 users during two minutes, with a pause as the other services (HM-76).
// reports-api.js keeps the smoke profile of QA, without a pause.
import http from "k6/http";
import { check, sleep } from "k6";

const baseUrl = (__ENV.BASE_URL || "").replace(/\/+$/, "");
if (!baseUrl) throw new Error("BASE_URL is required.");

export const options = {
  vus: Number(__ENV.VUS || 50),
  duration: __ENV.DURATION || "2m",
  maxRedirects: 0,
  thresholds: {
    "http_req_duration{endpoint:list}": ["p(95)<500"],
    "http_req_duration{endpoint:detail}": ["p(95)<500"],
    http_req_failed: ["rate<0.01"],
    checks: ["rate>0.99"],
  },
};

const get = (path, endpoint) => http.get(`${baseUrl}${path}`, { timeout: "10s", tags: { endpoint } });

export default function () {
  const list = get("/api/reports?page=0&size=20", "list");
  const reports = list.status === 200 ? list.json() : [];
  // A short or empty list measures nothing.
  check(list, { "the list has 20 reports": () => reports.length === 20 });
  sleep(1);
  if (!reports.length) return;
  const { id } = reports[__ITER % reports.length];
  check(get(`/api/reports/${id}`, "detail"), { "the detail is the one of the report": (response) => response.status === 200 && response.json("id") === id });
  sleep(1);
}
