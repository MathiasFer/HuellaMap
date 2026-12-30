import http from "k6/http";
import { check, sleep } from "k6";

const baseUrl = (__ENV.BASE_URL || "").replace(/\/+$/, "");
if (!baseUrl) {
  throw new Error("BASE_URL must point to the intended HuellaMap test host.");
}

const pacing = Number(__ENV.THINK_TIME_SECONDS || 0);
if (!Number.isFinite(pacing) || pacing < 0) {
  throw new Error("THINK_TIME_SECONDS must be a nonnegative number.");
}

export const options = {
  vus: Number(__ENV.VUS || 20),
  duration: __ENV.DURATION || "60s",
  thresholds: {
    http_req_duration: ["p(95)<1000"],
    http_req_failed: ["rate<0.01"],
    checks: ["rate>0.99"],
  },
};

export default function () {
  const response = http.get(`${baseUrl}/api/reports?page=0&size=20`, {
    tags: { endpoint: "public-report-list" },
    timeout: "10s",
  });
  check(response, {
    "public reports endpoint returns 200": (result) => result.status === 200,
    "public reports response is JSON": (result) =>
      result.headers["Content-Type"]?.includes("application/json") === true,
  });
  if (pacing > 0) sleep(pacing);
}
