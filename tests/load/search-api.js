import http from "k6/http";
import { check, sleep } from "k6";

const baseUrl = (__ENV.BASE_URL || "").replace(/\/+$/, "");
if (!baseUrl) throw new Error("BASE_URL is required.");

export const options = {
  vus: Number(__ENV.VUS || 50),
  duration: __ENV.DURATION || "2m",
  maxRedirects: 0,
  thresholds: {
    http_req_duration: ["p(95)<500"],
    http_req_failed: ["rate<0.01"],
    checks: ["rate>0.99"],
  },
};

const queries = [
  ["listing", "page=0&size=20"],
  ["text", "q=perro&page=0&size=20"],
  ["filtered", "type=LOST&species=DOG&page=0&size=20"],
];

export default function () {
  const [endpoint, query] = queries[(__VU + __ITER) % queries.length];
  const response = http.get(`${baseUrl}/api/search/reports?${query}`, {
    tags: { endpoint },
    timeout: "10s",
  });
  check(response, {
    "search returns HTTP 200": (result) => result.status === 200,
    "search returns a page": (result) => {
      if (result.status !== 200 || !result.headers["Content-Type"]?.includes("application/json")) return false;
      try {
        return Array.isArray(result.json("items"));
      } catch (_) {
        return false;
      }
    },
  });
  sleep(1);
}
