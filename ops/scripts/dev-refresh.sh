#!/usr/bin/env bash
# Rebuild the STAGING database from production's newest nightly dump, then
# apply dev's pending migrations on top.
#
#   ops/scripts/dev-refresh.sh            (campfire-dev-refresh.timer, 04:00 UTC)
#   ops/scripts/dev-refresh.sh --any-age  (by hand: accept a dump older than today)
#
# Runs after the 03:30 backup (done by ~03:41) and before production's 04:30
# matview refresh and 05:00 snapshot; about 2-3 minutes, during which staging
# is down. Lives in the production checkout, like deploy-dev.sh (see there),
# and touches only the campfire-dev compose project. Steps:
#   1. refuse unless check_dev_env passes and the newest dump is from today
#   2. stop staging, empty its data directory (through the db service's own
#      mount, so no other path can be hit), start a fresh cluster
#   3. dev_restore (scripts/lib.sh): grants identical to production
#   4. catch up to production: apply the migrations in the PRODUCTION
#      checkout (it sits at the deployed sha, so it holds exactly what
#      production has applied), so a migration deployed after the dump was
#      taken is on the copy too
#   5. verify: row counts, the signup trigger, and the schema/ACL fingerprint
#      equal to production's (read-only query on campfire-db); a mismatch
#      leaves staging DOWN, because the copy would not behave like production
#   6. apply dev's pending migrations (a failure here is reported, staging
#      still starts: this is the early warning before the next release)
#   7. deactivate every pg_cron job, ANALYZE, start the rest of the stack
# Pings $HEALTHCHECK_PING_URL_DEV_REFRESH (dev.env) on success, /fail otherwise.
#
# Step 4 is why the refresh can run at any hour: without it, any production
# deploy carrying a migration between the 03:40 dump and the refresh made the
# fingerprint differ (2026-12-04, #751). A production deploy landing DURING a
# refresh can still do that; re-run.
set -eEuo pipefail

main() {
  trap 'fail "unexpected error at line $LINENO"' ERR
  local OPS_DIR PROD_REPO DEV_ROOT DEV_ENV WEB_DEV_ENV ANY_AGE=0
  OPS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  PROD_REPO="$(cd "${OPS_DIR}/.." && pwd -P)"
  # shellcheck source=lib.sh
  source "${OPS_DIR}/scripts/lib.sh"
  [[ "${1:-}" == "--any-age" ]] && ANY_AGE=1

  DEV_ROOT="${DEV_ROOT:-/srv/campfire/dev}"
  DEV_ENV="${DEV_ROOT}/dev.env"
  WEB_DEV_ENV="${DEV_ROOT}/web-dev.env"
  PING="$(env_get "$DEV_ENV" HEALTHCHECK_PING_URL_DEV_REFRESH)"
  MIGRATION_ERROR=""

  check_dev_env "$DEV_ENV" "$WEB_DEV_ENV" "${OPS_DIR}/.env" "${OPS_DIR}/web.env" \
    || fail "staging env files failed check_dev_env"
  load_env "$DEV_ENV"

  local REPO_DEV="${REPO_DEV:-/srv/campfire/repo-dev}"
  local BACKUPS_DIR="${BACKUPS_DIR:-/srv/campfire/backups}"
  local DEV_POSTGRES_PORT="${DEV_POSTGRES_PORT:-5433}" DEV_WEB_PORT="${DEV_WEB_PORT:-3100}"
  local SUPABASE_CLI_VERSION="${SUPABASE_CLI_VERSION:-2.120.0}"
  local DB=campfire-dev-db
  [[ -d "${REPO_DEV}/.git" ]] || fail "missing staging checkout ${REPO_DEV}"
  [[ "$(cd "$REPO_DEV" && pwd -P)" != "$PROD_REPO" ]] || fail "REPO_DEV is the production checkout"

  exec 9>"${DEV_ROOT}/.lock"
  flock -w 900 9 || fail "staging is locked (a deploy is running)"

  # 1. Today's dump only: last-success is "<STAMP> <path> <size>" (backup.sh).
  local stamp dump
  read -r stamp dump _ < "${BACKUPS_DIR}/last-success" || fail "no ${BACKUPS_DIR}/last-success"
  if [[ "${stamp:0:8}" != "$(date -u +%Y%m%d)" ]] && (( ! ANY_AGE )); then
    fail "newest backup is ${stamp}, not from today; staging left as it was"
  fi
  dump="$(basename "$dump")"
  [[ -f "${BACKUPS_DIR}/${dump}" ]] || fail "dump ${dump} not found in ${BACKUPS_DIR}"
  log "refreshing staging from ${dump}"

  # 2. Fresh cluster.
  dcompose stop web-dev kong-dev rest auth >/dev/null 2>&1 || true
  dcompose rm -sf db >/dev/null 2>&1 || true
  dcompose run --rm --no-deps --user root --entrypoint find db \
    /var/lib/postgresql/data -mindepth 1 -delete
  dcompose up -d --no-deps db
  wait_db || fail "staging database did not come up"

  # 3. Restore.
  local t0=$SECONDS
  dev_restore "$DB" "/backups/${dump}" > "${DEV_ROOT}/last-restore.log" 2>&1
  log "restored in $(( SECONDS - t0 )) s (log: ${DEV_ROOT}/last-restore.log)"

  # 4. Catch up to production's applied migrations (from its checkout).
  local DB_URL="postgresql://postgres:${POSTGRES_PASSWORD}@127.0.0.1:${DEV_POSTGRES_PORT}/postgres?sslmode=disable"
  ( cd "$PROD_REPO" && npx -y "supabase@${SUPABASE_CLI_VERSION}" db push --db-url "$DB_URL" --yes ) \
    > "${DEV_ROOT}/last-catchup.log" 2>&1 \
    || fail "production's migrations did not apply to the copy (${DEV_ROOT}/last-catchup.log)"
  log "caught up to production's migrations at $(git -C "$PROD_REPO" rev-parse --short HEAD)"

  # 5. Verify.
  local spectra users trigger
  spectra="$(q 'select count(*) from public.spectra')"
  users="$(q 'select count(*) from auth.users')"
  trigger="$(q "select count(*) from pg_trigger where tgname = 'on_auth_user_created' and tgrelid = 'auth.users'::regclass")"
  (( spectra > 0 && users > 0 )) || fail "restore incomplete: spectra=${spectra} users=${users}"
  (( trigger == 1 )) || fail "on_auth_user_created missing after restore"
  if ! diff <(fingerprint campfire-db) <(fingerprint "$DB") > "${DEV_ROOT}/last-fingerprint.diff"; then
    fail "fingerprint differs from production (${DEV_ROOT}/last-fingerprint.diff); staging left down"
  fi
  log "fingerprint identical to production; spectra=${spectra} users=${users}"

  # 6. dev's pending migrations, from the deployed staging checkout.
  if ! ( cd "$REPO_DEV" && npx -y "supabase@${SUPABASE_CLI_VERSION}" db push --db-url "$DB_URL" --yes ) \
        > "${DEV_ROOT}/last-migrations.log" 2>&1; then
    MIGRATION_ERROR="dev's migrations failed on production data at $(git -C "$REPO_DEV" rev-parse --short HEAD) (${DEV_ROOT}/last-migrations.log)"
    log "$MIGRATION_ERROR"
  fi

  # 7. No scheduled jobs on staging; statistics; the rest of the stack.
  q "update cron.job set active = false" >/dev/null
  [[ "$(q 'select count(*) from cron.job where active')" == "0" ]] || fail "pg_cron jobs still active"
  q "analyze" >/dev/null
  if [[ -f "${DEV_ROOT}/web-tag" ]]; then
    WEB_TAG="$(cat "${DEV_ROOT}/web-tag")"; export WEB_TAG
    dcompose up -d
    wait_web || fail "staging web unhealthy after refresh"
  else
    dcompose up -d auth rest kong-dev
    log "no staging web deployed yet (${DEV_ROOT}/web-tag missing); API services started"
  fi

  local mig=ok; [[ -z "$MIGRATION_ERROR" ]] || mig=failed
  printf '%s %s spectra=%s users=%s migrations=%s\n' "$(date -u +%FT%TZ)" "$dump" "$spectra" "$users" "$mig" \
    > "${DEV_ROOT}/last-dev-refresh"
  if [[ -n "$MIGRATION_ERROR" ]]; then ping /fail "$MIGRATION_ERROR"; exit 1; fi
  log "ok"
  ping
}

log() { printf '[dev-refresh %s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
ping() {
  [[ -n "${PING:-}" ]] || return 0
  local data=()
  [[ -n "${2:-}" ]] && data=(--data-raw "$2")
  curl -fsS -m 10 --retry 3 -o /dev/null ${data[@]+"${data[@]}"} "${PING}${1:-}" || true
}
fail() { echo "dev-refresh FAILED: $*" >&2; ping /fail "$*"; exit 1; }
dcompose() {
  docker compose -p campfire-dev -f "${REPO_DEV:-/srv/campfire/repo-dev}/ops/docker-compose.dev.yml" \
    --env-file "$DEV_ENV" "$@"
}
q() { docker exec campfire-dev-db psql -X -U supabase_admin -d postgres -Atc "$1"; }
wait_db() {
  local _
  for _ in $(seq 1 90); do
    docker exec campfire-dev-db pg_isready -U postgres -h localhost >/dev/null 2>&1 && { sleep 5; break; }
    sleep 2
  done
  docker exec campfire-dev-db pg_isready -U postgres -h localhost >/dev/null 2>&1
}
wait_web() {
  local deadline=$(( $(date +%s) + 120 ))
  while (( $(date +%s) < deadline )); do
    curl -fsS -m 5 "http://127.0.0.1:${DEV_WEB_PORT:-3100}/api/health" >/dev/null 2>&1 && return 0
    sleep 3
  done
  return 1
}

main "$@"
exit
