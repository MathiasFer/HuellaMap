#!/usr/bin/env bash
# Pull request branch and title policy (Branch Policy workflow, tests/cicd/test-branch-policy.sh).
#
#   SOURCE, TARGET, PR_TITLE, SOURCE_REPO, TARGET_REPO   the pull request
#   AUTHORIZED_RELEASE                                   repository variable PROD_RELEASE_BRANCH: the one
#                                                        release/* branch the owner currently allows
#
#   feature/HM-<n>-slug                  -> dev    HM-<n>: text
#   fix|docs|maintenance/HM-<n>-slug     -> dev    HM-<n>: text
#   fix|docs|maintenance/slug            -> dev    type: text, without an issue key
#   dev                                  -> qa
#   qa                                   -> prod
#   release/prod-<NN>-slug (authorized)  -> prod   PROD <NN>: text
set -euo pipefail

reject() { echo "::error::$1"; exit 1; }

slug='[a-z0-9]+(-[a-z0-9]+)*'
types='fix|docs|maintenance|ci|chore|build|test|refactor'

[[ "$SOURCE_REPO" == "$TARGET_REPO" ]] || reject "External repositories are not allowed."

case "$TARGET" in
  dev)
    if [[ "$SOURCE" =~ ^(feature|fix|docs|maintenance)/(HM-[1-9][0-9]*)-$slug$ ]]; then
      issue="${BASH_REMATCH[2]}"
      [[ "$PR_TITLE" =~ ^$issue:\ [^[:space:]] ]] || reject "PR title must start with '$issue: ' and a description."
    elif [[ "$SOURCE" =~ ^(fix|docs|maintenance)/$slug$ ]]; then
      # A lowercase key is a mistake, not a branch without an issue.
      [[ ! "$SOURCE" =~ /hm-[0-9] ]] || reject "Write the issue key in uppercase: ${SOURCE/\/hm-//HM-}"
      [[ "$PR_TITLE" =~ ^($types)(\([a-z0-9-]+\))?:\ [^[:space:]] ]] ||
        reject "PR title must start with one of: ${types//|/, } followed by ': ' and a description."
    else
      reject "Invalid branch name. Use feature/HM-14-description, or fix/, docs/ or maintenance/ with an optional issue key."
    fi
    ;;
  qa)
    [[ "$SOURCE" == dev ]] || reject "Only dev can merge into qa."
    ;;
  prod)
    if [[ "$SOURCE" =~ ^release/prod-([0-9]{2})-$slug$ ]]; then
      number="${BASH_REMATCH[1]}"
      [[ -n "${AUTHORIZED_RELEASE:-}" && "$SOURCE" == "$AUTHORIZED_RELEASE" ]] ||
        reject "$SOURCE is not authorized. The repository owner authorizes one increment at a time in the PROD_RELEASE_BRANCH variable."
      [[ "$PR_TITLE" =~ ^PROD\ $number:\ [^[:space:]] ]] || reject "PR title must start with 'PROD $number: ' and a description."
    elif [[ "$SOURCE" != qa ]]; then
      reject "Only qa or an authorized release/prod-<NN>-description branch can merge into prod."
    fi
    ;;
  *)
    reject "Invalid target branch."
    ;;
esac

echo "Branch policy validated: $SOURCE -> $TARGET"
