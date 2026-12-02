#!/bin/sh
# NIRCam / A2744: Release v0.1: download the products of the release.
#
#     sh download.sh                         every file
#     sh download.sh 'nirspec/ceers1/*'      the files whose path matches (shell pattern)
#     sh download.sh -n '*_spec.fits'        list what would be downloaded
#
# Needs curl, and sha256sum or shasum. Files land beside this script at their
# path in the release (tables/files.ecsv lists them). A file already there with
# the right sha256 is skipped, a partial download resumes, and a file whose
# sha256 does not match is reported and counted as failed.
here=$(cd "$(dirname "$0")" && pwd)
list="$here/tables/files.ecsv"
dry=
[ "$1" = "-n" ] && { dry=1; shift; }
pattern="${1:-*}"
[ -f "$list" ] || { echo "missing $list" >&2; exit 2; }
command -v curl >/dev/null 2>&1 || { echo "curl is needed" >&2; exit 2; }
if command -v sha256sum >/dev/null 2>&1; then sum() { sha256sum "$1" | cut -d' ' -f1; }
elif command -v shasum >/dev/null 2>&1; then sum() { shasum -a 256 "$1" | cut -d' ' -f1; }
else echo "sha256sum or shasum is needed" >&2; exit 2; fi

done_n=0; skipped=0; failed=0; header=
# the first four columns of the file list are path, url, size_bytes, sha256
while IFS=, read -r path url size sha rest; do
    case "$path" in '#'*|'') continue ;; esac
    [ -z "$header" ] && { header=1; continue; }
    case "$path" in $pattern) ;; *) continue ;; esac
    if [ -n "$dry" ]; then echo "$path"; continue; fi
    if [ -z "$url" ]; then echo "no address for $path" >&2; failed=$((failed + 1)); continue; fi
    out="$here/$path"
    if [ -f "$out" ] && [ -n "$sha" ] && [ "$(sum "$out")" = "$sha" ]; then skipped=$((skipped + 1)); continue; fi
    mkdir -p "$(dirname "$out")"
    if ! curl -fL --retry 3 -C - -sS -o "$out.part" "$url"; then
        # a complete .part answers 416 on resume: start that file over once
        rm -f "$out.part"
        if ! curl -fL --retry 3 -sS -o "$out.part" "$url"; then
            echo "failed: $path" >&2; failed=$((failed + 1)); continue
        fi
    fi
    if [ -n "$sha" ] && [ "$(sum "$out.part")" != "$sha" ]; then
        echo "sha256 mismatch: $path" >&2; rm -f "$out.part"; failed=$((failed + 1)); continue
    fi
    mv "$out.part" "$out"; done_n=$((done_n + 1))
done < "$list"
[ -n "$dry" ] && exit 0
echo "$done_n downloaded, $skipped already present, $failed failed"
[ "$failed" -eq 0 ]
