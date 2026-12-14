#!/usr/bin/env bash
# Phase 3 API smoke test.
#
# Starts uvicorn in the background, then exercises the engine endpoints with
# curl. Run from the repo root:
#
#   uv run uvicorn portage.api.main:app --port 8099 &
#   bash portage/tests/api_smoke.sh [base_url]
#
# Exits non-zero if any assertion fails.

set -euo pipefail

BASE="${1:-http://127.0.0.1:8099}"
FIXTURES="portage/tests/fixtures"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

pass() { printf 'PASS %s\n' "$1"; }
fail() { printf 'FAIL %s\n' "$1" >&2; exit 1; }

# 1. Liveness.
curl -fsS "$BASE/" >/dev/null && pass "GET /" || fail "GET /"

# 2. Node catalog.
curl -fsS "$BASE/nodes" | grep -q '"type_id":"read.csv"' \
  && pass "GET /nodes lists read.csv" || fail "GET /nodes"

# 3. Schema propagation.
cat > "$TMP/graph.json" <<JSON
{
  "nodes": [
    {"id": "read1", "type": "read.csv",
     "params": {"path": "$FIXTURES/addresses.csv", "x_field": "LONGITUDE",
                "y_field": "LATITUDE", "source_crs": 4326}}
  ],
  "edges": [],
  "params": {}
}
JSON
curl -fsS -X POST "$BASE/schema/propagate" \
  -H "Content-Type: application/json" \
  --data @"$TMP/graph.json" | grep -q '"read1:out"' \
  && pass "POST /schema/propagate predicts read1:out" || fail "propagate"

# 4. Async run + poll.
OUT_GPKG="$TMP/smoke.gpkg"
cat > "$TMP/run.json" <<JSON
{
  "nodes": [
    {"id": "read1", "type": "read.csv",
     "params": {"path": "$FIXTURES/addresses.csv", "x_field": "LONGITUDE",
                "y_field": "LATITUDE", "source_crs": 4326}},
    {"id": "write1", "type": "write.geopackage",
     "params": {"path": "$OUT_GPKG", "target_crs": 26915}}
  ],
  "edges": [{"from": "read1", "to": "write1", "from_port": "out", "to_port": "in"}],
  "params": {}
}
JSON
JOB_ID="$(curl -fsS -X POST "$BASE/run" -H "Content-Type: application/json" \
  --data @"$TMP/run.json" | sed -E 's/.*"job_id":"([^"]+)".*/\1/')"
test -n "$JOB_ID" && pass "POST /run returns job id" || fail "POST /run"

for _ in $(seq 1 120); do
  STATUS="$(curl -fsS "$BASE/run/$JOB_ID" | sed -E 's/.*"status":"([^"]+)".*/\1/')"
  [ "$STATUS" = "success" ] && break
  [ "$STATUS" = "error" ] && fail "job errored: $(curl -fsS "$BASE/run/$JOB_ID")"
  sleep 0.5
done
[ "${STATUS:-}" = "success" ] && pass "job $JOB_ID succeeded" || fail "job timed out"

# 5. Output file exists, preview streams Arrow.
[ -f "$OUT_GPKG" ] && pass "GeoPackage written" || fail "output file missing"
curl -fsS "$BASE/preview/$JOB_ID/read1?port=out" -o "$TMP/preview.arrow" \
  && pass "GET /preview streams arrow" || fail "preview"
[ -s "$TMP/preview.arrow" ] && pass "preview body non-empty" || fail "preview empty"

printf '\nAll API smoke checks passed.\n'