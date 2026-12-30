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

const viewport = "west=-78.52&south=-0.23&east=-78.48&north=-0.18&zoom=13";
const endpoints = [["reports", "groups"], ["density", "cells"]];

export default function () {
  const [endpoint, rows] = endpoints[(__VU + __ITER) % endpoints.length];
  const result = http.get(`${baseUrl}/api/map/${endpoint}?${viewport}`, {
    timeout: "10s", tags: { endpoint },
  });
  check(result, {
    "map returns 200": (response) => response.status === 200,
    "map returns the requested projection": (response) => {
      if (response.status !== 200) return false;
      try {
        return response.json("basis") === "ACTIVE_REPORTS" && Array.isArray(response.json(rows));
      } catch (_) {
        return false;
      }
    },
  });
  sleep(1);
}
