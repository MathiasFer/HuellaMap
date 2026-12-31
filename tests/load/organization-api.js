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

const token = __ENV.TOKEN || "";
const organizationId = __ENV.ORGANIZATION_ID || "";
if (!token || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(organizationId)) {
  throw new Error("TOKEN and a disposable ORGANIZATION_ID are required.");
}

const paths = [
  ["profile", "", false],
  ["membership", "/members", true],
  ["batches", "/batches?page=0&size=20", true],
  ["exports", "/exports?page=0&size=20", true],
];

export default function () {
  const [endpoint, suffix, list] = paths[(__VU + __ITER) % paths.length];
  const result = http.get(`${baseUrl}/api/organizations/${organizationId}${suffix}`, {
    headers: { Authorization: `Bearer ${token}` },
    timeout: "10s", tags: { endpoint },
  });
  check(result, {
    "organization returns 200": (response) => response.status === 200,
    "organization response matches the endpoint": (response) => {
      if (response.status !== 200) return false;
      try {
        return list ? Array.isArray(response.json()) : response.json("id") === organizationId;
      } catch (_) {
        return false;
      }
    },
  });
  sleep(1);
}
