#!/usr/bin/env bash
# After a gate failed and before its stack is removed: what stopped, and why. It changes nothing and always ends well, so it
# never hides the failure. The stack only has synthetic data, and no environment variable is printed.
set -uo pipefail
project="${1:-hm-candidate}"
mapfile -t ids < <(docker ps -aq --filter "label=com.docker.compose.project=$project")
echo "### Containers"
if ((${#ids[@]})); then
  docker inspect "${ids[@]}" --format '{{.Name}} {{.State.Status}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}} started={{.State.StartedAt}} finished={{.State.FinishedAt}}'
  docker stats --no-stream --format '{{.Name}} cpu={{.CPUPerc}} memory={{.MemUsage}}' | sort
fi
echo "### Host"
free -m 2>/dev/null; df -h / | tail -1
sudo -n dmesg -T 2>/dev/null | grep -iE 'out of memory|oom-kill|killed process' | tail -20
echo "### Crash or memory errors of Reports"
docker logs "$project-reports-service-1" 2>&1 | grep -aE '^(#|[VCJj]  |siginfo|Current thread)|OutOfMemoryError|StackOverflowError' | head -60 | cut -c1-300
for service in gateway reports-service postgres; do
  echo "### Last lines of $service"
  docker logs --tail 25 "$project-$service-1" 2>&1 | cut -c1-300
done
exit 0
