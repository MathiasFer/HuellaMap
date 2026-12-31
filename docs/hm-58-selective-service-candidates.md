# HM-58 — Candidate and release of the nine services

## Scope of a candidate

| Pull request | Images | Evidence |
|---|---|---|
| `dev` to `qa` | The nine services and the web | The four gates, and the extra jobs and steps below |
| Increment to `prod` | Identity, Reports, Search and Analytics, as before | The four gates |

A candidate has the four core images or exactly the nine. `candidate-evidence.py`, `clean-qa-delivery.py` and `release-evidence.py` refuse any other set.

**Selection.** `CANDIDATE_EXTENSIONS` is a JSON list with the new services that `candidate-images.py` adds. An image is built again only when its
`build_inputs_sha256` changes. Otherwise the archive of the approved candidate is reused, so its digest stays the same. The approved candidate
needs its reviewed SHA-256.

**Extra evidence.** `verify-run` requires these in the same attempt, only for a candidate with nine images. A skipped step does not count.

- `New service tests (unit|functional, <service>)`: ten jobs. The Unit and Functional gates also fail if one fails.
- Load Tests, step "Load the Search, Map and Organization APIs and the post pipeline" (`tests/load/new-services.sh`).
- End-to-End Tests, step "Direct, external and organization publication on the nine services" (`tests/e2e/test_integrated_services_e2e.py`).

## Release and rollback

- The manifest lists the new services in `projections`. With nine services it is larger than the 4 KB of a standard SSM parameter, so Deploy QA
  uses Intelligent-Tiering. An advanced parameter has a limit of 8 KB and a small monthly cost.
- The plan checker accepts only the image change of the services that changed. The Scraper has no ECS service: its schedule follows its new revision.
- A rollback between two releases with nine services uses the same check.
- **Limit:** a rollback from nine services to an earlier release with four is refused. The new services must be turned off first.
- **Limit:** PROD refuses a release with nine services.

## Before the first release

1. `clean_account.py integration` must have enabled the five services. This creates their ECR repositories, which staging needs.
2. `QA_ECS_BINDINGS` needs the five entries of [the delivery guide](clean-platform-delivery.md).

## Run it locally

`GITHUB_SHA`, `PROJECTION_RDS_CA_SHA256` and `CANDIDATE_EXTENSIONS` must be set, and the tree must be committed.

```bash
python3 scripts/candidate-images.py <candidate>
tar -czf <candidate>/frontend.tgz -C frontend/dist .      # after npm run build
python3 scripts/candidate-evidence.py record <candidate> "$(git rev-parse 'HEAD^{tree}')" "$(git rev-parse HEAD)" "$(git rev-parse origin/dev)"
bash scripts/candidate-stack.sh up <candidate> <work>
bash scripts/candidate-stack.sh down <work>
```

`COMPOSE_PROJECT_NAME` gives the stack another name when a `hm-candidate` project already exists. Use the same value for the tests and for `down`.

## Pending

Two consecutive runs of the workflow, the manifests before and after a change in one service, and a rollback in QA. Local results do not replace them.
