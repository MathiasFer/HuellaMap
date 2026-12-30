# ADR 0011: Path of a push channel for the Map

## Decision

If the Map gets push updates, its WebSocket goes through the **existing public load balancer**, with one listener rule to the Map task. No WebSocket API is
created in API Gateway. Nothing is implemented now: Map has no push channel, and the web asks for the data again.

## Reasons

| | Public load balancer | WebSocket API of API Gateway |
|---|---|---|
| New resources | One listener rule | A second API, its stage and integrations |
| AWS Academy | No role | Connection handling needs integrations and permissions that were not checked with `LabRole` |
| Code | A normal WebSocket endpoint in Map | Map must store connection identifiers and call the management API to send |
| Same origin as the web | Yes | No, another host name |

The current gateway is an HTTP API. API Gateway offers WebSocket as a different type of API, so the current one cannot carry it.
The load balancer supports WebSocket without configuration.

## Consequences

- The load balancer closes a connection after 60 seconds without data by default. The channel needs a heartbeat below that time.
- The limits and the token check of the gateway do not apply. Map must limit the connections and only send the public data that its API already gives.
- A connection stays in one task. With more than one task, each one must read every event.
- A teardown of QA closes the connections, so the client must connect again and read the current state first.

## Evidence

AWS documentation, read on 2026-12-30. Not tested in an AWS account.

- [Listeners](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-listeners.html): "Application Load Balancers provide native support for WebSockets."
- [Load balancer attributes](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/edit-load-balancer-attributes.html): the idle timeout is 60 seconds by default, and at most 4000.
- [API Gateway overview](https://docs.aws.amazon.com/apigateway/latest/developerguide/api-gateway-overview-developer-experience.html): REST, HTTP and WebSocket are separate types of API.
