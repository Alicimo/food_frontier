#!/usr/bin/env bash
# Only use successful refreshes from the trusted branch. API/network errors
# must fail the run rather than silently triggering another large download.
set -euo pipefail

run_id=$(gh run list --workflow refresh.yml --branch main --status success \
  --json databaseId,event \
  --jq 'map(select(.event == "schedule" or .event == "workflow_dispatch"))[0].databaseId // empty')
if [[ -n "$run_id" ]]; then
  available=$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$run_id/artifacts" \
    --jq 'any(.artifacts[]; .name == "austrian-data" and .expired == false)')
  if [[ "$available" == true ]]; then
    gh run download "$run_id" --name austrian-data --dir snapshot
    test -s snapshot/food.sqlite
    echo "run_id=$run_id" >> "$GITHUB_OUTPUT"
    exit 0
  fi
fi
echo "::notice::No retained Austrian snapshot. A full refresh is needed."
