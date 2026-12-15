#!/usr/bin/env bash
# Transfer OCI descriptors and blobs without converting formats or rebuilding images.
set -euo pipefail
mode="${1:?}"; manifest="${2:?}"; registry="${3:?}"; directory="${4:?}"
[[ "$registry" =~ ^[0-9]{12}[.]dkr[.]ecr[.]us-east-1[.]amazonaws[.]com$ ]]
[[ "$mode" == export || "$mode" == import ]]
list="$(jq -er '
  (.services + .projections + [.web]) as $entries |
  if ($entries | map(.name) | sort) == ["analytics-service","identity-service","reports-service","search-service","web"]
     and all($entries[]; .repository == ("huellamap/" + .name) and (.digest | test("^sha256:[a-f0-9]{64}$")))
  then $entries[] | [.name,.repository,.digest] | @tsv else error("incomplete clean release") end
' "$manifest")"
while IFS=$'\t' read -r name repository digest; do
  path="$directory/$name"
  if [[ "$mode" == export ]]; then
    mkdir -p "$path"
    skopeo copy --all --preserve-digests --authfile "$HOME/.docker/config.json" \
      "docker://$registry/$repository@$digest" "dir:$path"
    printf '%s  %s\n' "${digest#sha256:}" "$path/manifest.json" | sha256sum -c -
  else
    printf '%s  %s\n' "${digest#sha256:}" "$path/manifest.json" | sha256sum -c -
    found="$(aws ecr describe-images --repository-name "$repository" --image-ids "imageDigest=$digest" \
      --query 'imageDetails[0].imageDigest' --output text 2>&1)" || {
      [[ "$found" == *'(ImageNotFoundException)'* ]] || { echo "::error::Could not verify $repository."; exit 1; }
      skopeo copy --all --preserve-digests --authfile "$HOME/.docker/config.json" \
        "dir:$path" "docker://$registry/$repository:qa-${digest#sha256:}"
      found="$(aws ecr describe-images --repository-name "$repository" --image-ids "imageDigest=$digest" \
        --query 'imageDetails[0].imageDigest' --output text)"
    }
    [[ "$found" == "$digest" ]]
  fi
done <<< "$list"
