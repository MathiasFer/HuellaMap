# Local HuellaMap observability

This Compose project runs Prometheus, Grafana and one HTTP probe exporter. It is
separate from the application projects. Run it alongside the services you want
to observe. It does not start or replace their databases, workers or brokers.

## Configure and start

1. Keep two files out of Git, in the ignored folder `private/` or in another place: the Grafana admin password (`OBS_GRAFANA_PASSWORD_FILE`) and the secret of the
   `observability` client (`OBS_CLIENT_SECRET_FILE`), a random value without a final line break. Run
   `infrastructure/realm/reconcile.py` with the same value in `METRICS_CLIENT_SECRET`: it enables the client.
   Without that value the client stays disabled. See [Authentication](#authentication).
2. Opt in to JVM metrics on each service you run by setting
   `OBS_PROMETHEUS_ENABLED=true` and
   `MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE=health,info,metrics,prometheus` in
   that service's Compose environment as appropriate. Rebuild only those images.
   Preserve the service's normal endpoint exposure when adding `prometheus`.
   Keycloak already exports metrics on its management listener.
3. Run the following in PowerShell from the repository root. Use the actual
   names from `docker ps`, without changing their existing network attachments.

   ```powershell
   docker compose -p hm-observe -f infrastructure/observability/compose.yaml up -d
   docker network connect --alias reports-service huellamap-observability-targets <reports-container>
   docker network connect --alias identity-service huellamap-observability-targets <identity-container>
   ```

   Repeat for `search-service`, `analytics-service`, `map-service`,
   `organization-service`, `scraper-service`, `enrichment-service` and
   `deduplication-service`. The two FastAPI workers and the scraper CLI are
   not substitutes for their internal health APIs in local Compose.

4. Sign in to Grafana at `http://127.0.0.1:3000`. The **HuellaMap** folder
   contains the three provisioned dashboards. Change `OBS_GRAFANA_PORT` if
   needed. The independent query subnet defaults to `172.30.248.0/28`.
   Set `OBS_QUERY_PREFIX` to an unused three-octet private prefix if it conflicts.
5. When finished, disconnect the application containers from
   `huellamap-observability-targets`, then run
   `docker compose -p hm-observe -f infrastructure/observability/compose.yaml down`.
   Disconnect only the monitoring network. Collector volumes can be retained
   for local work.

## Authentication

Nobody renews a token by hand. Prometheus signs in to Keycloak as the service account `observability`
(client credentials) and asks for another token before the previous one expires, 5 minutes in this realm.

- **One role, `METRICS_READER`.** It opens only `/actuator/prometheus` of Reports, Search, Analytics, Map and
  Organization. `ADMIN`, `USER` and `ORGANIZATION` cannot read that endpoint.
- **It is not a person.** Keycloak gives `USER` to every account, also to this one. The client has
  `fullScopeAllowed: false`, so its token never has that role. Reports and Organization also refuse the account in
  the operations of people.
- **Disabled by default.** The versioned realm has no secret and the client is off. A failed sign-in only stops
  the metrics: the readiness probes do not use it.
- To rotate the secret, run the reconciliation with the new value and replace the file.

## Coverage and privacy

- Readiness is probed for all nine services. An unavailable or unattached target
  has `probe_success=0`. Keycloak uses its private port 9000 under `/auth`.
- JVM process CPU and used memory are exported where present. The API dashboard
  uses Spring's existing HTTP instruments. Reported p95 requires histogram
  buckets, and missing series remain absent. Probe duration is a separate
  health measurement. The Python APIs have readiness probes and no invented
  request rates or latency distributions.
- Outbox backlog, age and quarantine come from Reports. The projection panes
  reuse the existing Search, Analytics and Map consumer meters. Prometheus
  discards HTTP series outside the explicit route-template allowlist; it never
  scrapes the request body, response body, query values or headers as labels.
- The probe and Prometheus listeners bind only to the dedicated query network.
  They have no published host ports. Grafana requires sign-in and listens on
  host loopback. Never attach unrelated containers to the query network. Keep
  the metrics endpoint out of ALB and API Gateway routes.
- For MQTT, point `OBS_MQTT_METRICS_DIR` at a private local directory. Launch
  `py -3 infrastructure/observability/mqtt_metrics.py $env:OBS_MQTT_METRICS_DIR`
  where the existing `huellamap-mqtt-monitor` container is running. Start the
  same Compose project with `--profile mqtt up -d`. The adapter reads the
  existing monitor's last run and timestamp and publishes only numeric
  state, counters and age. It neither subscribes nor looks at source data.
  The static endpoint has no host port. An absent or disconnected monitor
  yields no MQTT sample. The heartbeat threshold can be aligned with the
  monitor with `--heartbeat-limit`. Scraper is an on-demand task in QA,
  so absence of a running scrape target is not a failed collection. Interpret
  the heartbeat alert in the context of an active run.

## Optional ephemeral QA

The default plan is unchanged. In a separately reviewed QA runtime configuration,
enable `observability` to create only the scoped SSM Session document on the
existing data host. The clean-account input generator can carry the flag from
`infrastructure/terraform/environments/clean.json` under `qa.observability`
when the owner approves it. The feature refuses PROD or a missing data host.
The document belongs to the disposable QA state and can be removed in `down`.

The flag does not install containers, and **the metrics do not work in QA yet**. Three things are pending, and each
one needs approval because it changes AWS:

1. **Targets.** The ECS tasks get another private address in every start, and the Docker names of this
   Compose project do not exist there. Something has to write the current addresses for Prometheus.
2. **Network.** The security groups of the services accept port 8080 only from their load balancer. The data host
   needs its own rule. The metrics must stay out of the load balancer and API Gateway routes. The connection
   between the host and the tasks is HTTP inside the VPC, so the token would travel without TLS.
3. **Secret.** `organization/service-client-secret` is the model: a generated `SecureString`, passed to the realm
   task as `METRICS_CLIENT_SECRET`. The backup already copies every parameter of the environment.

Nothing here has to survive a teardown: the dashboards come from Git, the metrics last 3 days and can be lost, and
`down` accepts the SSM document as disposable. Without the flag, a reconstruction creates nothing of this.

The SSM document scopes the destination to Grafana on port 3000 and does not
grant access. The QA operator still needs a policy permitting this document for
the specific data host. Use the named document and open Grafana at loopback
port 13000. The stack adds no compute, load balancer, VPC endpoint or network
ingress rule, and the Compose storage uses existing disk space. Finishing AWS
runtime validation requires a separately approved maintenance window.

## Validate

```powershell
py -3 infrastructure/observability/smoke.py
```

The smoke starts only an isolated fixture and the monitoring containers. It
checks nine healthy probe series, that Prometheus requests its own token and the five endpoints accept it,
dropping a raw URI, MQTT numeric series, dashboard provisioning, denial of
anonymous dashboard queries and no monitoring port publication. It measures
actual container memory and then removes its project. It does not substitute
for a live QA acceptance run.


### Measured footprint

The disposable local smoke measured 118 MiB: Grafana 83, Prometheus 23, the probe exporter 9 and the MQTT endpoint 2.
It is the fixture baseline, not a peak on the QA data host. The configured limits add up to 608 MiB, or 576 MiB
without MQTT.

The limits of the data host containers already add up to 5,880 MiB of the 8,192 MiB of a `t3.large`. With this project
they are 6,488 MiB, so about 1.6 GiB are left for the system, Docker, the SSM agent and the disk cache. It fits only
if those containers do not reach their limits together. Measure the real use of the host first, and do not
activate it with less than 1 GiB available.

The proposal adds an SSM document and no metered compute, disk allocation or
network attachment. Estimated incremental infrastructure allocation is USD 0
per hour if the current host and disk have headroom. Logs, image transfer and
host resizing would change the estimate. Check capacity under
representative workload before approving activation, and keep the exporter and
dashboards off if there is not adequate headroom.
