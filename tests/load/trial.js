import http from "k6/http";
import { check, sleep } from "k6";
export const options = { vus: Number(__ENV.VUS), duration: __ENV.DURATION || "30s", summaryTrendStats: ["avg", "med", "p(95)", "max"] };
const headers = __ENV.TOKEN ? { Authorization: `Bearer ${__ENV.TOKEN}` } : {};
export default function () {
  check(http.get(__ENV.BASE_URL + __ENV.TARGET, { headers }), { ok: (r) => r.status === 200 });
  if (Number(__ENV.PACE)) sleep(Number(__ENV.PACE));
}
export function handleSummary({ metrics: m }) {
  const d = m.http_req_duration.values, n = m.http_reqs.values;
  return { stdout: `| ${__ENV.NAME} | ${__ENV.VUS} | ${__ENV.PACE} s | ${n.count} | ${n.rate.toFixed(0)} | ${d.med.toFixed(0)} | ${d["p(95)"].toFixed(0)} | ${(m.data_received.values.count / n.count / 1024).toFixed(1)} | ${m.checks.values.fails} |\n` };
}
