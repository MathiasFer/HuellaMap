import http from "k6/http";
import { check } from "k6";

const issuer = (__ENV.BASE_URL || "").replace(/\/+$/, "") + "/auth/realms/huellamap";
export const options = {
  vus: 10,
  duration: "30s",
  thresholds: { http_req_duration: ["p(95)<1000"], http_req_failed: ["rate<0.01"], checks: ["rate>0.99"] },
};

export default function () {
  const discovery = http.get(issuer + "/.well-known/openid-configuration");
  check(discovery, { "discovery returns the canonical issuer": (r) => r.status === 200 && r.json("issuer") === issuer });
  const jwks = http.get(issuer + "/protocol/openid-connect/certs");
  check(jwks, { "JWKS returns signing keys": (r) => r.status === 200 && r.json("keys").length > 0 });
}
