import http from "k6/http";
import { check } from "k6";
import { Trend } from "k6/metrics";

const baseUrl = (__ENV.BASE_URL || "").replace(/\/+$/, "");
const reportId = __ENV.REPORT_ID;
const imageId = __ENV.IMAGE_ID;
const uuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
if (!baseUrl || !uuid.test(reportId || "") || !uuid.test(imageId || "")) {
  throw new Error("Set BASE_URL, REPORT_ID and IMAGE_ID for an opted-in test photo.");
}

const listing = new Trend("public_listing_ms", true);
const signing = new Trend("public_photo_signing_ms", true);

export const options = {
  scenarios: {
    mixed: { executor: "constant-arrival-rate", rate: 40, timeUnit: "1s", duration: "20s", preAllocatedVUs: 30, maxVUs: 30 },
  },
  summaryTrendStats: ["avg", "med", "p(90)", "p(95)", "p(99)", "max"],
  thresholds: {
    "http_req_failed{endpoint:list}": ["rate<0.01"],
    "http_req_failed{endpoint:sign}": ["rate<0.01"],
    public_listing_ms: ["p(95)<1000"],
    public_photo_signing_ms: ["p(95)<1000"],
    checks: ["rate>0.99"],
    dropped_iterations: ["count==0"],
  },
};

export default function () {
  const [page, photo] = http.batch([
    { method: "GET", url: baseUrl + "/api/reports?page=0&size=20", params: { tags: { endpoint: "list" } } },
    {
      method: "GET",
      url: baseUrl + "/api/reports/" + reportId + "/images/" + imageId + "/public-url",
      params: { tags: { endpoint: "sign" } },
    },
  ]);
  listing.add(page.timings.duration);
  signing.add(photo.timings.duration);
  check(page, { "public report page is JSON": (response) => response.status === 200 && Array.isArray(response.json()) });
  check(photo, {
    "photo signature response is valid and non-cacheable": (response) => {
      if (response.status !== 200 || response.headers["Cache-Control"] !== "no-store") return false;
      const value = response.json();
      if (typeof value.url !== "string" || !(Date.parse(value.expiresAt) > Date.now())) return false;
      const expires = /[?&]X-Amz-Expires=(\d+)(?:&|$)/.exec(value.url);
      return expires !== null && Number(expires[1]) > 0 && Number(expires[1]) <= 900;
    },
  });
}
