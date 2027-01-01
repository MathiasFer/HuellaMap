// Limits of the public gateway (HM-76). It measures the protection, not the capacity of a service:
//   within   one route below its limit (4 requests per second): every answer is 200, and p95 < 500 ms
//   burst    the same route far above it (30 per second): part of the answers are 429, and the rest 200. Never an error of a service
//   after    below the limit again: every answer is 200
// The limits are in infrastructure/terraform/stacks/clean-platform/gateway.tf: 5 per second with bursts of 10, for each route.
// A pass says nothing about 50 users: for that, see service-capacity.sh. Never run it against PROD.
import http from "k6/http";
import { check } from "k6";
import { Counter } from "k6/metrics";

const baseUrl = (__ENV.BASE_URL || "").replace(/\/+$/, "");
if (!baseUrl) throw new Error("BASE_URL is required.");
const routes = {
  search: "/api/search/reports?q=perro&page=0&size=20",
  map: "/api/map/density?west=-82&south=-6&east=-74&north=2&zoom=5",
};
const path = routes[__ENV.ROUTE || "search"];
if (!path) throw new Error("ROUTE must be search or map.");

const limited = new Counter("limited_requests");
const rate = (perSecond, start, seconds) => ({
  executor: "constant-arrival-rate", rate: perSecond, timeUnit: "1s", duration: `${seconds}s`, startTime: `${start}s`,
  preAllocatedVUs: 20, maxVUs: 60, gracefulStop: "5s",
});
export const options = {
  maxRedirects: 0,
  scenarios: {
    within: { ...rate(4, 0, 30), exec: "allowed" },
    burst: { ...rate(30, 35, 10), exec: "exceeded" },
    after: { ...rate(2, 55, 10), exec: "allowed" },
  },
  thresholds: {
    "http_req_duration{scenario:within}": ["p(95)<500"],
    "checks{scenario:within}": ["rate>0.99"],
    "checks{scenario:burst}": ["rate==1"],
    "checks{scenario:after}": ["rate==1"],
    limited_requests: ["count>50"],
  },
};

const ask = () => http.get(baseUrl + path, { timeout: "10s" });
export function allowed() {
  check(ask(), { "answers 200 below the limit": (response) => response.status === 200 });
}
export function exceeded() {
  const { status } = ask();
  if (status === 429) limited.add(1);
  check(status, { "answers only 200 or 429 above the limit": (code) => code === 200 || code === 429 });
}
