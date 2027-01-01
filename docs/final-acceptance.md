# Final acceptance: two cycles, the rollback and the open issues

Prepared offline on 2026-12-31, after [session 2B](qa-migration-session-2.md#result-of-session-2b). **Nothing here has run.** Each session in AWS, each promotion to `qa` and each deployment needs
the authorization of the owner. PROD and the previous account are not part of it.

## What changed since 2B

| Finding of 2B | Correction | Expected effect |
|---|---|---|
| About 740 requests to S3 and ECS, one after another | At most six at a time (#275) | Backup, its verifications and the one at the start of `up` |
| Target groups of Reports, Search, Analytics, Map and Identity drained for 300 s, the default of AWS | 30 s in QA, and still 300 s in PROD | Stop from 8.4 to about 4 minutes |
| `up` took 45.3 minutes, and the criterion is 45 | It verified 151 files one by one (about 3 minutes) and copied two new images (about 2) | 40 to 42, with the images already in the registry |
| 21 of 2806 requests of the load gate failed | 20 were the DNS of the GitHub runner. The address is now resolved before measuring. The limits do not change | DNS failures no longer count as errors of QA |
| The Analytics check failed with a count hidden by privacy | The check accepts a hidden count only when the rule of five explains it | |

**These times are estimates.** `down` took 73.3 minutes, and 30 to 35 are expected. Only a real run proves the criterion, and no check is skipped to reach it.

## Session 3: the two cycles

With the sealed release `qa-1fce6b815c33-53060814051-1`, whose images are all in the registry. A cycle is `up`, its checks, and `down`.

| Step | Minutes | Accumulated |
|---|---:|---:|
| `session`, credentials and freeze verified | 5 | 5 |
| `up` of cycle 1 | 42 | 47 |
| `capture`, comparison, HTTPS, digests, and the smoke subset (Functional, Load baseline, one E2E) | 15 | 62 |
| `down` of cycle 1 | 35 | 97 |
| `up` of cycle 2. It needs 42 minutes and the 85 of a safe teardown | 42 | 139 |
| The same checks | 15 | 154 |
| `down` of cycle 2 | 35 | 189 |

The lab gives about 230 usable minutes. **Do not start `up` of cycle 2 with less than 130 minutes left.** If the first `down` is slower than expected, cycle 2 moves to the next session.

- No new image, event, secret or configuration change between the cycles. Any failure, retry, exception or unfinished check means that the cycle does not count, and the two must be consecutive.
- The time of `up` and `down` is the one that the tool prints. 45 and 35 minutes are limits, also by seconds.
- Each comparison needs 0 differences, every load balancer target healthy, and the digests of the sealed release.
- After each `up` also check the telemetry monitor and its stored state (#208), and the Supabase tables (#206).

## Session 4: second release and real rollback

Before the session and without AWS: merge `qa` into `dev` with a `maintenance/` pull request, open the promotion to `qa`, and complete its four gates. The candidate has the corrected instructions of Groq and the metrics
endpoints, so it changes the five Java services, Identity and Enrichment.

| Step | Minutes |
|---|---:|
| Copy the new images, and `up` with the sealed release | 50 |
| Turn the freeze off, stage, protected Terraform release, Deploy QA, load and E2E, seal of the new release | 50 |
| Rollback to `qa-1fce6b815c33-53060814051-1`, with the digests and a smoke test | 20 |
| Return to the new release, and a stable capture | 20 |
| Freeze, backup and `down` | 40 |
| **Total** | **180** |

**The rollback is compatible.** The workflow compares the SHA-256 of the Terraform inputs with the one stored in the seal. The inputs exported in 2B still give the sealed value, and they name only persistent
resources, so a teardown does not change them. Conditions:

1. **`observability` stays off until the rollback is finished.** It is part of those inputs, so turning it on makes every earlier seal incompatible. The same is true for the events, the integration services and their limits.
2. The rollback accepts only the active release or the previous one.
3. The image of Reports changes, so the workflow asks for `allow_reports_schema_rollback` and `recovery_approval`. On 2026-12-31 `dev` has no new Flyway migration after the sealed release. Verify it again with the real candidate. **This needs the approval of the
   owner for that run.**
4. #51 asks for 15 minutes or less and the previous digests. Measure the workflow from its start.
5. Enable the Rollback workflow only for the test, and disable it again.

**After the rollback**, the same session or a later one can turn on the metrics, which still need the discovery of the tasks, a network rule and the password of their account.

## Open issues of Sprints 3 and 4

Reviewed on 2026-12-31 against the criteria of each issue. None was closed in this review.

**Ready to close, once the owner agrees**

| Issue | Evidence |
|---|---|
| #204 HM-66 | Load gate in CI, and the baseline of 50 users for 2 minutes in [its table](hm-58-local-integration-scenarios.md#local-load-baseline-hm-66): p95 from 23 to 115 ms and no errors |

**Nearly ready: local work, without AWS**

| Issue | What is missing |
|---|---|
| #200 HM-62 | The documents of the nine services are in `contracts/openapi`. Run one documented example of each service, and record it |
| #202 HM-64, #215 HM-77 | CI runs Newman only for Enrichment. The other folders passed by hand. #215 also needs the collection through the gateway |
| #207 HM-69 | The quarantine is merged. Missing: Kafka stopped for 10 minutes with 50 changes, two publishers, and the alert that fires and clears |
| #205 HM-67 | Two runbooks written by Claude need another reviewer, and the owner has not signed the reviews |
| #240 HM-80 | The evaluation with labelled data, and the decision about photos. Automatic publication stays off |

**Need final evidence in QA**

| Issue | What is missing |
|---|---|
| #195 HM-57 | The two cycles, the real rollback and the independent review |
| #196 HM-58, #51 HM-37 | Two workflow runs where one service changes, consecutive manifests, and the rollback |
| #206 HM-68 | The smoke tests of the routes, including 429, after a reconstruction. The WebSocket decision is [ADR 0011](adr/0011-map-push-channel.md) |
| #208 HM-70 | The telemetry works in QA and survived a teardown. Missing: the alert in QA and the check after a rebuild in the two cycles |
| #239 HM-79 | The corrected Analytics check against QA, for the three roles |
| #203 HM-65, #212 HM-74 | The business processes in QA after a reconstruction, without leftover data |
| #211 HM-73 | The flows of an organization from the web in QA, and the map on Android and Windows |
| #214 HM-76 | Load against the baseline, publication with a consumer stopped, and the smoke test after a restoration |
| #72 HM-47 | 100 consecutive reports, the flag off and on, and the alerts |
| #213 HM-75, #216 HM-78 | The last ones. They consolidate the others, and #216 needs a reviewer who did not write the documents |

**Depend on somebody else**

| Issue | Dependency |
|---|---|
| #224 | Written authorization and DNS change of the university |
| #194 HM-56, #201 HM-63 | The bastion needs an instance profile other than `LabInstanceProfile`, and AWS Academy does not allow creating one. The isolation tests of #201 can run without it, but its audit record cannot |
| #206 and #240, in part | A permitted source of external posts |

## Order

1. Local: the three checks of #200, #202 and #207. They need one Docker stack at a time.
2. Session 3, with the two cycles.
3. Promotion, four gates and session 4, with the rollback. The QA checks of the table run in both sessions, in the time that is left.
4. Independent review, #216 and #213.

Preserve at every step the sealed release, the backups `20270101T004901Z` and `supabase-20270101T015211Z`, and the earlier ones.
