// TEMPORARY: the mix of analytics-api.js, with the percentiles of each endpoint and of each period of 20 seconds.
import http from "k6/http";
import { check, sleep } from "k6";
const range = "from=2026-01-01&to=2026-12-31", A = "/api/analytics/reports/";
const all = [["dashboard", `${A}dashboard?${range}&granularity=WEEK`], ["summary", `${A}summary?${range}&type=LOST&species=DOG`],
  ["distribution", `${A}distribution?${range}&dimension=LOCALITY`], ["trend", `${A}trend?${range}&granularity=MONTH&locality=Conocoto`]];
const requests = __ENV.ONLY ? all.filter(([name]) => name === __ENV.ONLY) : all;
const seconds = Number(__ENV.SECONDS || 120), start = Date.now();
const thresholds = {};
for (const [name] of requests) thresholds[`http_req_duration{endpoint:${name}}`] = ["p(95)>=0"];
for (let t = 0; t < seconds; t += 20) thresholds[`http_req_duration{from:${t}}`] = ["p(95)>=0"];
export const options = { vus: 50, duration: `${seconds}s`, thresholds, summaryTrendStats: ["med", "p(90)", "p(95)", "max", "count"] };
export function setup() { return { start: Date.now() }; }
export default function (data) {
  const [endpoint, path] = requests[Math.floor(Math.random() * requests.length)];
  const from = String(Math.min(Math.floor((Date.now() - data.start) / 20000) * 20, seconds - 20));
  check(http.get(__ENV.BASE_URL + path, { headers: { Authorization: `Bearer ${__ENV.TOKEN}` }, tags: { endpoint, from } }), { ok: (r) => r.status === 200 });
  sleep(1);
}
export function handleSummary({ metrics }) {
  const row = (name, v) => `| ${__ENV.NAME} | ${name} | ${v.count} | ${v.med.toFixed(0)} | ${v["p(90)"].toFixed(0)} | ${v["p(95)"].toFixed(0)} | ${v.max.toFixed(0)} |\n`;
  let out = row("all", metrics.http_req_duration.values);
  for (const key of Object.keys(metrics).filter((k) => k.startsWith("http_req_duration{") && !k.includes("expected"))) out += row(key.slice(18, -1), metrics[key].values);
  return { stdout: out + `failed ${metrics.checks.values.fails}\n` };
}
