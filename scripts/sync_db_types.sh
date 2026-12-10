#!/usr/bin/env bash
# Regenerates web/lib/supabase/database.types.ts, the TypeScript mirror of the
# database schema, from a local database built from this checkout
# (`supabase db reset`). The web app's Supabase clients are typed with it.
#
#   bash scripts/sync_db_types.sh [DB_URL]
#
# DB_URL defaults to $DB_URL, then to the running local stack's. CI regenerates
# the file after its `db reset` and fails when it differs from the committed one.
# Without a global CLI: SUPABASE_CLI="npx -y supabase@<version>" (the version CI pins).
set -euo pipefail

cd "$(dirname "$0")/.."
out=web/lib/supabase/database.types.ts

cli=${SUPABASE_CLI:-supabase}
url="${1:-${DB_URL:-}}"
if [ -z "$url" ]; then
  url=$($cli status --output-format json |
    python3 -c 'import sys,json; print(json.load(sys.stdin)["env"]["DB_URL"])')
fi
# The local stack does not speak TLS, and the generator asks for it by default.
case "$url" in
  *sslmode=*) ;;
  *\?*) url="$url&sslmode=disable" ;;
  *) url="$url?sslmode=disable" ;;
esac

# Generate first: a failed run exits here and leaves the committed file alone.
body=$($cli gen types typescript --db-url "$url" --schema public)
printf '%s\n%s\n' \
  "// Generated from the database schema by scripts/sync_db_types.sh. Do not edit." \
  "$body" > "$out"
echo "wrote $out"
