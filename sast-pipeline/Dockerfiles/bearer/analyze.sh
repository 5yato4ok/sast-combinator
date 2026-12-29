#!/usr/bin/env bash

set -euo pipefail
INPUT_DIR="${1:-/workspace}"
OUTPUT_DIR="${2:-/shared/output}"
OUTPUT_FILE="${OUTPUT_DIR}/${3:-bearer_result.json}"


mkdir -p "$OUTPUT_DIR"
echo "[INFO] Bearer: analyzing $INPUT_DIR"

# With --exit-code 0 findings do not fail the command, so any other status is a scan that did not finish.
bearer scan "$INPUT_DIR" --format json --exit-code 0 --output "${OUTPUT_FILE}"

echo "[INFO] Results at ${OUTPUT_FILE}"
