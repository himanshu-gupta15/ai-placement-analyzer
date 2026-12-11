#!/usr/bin/env bash
# Deploy one commit to one Render service and wait until it is live.
#   render-deploy.sh <service-id> <commit-sha>      (needs RENDER_API_KEY in the environment)
# Render builds the service's Dockerfile at that commit and, for the API, runs its
# pre-deploy command (migrations) before switching traffic. Fails if the deploy fails.
set -euo pipefail

service="$1"
commit="$2"
api="${RENDER_API_URL:-https://api.render.com/v1}" # overridden only in tests
: "${RENDER_API_KEY:?RENDER_API_KEY is required}"

auth=(-H "Authorization: Bearer ${RENDER_API_KEY}" -H "Accept: application/json")

deploy_id="$(
  curl -fsS -X POST "${api}/services/${service}/deploys" "${auth[@]}" \
    -H "Content-Type: application/json" \
    -d "{\"commitId\": \"${commit}\", \"clearCache\": \"do_not_clear\"}" | jq -r '.id'
)"
[ -n "$deploy_id" ] && [ "$deploy_id" != "null" ] || { echo "::error::Render did not start a deploy"; exit 1; }
echo "Render deploy ${deploy_id} started for ${service} at ${commit}"

for _ in $(seq 1 120); do  # up to 30 minutes
  status="$(curl -fsS "${api}/services/${service}/deploys/${deploy_id}" "${auth[@]}" | jq -r '.status')"
  case "$status" in
    live)
      echo "deploy ${deploy_id} is live"
      exit 0
      ;;
    build_failed | update_failed | pre_deploy_failed | canceled | deactivated)
      echo "::error::Render deploy ${deploy_id} ended with status ${status}"
      exit 1
      ;;
  esac
  sleep 15
done
echo "::error::Render deploy ${deploy_id} did not finish in time (last status ${status})"
exit 1
