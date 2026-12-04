#!/usr/bin/env bash
# check_dev_env (ops/scripts/lib.sh): staging must refuse production's keys and
# secrets, and must never print a value. Runs anywhere (no Docker):
#   bash ops/tests/test-dev-env-guard.sh
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../scripts/lib.sh
source "${HERE}/../scripts/lib.sh"

T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
FAILS=0

# Values long enough to pass the length check, each unique so a leak is greppable.
write_prod() {
  cat > "$T/prod.env" <<'EOF'
POSTGRES_PASSWORD=prod-postgres-password-0001
JWT_SECRET=prod-jwt-secret-0000000000000002
ANON_KEY=prod-anon-key-00000000000000003
SERVICE_ROLE_KEY=prod-service-role-key-000000004
DASHBOARD_PASSWORD=prod-dashboard-password-0005
CRON_SECRET=prod-cron-secret-host-000000006
SITE_URL=https://campfire-jwst.org
API_EXTERNAL_URL=https://api.campfire-jwst.org
EOF
  cat > "$T/prod-web.env" <<'EOF'
SUPABASE_URL=http://kong:8000
SUPABASE_SERVICE_ROLE_KEY=prod-service-role-key-000000004
SUPABASE_JWT_SECRET=prod-jwt-secret-0000000000000002
JWT_SECRET=prod-campfire-api-secret-00007
CRON_SECRET=prod-cron-secret-web-0000000008
S3_OSN_RW_ACCESS_KEY_ID=prod-osn-rw-key-0000000000009
RESEND_API_KEY=prod-resend-key-00000000000010
WORKER_JWT_SECRET=shared-worker-secret-000000011
EOF
}
write_dev() {
  cat > "$T/dev.env" <<'EOF'
POSTGRES_PASSWORD=dev-postgres-password-00000101
JWT_SECRET=dev-jwt-secret-000000000000102
ANON_KEY=dev-anon-key-0000000000000103
SERVICE_ROLE_KEY=dev-service-role-key-0000104
DASHBOARD_PASSWORD=dev-dashboard-password-00105
SITE_URL=https://dev.campfire-jwst.org
API_EXTERNAL_URL=https://dev-api.campfire-jwst.org
SMTP_PASS=shared-smtp-pass-000000000106   # same mail account is fine
EOF
  cat > "$T/web-dev.env" <<'EOF'
SUPABASE_URL=http://kong-dev:8000
SUPABASE_SERVICE_ROLE_KEY=dev-service-role-key-0000104
SUPABASE_JWT_SECRET=dev-jwt-secret-000000000000102
JWT_SECRET=dev-campfire-api-secret-00107
CRON_SECRET=dev-cron-secret-000000000108
S3_OSN_ACCESS_KEY_ID=osn-read-only-key-00000109
WORKER_JWT_SECRET=shared-worker-secret-000000011
NEXT_PUBLIC_APP_URL=https://dev.campfire-jwst.org
EOF
  chmod 600 "$T"/*.env
}

run() { check_dev_env "$T/dev.env" "$T/web-dev.env" "$T/prod.env" "$T/prod-web.env" 2>"$T/out"; }

# expect pass|fail "description" ["substring the refusal must name"]
expect() {
  local want="$1" what="$2" needle="${3:-}" got
  if run; then got=pass; else got=fail; fi
  # No value from any env file may appear in the output.
  if grep -qE '(prod|dev|shared|osn)-[a-z-]*-?[0-9]{3,}' "$T/out"; then
    echo "FAIL ${what}: output leaked a value:"; cat "$T/out"; FAILS=$((FAILS + 1)); return
  fi
  if [[ "$got" != "$want" ]]; then
    echo "FAIL ${what}: expected ${want}, got ${got}"; cat "$T/out"; FAILS=$((FAILS + 1)); return
  fi
  if [[ -n "$needle" ]] && ! grep -qF -- "$needle" "$T/out"; then
    echo "FAIL ${what}: refusal does not mention '${needle}':"; cat "$T/out"; FAILS=$((FAILS + 1)); return
  fi
  echo "ok   ${what}"
}

reset() { write_prod; write_dev; }

reset; expect pass "template-shaped staging config passes"

reset; echo "S3_OSN_RW_ACCESS_KEY_ID=prod-osn-rw-key-0000000000009" >> "$T/web-dev.env"
expect fail "OSN read-write key refused" "S3_OSN_RW_ACCESS_KEY_ID (OSN read-write key)"

reset; echo "S3_TILES_SECRET_ACCESS_KEY=prod-tiles-0000000000012" >> "$T/web-dev.env"
expect fail "R2 tiles key refused" "S3_TILES_SECRET_ACCESS_KEY"

reset; echo "S3_ACCESS_KEY_ID=prod-r2-data-000000000013" >> "$T/web-dev.env"
expect fail "R2 data key refused" "S3_ACCESS_KEY_ID (R2 data key)"

reset; echo "RESEND_API_KEY=prod-resend-key-00000000000010" >> "$T/web-dev.env"
expect fail "Resend key refused" "RESEND_API_KEY"

reset; echo "RESEND_API_KEY=prod-resend-key-00000000000010" >> "$T/dev.env"
expect fail "forbidden key refused in dev.env too" "RESEND_API_KEY"

reset; echo "SOME_NEW_KEY=x" >> "$T/web-dev.env"
expect fail "unknown key refused (allow-list)" "SOME_NEW_KEY, which is not in DEV_WEB_ALLOWED_KEYS"

reset; sed -i.bak 's/^JWT_SECRET=.*/JWT_SECRET=prod-jwt-secret-0000000000000002/' "$T/dev.env"
expect fail "dev JWT_SECRET equal to production's refused" "JWT_SECRET in $T/dev.env equals production's"

reset; sed -i.bak 's/^CRON_SECRET=.*/CRON_SECRET=prod-cron-secret-web-0000000008/' "$T/web-dev.env"
expect fail "web CRON_SECRET equal to production's refused" "CRON_SECRET in $T/web-dev.env equals production's CRON_SECRET"

reset; sed -i.bak 's/^JWT_SECRET=.*/JWT_SECRET=prod-service-role-key-000000004/' "$T/web-dev.env"
expect fail "equality with ANY production secret refused" "equals production's"

reset; sed -i.bak 's/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=short/' "$T/dev.env"
expect fail "short secret refused" "POSTGRES_PASSWORD in $T/dev.env is empty or shorter"

reset; sed -i.bak '/^CRON_SECRET=/d' "$T/web-dev.env"
expect fail "missing secret refused" "CRON_SECRET in $T/web-dev.env is empty"

reset; sed -i.bak 's|^SUPABASE_URL=.*|SUPABASE_URL=http://kong:8000|' "$T/web-dev.env"
expect fail "web pointed at production's Kong refused" "SUPABASE_URL"

reset; sed -i.bak 's/^SUPABASE_JWT_SECRET=.*/SUPABASE_JWT_SECRET=dev-some-other-secret-00000110/' "$T/web-dev.env"
expect fail "web/stack JWT secret mismatch refused" "SUPABASE_JWT_SECRET in $T/web-dev.env must equal"

reset; sed -i.bak 's|^SITE_URL=.*|SITE_URL=https://campfire-jwst.org|' "$T/dev.env"
expect fail "production SITE_URL refused" "SITE_URL in $T/dev.env equals production's"

reset; chmod 644 "$T/web-dev.env"
expect fail "world-readable env file refused" "world-readable"

reset; rm "$T/prod-web.env"
expect fail "unreadable production file refuses" "cannot read"

rm -f "$T"/*.bak
if (( FAILS )); then echo "${FAILS} failure(s)"; exit 1; fi
echo "all env-guard tests passed"
