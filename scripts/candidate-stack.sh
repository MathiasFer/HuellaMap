#!/usr/bin/env bash
# Disposable HTTPS environment for the exact QA candidate (pre-merge Load and End-to-End Tests).
#
#   candidate-stack.sh up <candidate-dir> <work-dir>   load the candidate archives, verify them
#                                                      against candidate.json, start the stack,
#                                                      create disposable accounts, write env file
#   candidate-stack.sh down <work-dir>                 remove the stack and its volumes
#
# <candidate-dir> is the qa-candidate artifact: candidate.json, images/<service>.tar, frontend.tgz.
# The gateway CA, admin password and test accounts exist only for this run; <work-dir>/candidate.env
# exports them to the test step (mode 0600) and is never uploaded.
set -euo pipefail
umask 077
abs() { (cd "$1" && { pwd -W 2>/dev/null || pwd; }); }  # -W: Windows shells only
HERE="$(abs "$(dirname "${BASH_SOURCE[0]}")/..")"
COMPOSE=(docker compose -f "$HERE/tests/ephemeral/compose.yaml")
NEW=(map organization enrichment deduplication scraper)  # HM-58: a candidate has none of them or the five.
MODE="${1:?usage: candidate-stack.sh up <candidate-dir> <work-dir> | down <work-dir>}"
PORT="${CANDIDATE_HTTPS_PORT:-19443}"
ORIGIN="https://localhost:$PORT"

if [[ "$MODE" == down ]]; then
  export CANDIDATE_WORK="${2:?}" CANDIDATE_ORIGIN="$ORIGIN" CANDIDATE_ADMIN_PASSWORD=unused CANDIDATE_S3_KEK=unused
  export CANDIDATE_IDENTITY_IMAGE=unused CANDIDATE_REPORTS_IMAGE=unused CANDIDATE_SEARCH_IMAGE=unused CANDIDATE_ANALYTICS_IMAGE=unused
  "${COMPOSE[@]}" -f "$HERE/tests/ephemeral/new-services.yaml" --profile tools down -v --remove-orphans >/dev/null 2>&1 || :
  exit 0
fi

CANDIDATE="$(abs "${2:?}")"
WORK="${3:?}"; mkdir -p "$WORK"; WORK="$(abs "$WORK")"
python3 "$HERE/scripts/candidate-evidence.py" verify-archives "$CANDIDATE"

declare -A tag
services=()
for service in identity-service reports-service search-service analytics-service "${NEW[@]/%/-service}"; do
  [[ -f "$CANDIDATE/images/$service.tar" ]] || continue
  services+=("$service")
  # The archive was verified against candidate.json above; run exactly the image it contains.
  tag[$service]="$(docker load -q -i "$CANDIDATE/images/$service.tar" | sed -n 's/^Loaded image: //p; s/^Loaded image ID: //p' | tail -1)"
  [[ -n "${tag[$service]}" ]] || { echo "could not load $service"; exit 1; }
done

extended=false
for name in "${NEW[@]}"; do if [[ -v "tag[$name-service]" ]]; then extended=true; fi; done
if [[ "$extended" == true ]]; then
  (( ${#services[@]} == 9 )) || { echo "A candidate with new services must hold the nine services"; exit 1; }
  COMPOSE+=(-f "$HERE/tests/ephemeral/new-services.yaml")
fi

mkdir -p "$WORK/tls" "$WORK/web"
# RFC 5280 profile: strict X.509 verification (Python 3.13+ VERIFY_X509_STRICT) requires key usage
# on the CA and authority/subject key identifiers on the server certificate.
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=hm-candidate-ca" \
  -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
  -addext "subjectKeyIdentifier=hash" \
  -keyout "$WORK/ca.key" -out "$WORK/tls/ca.pem" >/dev/null 2>&1
openssl req -new -newkey rsa:2048 -nodes -subj "/CN=localhost" -keyout "$WORK/tls/server.key" -out "$WORK/server.csr" >/dev/null 2>&1
printf '%s\n' "basicConstraints=critical,CA:FALSE" "keyUsage=critical,digitalSignature,keyEncipherment" \
  "extendedKeyUsage=serverAuth" "subjectAltName=DNS:localhost,IP:127.0.0.1" \
  "subjectKeyIdentifier=hash" "authorityKeyIdentifier=keyid:always" > "$WORK/server.ext"
openssl x509 -req -in "$WORK/server.csr" -days 1 -CA "$WORK/tls/ca.pem" -CAkey "$WORK/ca.key" -CAcreateserial \
  -extfile "$WORK/server.ext" -out "$WORK/tls/server.pem" >/dev/null 2>&1
rm -f "$WORK/ca.key" "$WORK/server.csr" "$WORK/server.ext"
if [[ -f "$CANDIDATE/frontend.tgz" ]]; then tar -xzf - -C "$WORK/web" < "$CANDIDATE/frontend.tgz"; fi
chmod -R a+rX "$WORK/tls" "$WORK/web"
cat > "$WORK/gateway.conf" <<'NGINX'
server {
  listen 443 ssl;
  server_name localhost;
  ssl_certificate /etc/nginx/tls/server.pem;
  ssl_certificate_key /etc/nginx/tls/server.key;
  client_max_body_size 12m;
  proxy_set_header Host $http_host;
  proxy_set_header X-Forwarded-Proto https;
  proxy_set_header X-Forwarded-Host $http_host;
  proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
  location /auth/ { proxy_pass http://identity-service:8080; }
  location /api/search/ { proxy_pass http://search-service:8080; }
  location /api/analytics/ { proxy_pass http://analytics-service:8080; }
  location /api/map/ { proxy_pass http://map-service:8080; }
  location /api/organizations { proxy_pass http://organization-service:8080; }
  location /api/enrichment/ { proxy_pass http://enrichment-service:8080; }
  location /api/deduplication/ { proxy_pass http://deduplication-service:8080; }
  # Only for the service, on the private network. In QA no route leads to it.
  location /api/reports/organization-reports { return 404; }
  location /api/ { proxy_pass http://reports-service:8080; }
  location / { root /usr/share/nginx/html; try_files $uri /index.html; }
}
NGINX
for service in reports-service search-service analytics-service "${NEW[@]/%/-service}"; do
  [[ -v "tag[$service]" ]] || sed -i "/proxy_pass http:\/\/${service}:8080/d" "$WORK/gateway.conf"
done
chmod a+r "$WORK/gateway.conf"

admin_password="$(openssl rand -hex 24)"
export CANDIDATE_WORK="$WORK" CANDIDATE_ORIGIN="$ORIGIN" CANDIDATE_ADMIN_PASSWORD="$admin_password"
export CANDIDATE_S3_KEK="$(openssl rand -hex 32)"
export CANDIDATE_IDENTITY_IMAGE="${tag[identity-service]}" CANDIDATE_REPORTS_IMAGE="${tag[reports-service]:-unused}"
export CANDIDATE_SEARCH_IMAGE="${tag[search-service]:-unused}" CANDIDATE_ANALYTICS_IMAGE="${tag[analytics-service]:-unused}"
if [[ "$extended" == true ]]; then
  export CANDIDATE_ORGANIZATION_SECRET="$(openssl rand -hex 24)" CANDIDATE_WEBHOOK_KEY="$(openssl rand -base64 32)"
  for name in "${NEW[@]}"; do export "CANDIDATE_${name^^}_IMAGE=${tag[$name-service]}"; done
  python3 "$HERE/infrastructure/rabbitmq/topology.py" --namespace candidate > "$WORK/rabbitmq.json"
  chmod a+r "$WORK/rabbitmq.json"
fi
for var in CANDIDATE_WORK CANDIDATE_ORIGIN CANDIDATE_ADMIN_PASSWORD CANDIDATE_S3_KEK CANDIDATE_IDENTITY_IMAGE \
           CANDIDATE_REPORTS_IMAGE CANDIDATE_SEARCH_IMAGE CANDIDATE_ANALYTICS_IMAGE; do
  [[ -n "${!var}" ]] || { echo "$var is not set; refusing to start the candidate stack"; exit 1; }
done
start=("${services[@]}")
if [[ "$extended" == true ]]; then
  # The scraper is a task that the tests start. Two services also have workers.
  start=()
  for service in "${services[@]}"; do if [[ "$service" != scraper-service ]]; then start+=("$service"); fi; done
  start+=(enrichment-worker dedup-posts dedup-reports)
fi
# The gateway goes last: nginx stops if it starts before the services it names exist.
{ "${COMPOSE[@]}" up -d --wait --wait-timeout 600 "${start[@]}" &&
  "${COMPOSE[@]}" up -d --wait --wait-timeout 120 gateway; } >/dev/null || { "${COMPOSE[@]}" ps; "${COMPOSE[@]}" logs --tail 60; exit 1; }

# Wait for the Spring services through the gateway (they have no container health check).
for service in "${services[@]}"; do
  case "$service" in identity-service | scraper-service | enrichment-service | deduplication-service) continue ;; esac
  for _ in $(seq 1 90); do
    "${COMPOSE[@]}" exec -T "$service" wget -qO- http://127.0.0.1:8080/actuator/health/readiness 2>/dev/null | grep -q UP && break
    sleep 4
  done
  "${COMPOSE[@]}" exec -T "$service" wget -qO- http://127.0.0.1:8080/actuator/health/readiness | grep -q UP \
    || { "${COMPOSE[@]}" logs --tail 80 "$service"; exit 1; }
done

analytics=false
if [[ -v "tag[analytics-service]" ]]; then analytics=true; fi
CANDIDATE_ANALYTICS_ENABLED="$analytics" CANDIDATE_CA="$WORK/tls/ca.pem" CANDIDATE_ORIGIN="$ORIGIN" ADMIN_PASSWORD="$admin_password" \
  python3 "$HERE/scripts/candidate-evidence.py" accounts "$WORK/candidate.env"
if [[ "$extended" == true ]]; then
  # For the tests: how to run the scraper of the candidate and read the queues.
  { printf 'CANDIDATE_NEW_SERVICES=true\n'; env | grep -E '^CANDIDATE_(WORK|S3_KEK|ADMIN_PASSWORD|ORGANIZATION_SECRET|WEBHOOK_KEY|[A-Z]+_IMAGE)='; } >> "$WORK/candidate.env"
fi
echo "candidate stack ready at $ORIGIN"
