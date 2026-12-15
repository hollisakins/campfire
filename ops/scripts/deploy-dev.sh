#!/usr/bin/env bash
# Deploy one commit of `dev` to the STAGING stack (dev.campfire-jwst.org):
# migrations into the staging database, then the staging web image, then a
# health gate with automatic rollback. Production is not touched.
#
#   ops/scripts/deploy-dev.sh <git sha>
#
# Forced command of the staging deploy key, called by
# .github/workflows/deploy-staging.yml:
#   restrict,command="/srv/campfire/repo/ops/scripts/deploy-dev.sh" ssh-ed25519 ... (staging)
# in which case the sha comes from $SSH_ORIGINAL_COMMAND ("deploy <sha>").
#
# This script lives in the PRODUCTION checkout (it follows main) on purpose: a
# commit on dev can change what staging runs, but not how it is deployed. It
# moves only $REPO_DEV (default /srv/campfire/repo-dev) and only touches the
# campfire-dev compose project. Refusals, in order:
#   - anything but "deploy <40-hex sha>"
#   - a sha that is not on origin/dev
#   - a $REPO_DEV that is the production checkout
#   - staging env files that fail check_dev_env (scripts/lib.sh)
#
# The whole body is a function called on the last line: deploy.sh moves the
# production checkout this file lives in, and bash reads scripts
# incrementally, so a production deploy landing mid-run would otherwise splice
# the new file into this run.
set -euo pipefail

main() {
  local OPS_DIR PROD_REPO DEV_ROOT DEV_ENV WEB_DEV_ENV SHA verb arg
  OPS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  PROD_REPO="$(cd "${OPS_DIR}/.." && pwd -P)"
  # shellcheck source=lib.sh
  source "${OPS_DIR}/scripts/lib.sh"

  DEV_ROOT="${DEV_ROOT:-/srv/campfire/dev}"
  DEV_ENV="${DEV_ROOT}/dev.env"
  WEB_DEV_ENV="${DEV_ROOT}/web-dev.env"

  SHA="${1:-}"
  if [[ -z "$SHA" && -n "${SSH_ORIGINAL_COMMAND:-}" ]]; then
    read -r verb arg _ <<<"$SSH_ORIGINAL_COMMAND"
    [[ "$verb" == "deploy" ]] || { echo "refused: ${SSH_ORIGINAL_COMMAND}" >&2; exit 2; }
    SHA="$arg"
  fi
  [[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "usage: deploy-dev.sh <full 40-hex git sha>" >&2; exit 2; }

  check_dev_env "$DEV_ENV" "$WEB_DEV_ENV" "${OPS_DIR}/.env" "${OPS_DIR}/web.env" \
    || { echo "refused: staging env files failed check_dev_env" >&2; exit 4; }
  load_env "$DEV_ENV"

  local REPO_DEV="${REPO_DEV:-/srv/campfire/repo-dev}"
  [[ -d "${REPO_DEV}/.git" ]] || { echo "missing staging checkout ${REPO_DEV}" >&2; exit 1; }
  if [[ "$(cd "$REPO_DEV" && pwd -P)" == "$PROD_REPO" ]]; then
    echo "refused: REPO_DEV is the production checkout" >&2; exit 3
  fi

  local DEV_WEB_PORT="${DEV_WEB_PORT:-3100}" DEV_POSTGRES_PORT="${DEV_POSTGRES_PORT:-5433}"
  local SUPABASE_CLI_VERSION="${SUPABASE_CLI_VERSION:-2.120.0}"
  local HEALTH_URL="http://127.0.0.1:${DEV_WEB_PORT}/api/health"
  local TAG_FILE="${DEV_ROOT}/web-tag" LOG_FILE="${DEV_ROOT}/deploys-dev.log"

  # Shared with dev-refresh.sh: a deploy waits for a running refresh (2-3 min).
  exec 9>"${DEV_ROOT}/.lock"
  flock -w 900 9 || { echo "staging is locked (refresh or another deploy)" >&2; exit 1; }

  log() { printf '[deploy-dev %s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
  dcompose() {
    docker compose -p campfire-dev -f "${REPO_DEV}/ops/docker-compose.dev.yml" \
      --env-file "$DEV_ENV" "$@"
  }
  wait_healthy() {
    local deadline=$(( $(date +%s) + ${1:-90} )) body
    while (( $(date +%s) < deadline )); do
      if body="$(curl -fsS -m 5 "$HEALTH_URL" 2>/dev/null)"; then log "healthy: ${body}"; return 0; fi
      sleep 3
    done
    return 1
  }

  local PREV=""
  [[ -f "$TAG_FILE" ]] && PREV="$(cat "$TAG_FILE")"
  log "deploying ${SHA} to staging (previous: ${PREV:-none})"

  git -C "$REPO_DEV" fetch -q origin
  if ! git -C "$REPO_DEV" merge-base --is-ancestor "$SHA" origin/dev 2>/dev/null; then
    echo "refused: ${SHA} is not on origin/dev" >&2; exit 3
  fi
  git -C "$REPO_DEV" checkout -q --detach "$SHA"

  if [[ "$(docker inspect --format '{{.State.Health.Status}}' campfire-dev-db 2>/dev/null)" == "healthy" ]]; then
    log "applying migrations to the staging database"
    local DB_URL="postgresql://postgres:${POSTGRES_PASSWORD}@127.0.0.1:${DEV_POSTGRES_PORT}/postgres?sslmode=disable"
    ( cd "$REPO_DEV" && npx -y "supabase@${SUPABASE_CLI_VERSION}" db push --db-url "$DB_URL" --yes )
  else
    log "staging database not running; skipping migrations (the next refresh applies them)"
  fi

  log "pulling web image :dev-${SHA}"
  export WEB_TAG="dev-${SHA}"
  dcompose pull -q web-dev
  dcompose up -d --no-deps web-dev

  if wait_healthy 120; then
    echo "$WEB_TAG" > "$TAG_FILE"
    echo "$SHA $(date -u +%FT%TZ)" >> "$LOG_FILE"
    log "deployed ${SHA}"
    prune_dev_images "${WEB_IMAGE:-ghcr.io/hollisakins/campfire-web}" "$WEB_TAG" "$PREV"
    exit 0
  fi

  log "health check failed; rolling back to ${PREV:-none}"
  dcompose logs --no-color --tail 50 web-dev || true
  if [[ -n "$PREV" && "$PREV" != "$WEB_TAG" ]]; then
    export WEB_TAG="$PREV"
    dcompose up -d --no-deps web-dev
    if wait_healthy 120; then log "rolled back to ${PREV}"; else log "ROLLBACK FAILED: staging web is down"; fi
  fi
  exit 1
}

# prune_dev_images IMAGE KEEP...: remove dev-* tags of IMAGE except the three
# newest and the ones named. Production's images (bare sha, :main) are never
# matched; an image a container still uses refuses removal, harmlessly.
prune_dev_images() {
  local image="$1"; shift
  local keep=" $* " n=0 tag
  while read -r tag; do
    n=$((n + 1))
    (( n <= 3 )) && continue
    [[ "$keep" == *" ${tag} "* ]] && continue
    docker image rm "${image}:${tag}" >/dev/null 2>&1 || true
  done < <(docker image ls "$image" --format '{{.CreatedAt}}\t{{.Tag}}' \
             | sort -r | cut -f2 | grep -E '^dev-[0-9a-f]{40}$' || true)
}

main "$@"
exit
