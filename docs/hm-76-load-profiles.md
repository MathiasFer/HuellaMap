# Load profiles of HM-76

Two questions, two profiles. One never answers for the other.

| | Capacity of a service | Limit of the public gateway |
|---|---|---|
| Question | Does each service answer 50 users for 2 minutes with p95 < 500 ms and less than 1% of errors? | Does API Gateway accept what it must, refuse the rest with 429, and recover? |
| Script | [`service-capacity.sh`](../tests/load/service-capacity.sh) | [`gateway-limits.js`](../tests/load/gateway-limits.js) |
| Where | The disposable candidate stack, with the CPU and memory of the QA tasks. It has no API Gateway | QA, through its public address, in 65 seconds |
| It does not prove | Anything about the network to AWS, RDS, the load balancers or the public gateway | How many users a service can attend |

## Why both

API Gateway accepts 5 requests per second for each of its routes, with bursts of 10 (`infrastructure/terraform/stacks/clean-platform/gateway.tf`). 50 users make about 45. On 2027-01-01 it refused 89% of them on Search, Map and Analytics: the profile of #214 cannot pass there, and its latency then is the one of the refusals. The list and the detail of Reports go through the load balancer without that limit.

The limit is a protection and stays. Access to the private load balancer from another place than the gateway would need a new network rule in QA, so the capacity is measured outside QA.

## Results of 2027-01-01

**Capacity**, images of candidate 53139559065, 0.5 vCPU and 2 GiB for each service, 50 users, 2 minutes, a pause of 1 s ([run](https://github.com/MathiasFer/HuellaMap/actions/runs/53189742328)):

| API | Requests | p95 ms | Errors | Below 500 ms |
|---|---:|---:|---:|---|
| Reports, list | 5,750 with the detail | 292 | 0% | Yes |
| Reports, detail | | 103 | 0% | Yes |
| Search | 5,820 | 121 | 0% | Yes |
| Map | 5,854 | 108 | 0% | Yes |
| Organization | 5,791 | 174 | 0% | Yes |
| Analytics, mix of a dashboard | 5,111 | **770** | 0% | **No** |

Analytics passes its own threshold of 1,000 ms ([HM-38](hm-38-qa-integration-validation.md)), not the 500 ms of #214.

**Gateway** in QA, route of Search:

| Phase | Requests | Result |
|---|---:|---|
| 4 per second, 30 s | 121 | All 200, p95 347 ms |
| 30 per second, 10 s | 301 | 236 answers 429, the rest 200 |
| 2 per second, 10 s | 21 | All 200 |

## Open decision

#214 asks for the 500 ms "on the covered endpoints", and does not say if the public gateway is part of the measurement. The owner decides if the capacity profile satisfies it. Until then it counts only as the capacity of the services.
