# Scraper telemetry over MQTT (HM-70)

State of the runs of the Scraper, for the administrators. It is not a domain event: Kafka and RabbitMQ keep their roles, and no service may react to it.

| Topic | Messages | When |
|---|---|---|
| `<environment>/scraper/telemetry/run` | `STARTED`, `PROGRESS`, `FINISHED` | At the start, after each source and at the end. `FINISHED` says `COMPLETED` or `FAILED` |
| `<environment>/scraper/telemetry/heartbeat` | `HEARTBEAT` | Every 30 seconds while a run is open |

QoS 1 and retained, so a monitor that starts later reads the last state. After a rebuild of the broker, the Scraper sends the last `FINISHED` again with its original date. The [schema](v1/schema.json) only accepts counts and dates.
