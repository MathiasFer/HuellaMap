#!/usr/bin/env bash
# Select the exact validated QA release for an approved QA revision and verify its evidence.
# Shared by deploy-prod.yml (after the qa -> prod merge) and prod-promotion-gates.yml (on the pull
# request). Requires QA read credentials, GH_TOKEN and GITHUB_OUTPUT.
#   select-qa-release.sh <expected-qa-commit> <target-commit> <output-manifest>
set -euo pipefail
EXPECTED_COMMIT="${1:?}"; TARGET_COMMIT="${2:?}"; OUT="${3:?}"
source scripts/lib/release.sh
work="$(mktemp -d)"
base="/huellamap/qa/app/releases"
mkdir -p "$work/candidates"

names="$(aws ssm get-parameters-by-path --path "$base" --recursive \
  --query 'Parameters[].Name' --output text)"
for name in $names; do
  id="${name##*/}"
  if [[ "$id" == "active" || "$id" == "previous" ]]; then
    continue
  fi
  aws ssm get-parameter --name "$name" \
    --query Parameter.Value --output text > "$work/candidates/$id.json"
done

shopt -s nullglob
candidate_list=("$work"/candidates/*.json)
shopt -u nullglob
if ((${#candidate_list[@]} == 0)); then
  echo "::error::No release manifests exist under $base; promotion fails closed (missing release)."
  exit 1
fi

# Exact selection on the QA revision approved in the pull request:
# no ancestry heuristics, fail closed on missing/incompatible/
# ambiguous releases.
release_select_exact "$EXPECTED_COMMIT" qa "${candidate_list[@]}"
qa_run_id="$(jq -er '.quality_gates.workflow_run_id' "$RELEASE_SELECTED_FILE")"
attempt="$(jq -er '.quality_gates.workflow_run_attempt' "$RELEASE_SELECTED_FILE")"
[[ "$qa_run_id" =~ ^[1-9][0-9]*$ && "$attempt" =~ ^[1-9][0-9]*$ ]]
qa_run="$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$qa_run_id")"
if ! jq -e --arg commit "$EXPECTED_COMMIT" --arg attempt "$attempt" '
  .status == "completed"
  and .conclusion == "success"
  and .head_sha == $commit
  and (.run_attempt | tostring) == $attempt
  and .head_branch == "qa"
  and (.event == "push" or .event == "workflow_dispatch")
  and .path == ".github/workflows/deploy-qa.yml"
' <<<"$qa_run" >/dev/null; then
  echo "::error::QA gate run $qa_run_id is missing, unsuccessful, or does not match the approved commit; promotion fails closed."
  exit 1
fi
evidence_dir="$(mktemp -d)"
gh run download "$qa_run_id" --name "qa-quality-gates-$RELEASE_SELECTED_ID" --dir "$evidence_dir"
gh api --paginate --slurp "repos/$GITHUB_REPOSITORY/actions/runs/$qa_run_id/attempts/$attempt/jobs" > "$evidence_dir/jobs.json"
python3 scripts/release-evidence.py verify "$RELEASE_SELECTED_FILE" "$EXPECTED_COMMIT" "$qa_run_id" "$evidence_dir/release.json" --attempt "$attempt" --target "$TARGET_COMMIT" --jobs "$evidence_dir/jobs.json"
candidate_run="$(jq -er .quality_gates.candidate.run_id "$RELEASE_SELECTED_FILE")"
candidate_attempt="$(jq -er .quality_gates.candidate.attempt "$RELEASE_SELECTED_FILE")"
candidate="$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$candidate_run")"
jq -e --arg attempt "$candidate_attempt" --arg head "$(jq -er .quality_gates.candidate.head_sha "$RELEASE_SELECTED_FILE")" '
  .event == "pull_request" and .path == ".github/workflows/qa-candidate.yml" and .head_sha == $head
  and .status == "completed" and .conclusion == "success" and (.run_attempt | tostring) == $attempt' <<<"$candidate" >/dev/null \
  || { echo "::error::Pre-merge QA Candidate run $candidate_run is missing or does not match the release."; exit 1; }
cp "$RELEASE_SELECTED_FILE" "$OUT"
{
  echo "qa_run_id=$qa_run_id"
  echo "qa_attempt=$attempt"
  echo "candidate_run_id=$candidate_run"
  echo "candidate_attempt=$candidate_attempt"
  echo "release_id=$RELEASE_SELECTED_ID"
} >> "$GITHUB_OUTPUT"
echo "Verified QA workflow run $qa_run_id for exact commit $EXPECTED_COMMIT."
