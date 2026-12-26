#!/usr/bin/env bash
# Static isolation checks for the staging stack: docker-compose.dev.yml and the
# two staging scripts must never name production's containers, paths, ports or
# network, and the shared images must match production's. No Docker needed:
#   bash ops/tests/test-dev-compose.sh
set -uo pipefail
# `grep -q` stops at its first match, and under pipefail the command piping into
# it then fails: it reads from a here-string instead.

OPS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEV="${OPS}/docker-compose.dev.yml"
PROD="${OPS}/docker-compose.yml"
FAILS=0
ok()   { echo "ok   $*"; }
bad()  { echo "FAIL $*"; FAILS=$((FAILS + 1)); }
code() { grep -vE '^[[:space:]]*#' "$1"; }   # drop comment lines

# service_image FILE SERVICE: the image line of a top-level service.
service_image() {
  awk -v s="  $2:" '$0 == s {f=1; next} f && /^  [a-z]/ {f=0} f && /^    image:/ {print $2; exit}' "$1"
}

# 1. Container names.
names="$(code "$DEV" | sed -n 's/^ *container_name: *//p')"
[[ -n "$names" ]] || bad "no container_name lines found"
if echo "$names" | grep -vq '^campfire-dev-'; then bad "container not named campfire-dev-*: $(echo "$names" | grep -v '^campfire-dev-' | tr '\n' ' ')"
else ok "every container is campfire-dev-*"; fi
grep -q '^name: campfire-dev$' <<<"$(code "$DEV")" && ok "project name campfire-dev" || bad "project name is not campfire-dev"

# 2. Production names and paths.
PROD_NAMES='(^|[^/a-z-])campfire-(db|kong|auth|rest|web|caddy|meta|studio)\b'   # not the image repo .../campfire-web
if code "$DEV" | grep -nE "${PROD_NAMES}|/srv/campfire/db\b|[^-]web\.env\b|\./\.env\b"; then
  bad "docker-compose.dev.yml names a production container, path or env file"
else ok "no production container, data path or env file"; fi

# 3. Ports: loopback only, never production's host ports.
ports="$(code "$DEV" | sed -n 's/^ *- *"\(.*:[0-9]*\)"$/\1/p')"
while read -r p; do
  [[ -z "$p" ]] && continue
  [[ "$p" == 127.0.0.1:* ]] || bad "port not on loopback: $p"
  case "$p" in *:-5432}:*|*:-8000}:*|*:-3000}:*|127.0.0.1:5432:*|127.0.0.1:8000:*|127.0.0.1:3000:*) bad "port collides with production: $p" ;; esac
done <<< "$ports"
code "$DEV" | grep -nE '^\s*-\s*"?(0\.0\.0\.0:)?[0-9]+:[0-9]+' && bad "a port is published on all interfaces"
ok "ports checked: $(echo "$ports" | tr '\n' ' ')"

# 4. Only -dev services join the shared edge network, so no name there can
#    resolve to a production upstream (`web`, `kong`).
edge_services="$(awk '/^  [a-z][a-z0-9-]*:$/ {s=$1; sub(":","",s)} /^    networks:.*edge/ {print s}' "$DEV")"
[[ -n "$edge_services" ]] || bad "no service joins the edge network"
for s in $edge_services; do
  [[ "$s" == *-dev ]] && ok "edge service ${s} is -dev" || bad "service ${s} joins campfire-edge without a -dev name"
done
grep -q 'name: campfire-edge' "$DEV" && ok "edge network is campfire-edge" || bad "edge network name"

# 4b. In production's compose, only Caddy joins the edge network.
prod_edge="$(awk '/^  [a-z][a-z0-9-]*:$/ {s=$1; sub(":","",s)} /^    networks:.*edge/ {print s}' "$PROD")"
[[ "$prod_edge" == "caddy" ]] && ok "only production's caddy joins campfire-edge" || bad "production services on campfire-edge: ${prod_edge:-none} (want: caddy)"

# 5. Backups mounted read-only.
grep -qE 'BACKUPS_DIR.*:/backups:ro' <<<"$(code "$DEV")" && ok "backups mounted read-only" || bad "backups not mounted :ro"

# 6. Shared images match production.
for pair in db:db auth:auth rest:rest kong-dev:kong; do
  d="$(service_image "$DEV" "${pair%%:*}")"; p="$(service_image "$PROD" "${pair##*:}")"
  if [[ -n "$d" && "$d" == "$p" ]]; then ok "image ${pair%%:*} = production (${d})"
  else bad "image ${pair%%:*} (${d:-none}) differs from production ${pair##*:} (${p:-none})"; fi
done

# 7. Every service has a memory and CPU cap.
for s in $(awk '/^services:/ {f=1; next} /^[a-z]/ {f=0} f && /^  [a-z][a-z0-9-]*:$/ {s=$1; sub(":","",s); print s}' "$DEV"); do
  block="$(awk -v s="  $s:" '$0 == s {f=1; next} f && /^  [a-z]/ {f=0} f' "$DEV")"
  if grep -q 'mem_limit:' <<<"$block" && grep -q 'cpus:' <<<"$block"; then ok "${s} capped"
  else bad "${s} has no mem_limit/cpus cap"; fi
done

# 8. The staging scripts move only the staging checkout and drive only the
#    campfire-dev project. Production's database is named once, read-only, for
#    the fingerprint.
for f in "${OPS}/scripts/deploy-dev.sh" "${OPS}/scripts/dev-refresh.sh"; do
  n="$(basename "$f")"
  if code "$f" | grep -nE '\bgit (-C "?[^ ]+"? )?(fetch|checkout|reset|clean|pull|switch|merge|commit|stash)\b' | grep -v 'REPO_DEV'; then bad "${n}: a git command that moves a checkout other than \$REPO_DEV"; else ok "${n}: only \$REPO_DEV is moved"; fi
  if code "$f" | grep -n 'docker compose' | grep -v -- '-p campfire-dev'; then bad "${n}: docker compose without -p campfire-dev"; else ok "${n}: compose only on campfire-dev"; fi
  if code "$f" | grep -nE "$PROD_NAMES" | grep -v 'fingerprint campfire-db'; then
    bad "${n}: names a production container"
  else ok "${n}: no production container (except the read-only fingerprint)"; fi
  if code "$f" | grep -nE 'deploys\.log|WEB_TAG=.*\.env|persist_tag'; then bad "${n}: writes production deploy state"; else ok "${n}: no production deploy state"; fi
  grep -q 'check_dev_env' <<<"$(code "$f")" && ok "${n}: runs check_dev_env" || bad "${n}: does not run check_dev_env"
done

if (( FAILS )); then echo "${FAILS} failure(s)"; exit 1; fi
echo "all staging isolation checks passed"
