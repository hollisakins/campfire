#!/usr/bin/env bash
# Shared helpers for ops/scripts. Source it; do not run it.

# load_env FILE
#
# Export KEY=VALUE pairs from a compose-style .env file WITHOUT shell
# expansion: a value containing `$`, backticks or quotes is taken literally
# (sourcing the file would expand or execute it). Rules, matching Docker
# Compose's parser for the subset we use:
#   - blank lines and lines starting with # are skipped
#   - the value is everything after the first `=`
#   - for an unquoted value, ` #` (whitespace then #) starts a comment
#   - a value wrapped in matching single or double quotes is unwrapped
load_env() {
  local file="$1" line key value
  [[ -f "$file" ]] || { echo "missing env file: ${file}" >&2; return 1; }
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line#"${line%%[![:space:]]*}"}"          # ltrim
    [[ -z "$line" || "$line" == \#* ]] && continue
    [[ "$line" == *=* ]] || continue
    key="${line%%=*}"
    value="${line#*=}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    if [[ "$value" =~ ^\"(.*)\"[[:space:]]*(#.*)?$ ]]; then
      value="${BASH_REMATCH[1]}"
    elif [[ "$value" =~ ^\'(.*)\'[[:space:]]*(#.*)?$ ]]; then
      value="${BASH_REMATCH[1]}"
    else
      value="${value%%[[:space:]]#*}"                  # strip inline comment
      value="${value%"${value##*[![:space:]]}"}"       # rtrim
    fi
    export "$key=$value"
  done < "$file"
}

# ---------------------------------------------------------------------------
# Staging (docker-compose.dev.yml): env guard and restore helpers, shared by
# deploy-dev.sh, dev-refresh.sh and ops/tests/test-dev-env-guard.sh.
# ---------------------------------------------------------------------------

# env_keys FILE: the keys load_env would export, one per line.
env_keys() {
  local line key
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line#"${line%%[![:space:]]*}"}"
    [[ -z "$line" || "$line" == \#* || "$line" != *=* ]] && continue
    key="${line%%=*}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] && printf '%s\n' "$key"
  done < "$1"
}

# env_get FILE KEY: one value, parsed exactly as load_env does, in a subshell
# so nothing leaks into the caller's environment. Callers capture it; never
# echo a value.
env_get() { ( load_env "$1" >/dev/null 2>&1 && printenv "$2" ) || true; }

# Keys the staging web server may hold. Anything else in web-dev.env stops
# staging: a production key copied by mistake is refused rather than used.
# Add a key here (in a reviewed PR) when staging genuinely needs it.
# (Nothing reads OSN_READ_ENABLED or S3_OSN_BACKEND now: allowed while the VM's
# file still has them.)
DEV_WEB_ALLOWED_KEYS="SUPABASE_URL SUPABASE_SERVICE_ROLE_KEY SUPABASE_JWT_SECRET JWT_SECRET CRON_SECRET
  S3_OSN_ACCESS_KEY_ID S3_OSN_SECRET_ACCESS_KEY S3_OSN_BUCKET_NAME S3_OSN_ENDPOINT S3_OSN_REGION
  S3_OSN_FORCE_PATH_STYLE S3_OSN_BACKEND OSN_READ_ENABLED WORKER_JWT_SECRET CDN_FRONT_URL
  CAMPFIRE_LOGIN_ADMINS_ONLY NODE_ENV"

# Keys refused by name in either staging file, with the reason. S3_OSN_RW_*:
# the snapshot prune DELETEs production objects by key. S3_TILES_*/R2_TILES_*:
# R2 tile writes. S3_*/R2_* data keys: the R2 data bucket, write scope unknown.
# Resend: the app's own notification mail.
dev_forbidden_reason() {
  case "$1" in
    S3_OSN_RW_*) echo "OSN read-write key" ;;
    S3_TILES_*|R2_TILES_*) echo "R2 tiles key" ;;
    S3_ACCESS_KEY_ID|S3_SECRET_ACCESS_KEY|R2_ACCESS_KEY_ID|R2_SECRET_ACCESS_KEY) echo "R2 data key" ;;
    RESEND_API_KEY|ADMIN_NOTIFICATION_EMAIL) echo "app notification mail" ;;
    *) return 1 ;;
  esac
}

# check_dev_env DEV_ENV WEB_DEV_ENV PROD_ENV PROD_WEB_ENV
#
# Refuses (returns 1, listing key NAMES only) unless:
#   - both staging files exist and are not world-readable;
#   - neither holds a forbidden key, and web-dev.env holds only allowed keys;
#   - every staging secret is set and differs from every production secret
#     (so no staging token is valid on production, and the reverse);
#   - the staging web points at the staging stack with the staging secrets;
#   - the staging hostnames are set and are not production's.
# Production's files must be readable: without them nothing can be verified.
check_dev_env() {
  local dev="$1" web="$2" pdev="$3" pweb="$4" bad=0 f k reason v pv sk pk
  _refuse() { echo "check_dev_env: $*" >&2; bad=1; }
  for f in "$dev" "$web" "$pdev" "$pweb"; do
    [[ -r "$f" ]] || { echo "check_dev_env: cannot read ${f}" >&2; return 1; }
  done
  for f in "$dev" "$web"; do
    [[ -z "$(find "$f" -perm -004 2>/dev/null)" ]] || _refuse "${f} is world-readable (chmod 600)"
    while IFS= read -r k; do
      if reason="$(dev_forbidden_reason "$k")"; then
        _refuse "${f} holds ${k} (${reason}); staging must not have it"
      fi
    done < <(env_keys "$f")
  done
  while IFS= read -r k; do
    dev_forbidden_reason "$k" >/dev/null && continue        # already reported
    [[ "$k" == NEXT_PUBLIC_* ]] && continue                  # build-time only, harmless
    local allowed=0 a
    for a in $DEV_WEB_ALLOWED_KEYS; do [[ "$a" == "$k" ]] && allowed=1; done
    (( allowed )) || _refuse "${web} holds ${k}, which is not in DEV_WEB_ALLOWED_KEYS (scripts/lib.sh)"
  done < <(env_keys "$web")

  # Staging secrets vs production secrets: any equality refuses.
  local staging_secrets="${dev}:POSTGRES_PASSWORD ${dev}:JWT_SECRET ${dev}:ANON_KEY ${dev}:SERVICE_ROLE_KEY
    ${dev}:DASHBOARD_PASSWORD ${web}:SUPABASE_SERVICE_ROLE_KEY ${web}:SUPABASE_JWT_SECRET ${web}:JWT_SECRET
    ${web}:CRON_SECRET"
  local prod_secrets="${pdev}:POSTGRES_PASSWORD ${pdev}:JWT_SECRET ${pdev}:ANON_KEY ${pdev}:SERVICE_ROLE_KEY
    ${pdev}:DASHBOARD_PASSWORD ${pdev}:CRON_SECRET ${pweb}:SUPABASE_SERVICE_ROLE_KEY ${pweb}:SUPABASE_JWT_SECRET
    ${pweb}:JWT_SECRET ${pweb}:CRON_SECRET"
  for sk in $staging_secrets; do
    v="$(env_get "${sk%%:*}" "${sk##*:}")"
    if [[ ${#v} -lt 16 ]]; then
      _refuse "${sk##*:} in ${sk%%:*} is empty or shorter than 16 characters"
      continue
    fi
    for pk in $prod_secrets; do
      pv="$(env_get "${pk%%:*}" "${pk##*:}")"
      [[ -n "$pv" && "$v" == "$pv" ]] && _refuse "${sk##*:} in ${sk%%:*} equals production's ${pk##*:}"
    done
  done

  [[ "$(env_get "$web" SUPABASE_URL)" == "http://kong-dev:8000" ]] \
    || _refuse "SUPABASE_URL in ${web} must be http://kong-dev:8000"
  [[ "$(env_get "$web" SUPABASE_JWT_SECRET)" == "$(env_get "$dev" JWT_SECRET)" ]] \
    || _refuse "SUPABASE_JWT_SECRET in ${web} must equal JWT_SECRET in ${dev}"
  [[ "$(env_get "$web" SUPABASE_SERVICE_ROLE_KEY)" == "$(env_get "$dev" SERVICE_ROLE_KEY)" ]] \
    || _refuse "SUPABASE_SERVICE_ROLE_KEY in ${web} must equal SERVICE_ROLE_KEY in ${dev}"
  for k in SITE_URL API_EXTERNAL_URL; do
    v="$(env_get "$dev" "$k")"
    if [[ -z "$v" ]]; then _refuse "${k} in ${dev} is empty"
    elif [[ "$v" == "$(env_get "$pdev" "$k")" ]]; then _refuse "${k} in ${dev} equals production's"
    fi
  done
  unset -f _refuse
  return "$bad"
}

# dev_restore CONTAINER DUMP_IN_CONTAINER
#
# Restore a production dump into a FRESHLY INITIALISED supabase/postgres
# container so that grants, owners, policies and default privileges match
# production exactly (verified 2026-12-03: ops/sql/fingerprint.sql identical on
# all aspects). Each step is load-bearing:
#   - campfire_reader must exist first: each table's ACL restores as one
#     statement, so a grant naming a missing role drops the whole ACL entry
#     (authenticated's grants included) on the 20 tables it reads, and the
#     policies naming it fail too. postgres holds ADMIN on it, as the role's
#     creator in production: sql_reader_password() sets its password;
#   - the image's default privileges for BOTH supabase_admin and postgres in
#     public grant everything to anon/authenticated/service_role; restored as
#     supabase_admin, every table created would pick those up (497 anon grants
#     when only postgres' defaults were cleared). pg_restore then restores
#     production's own default privileges;
#   - owners are kept (no --no-owner), so tables stay owned by postgres.
# pg_restore's exit status is not trusted (extension "already exists" noise,
# as in restore-check.sh); the caller verifies counts and the fingerprint.
dev_restore() {
  local c="$1" dump="$2"
  docker exec -i "$c" psql -v ON_ERROR_STOP=1 -U supabase_admin -d postgres -q <<'SQL'
CREATE ROLE campfire_reader NOLOGIN CONNECTION LIMIT 20;
GRANT campfire_reader TO postgres WITH ADMIN OPTION;
ALTER DEFAULT PRIVILEGES FOR ROLE supabase_admin IN SCHEMA public REVOKE ALL ON TABLES    FROM postgres, anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE supabase_admin IN SCHEMA public REVOKE ALL ON SEQUENCES FROM postgres, anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE supabase_admin IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM postgres, anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres       IN SCHEMA public REVOKE ALL ON TABLES    FROM postgres, anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres       IN SCHEMA public REVOKE ALL ON SEQUENCES FROM postgres, anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES FOR ROLE postgres       IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM postgres, anon, authenticated, service_role;
SQL
  docker exec "$c" pg_restore -U supabase_admin -d postgres --clean --if-exists -j 2 "$dump" || true
}

# fingerprint CONTAINER: ops/sql/fingerprint.sql as "aspect|count|md5" lines.
# Read-only at the server: safe against campfire-db.
fingerprint() {
  docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' "$1" \
    psql -X -U supabase_admin -d postgres -At -F'|' -v ON_ERROR_STOP=1 \
    < "$(dirname "${BASH_SOURCE[0]}")/../sql/fingerprint.sql"
}
