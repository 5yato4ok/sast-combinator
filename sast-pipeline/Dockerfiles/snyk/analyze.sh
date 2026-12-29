#!/bin/bash
set -e

INPUT_DIR="${1:-/workspace}"
OUTPUT_DIR="${2:-/shared/output}"
OUTPUT_FILE="${OUTPUT_DIR}/${3:-snyk_result.sarif}"

if [[ -z "${SNYK_TOKEN}" ]]; then
    echo "[ERROR] SNYK_TOKEN is not set. Use -e SNYK_TOKEN=... when running container."
    exit 1
fi

echo "[INFO] Running Snyk Code analysis..."
cd "$INPUT_DIR"
status=0
snyk code test --sarif --project-name=. > "$OUTPUT_FILE" || status=$?
# 1 means issues were found; anything higher is a scan that did not finish.
if (( status > 1 )); then
    echo "[ERROR] Snyk failed with status $status."
    exit "$status"
fi

echo "[INFO] Snyk analysis complete. Results saved to: $OUTPUT_FILE"
