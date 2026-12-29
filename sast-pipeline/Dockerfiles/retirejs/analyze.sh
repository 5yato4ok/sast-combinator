#!/bin/bash
set -eu


INPUT_DIR="${1:-/workspace}"
OUTPUT_DIR="${2:-/shared/output}"
OUTPUT_FILE="${OUTPUT_DIR}/${3:-retirejs.json}"


LOG_LEVEL="${LOG_LEVEL:-INFO}"

RETIRE_VERBOSE=""

if [[ "${LOG_LEVEL}" != "DEBUG" ]]; then
    RETIRE_VERBOSE=""
else
    RETIRE_VERBOSE="--verbose"
fi

mkdir -p "$OUTPUT_DIR"

echo "[INFO] Launch retire.js"

cd "$INPUT_DIR"
status=0
retire --path . --outputformat json $RETIRE_VERBOSE > "$OUTPUT_FILE" || status=$?
# 13 means vulnerable libraries were found; anything else is a scan that did not finish.
if [[ "$status" -ne 0 && "$status" -ne 13 ]]; then
  echo "[ERROR] retire.js failed with status $status"
  exit "$status"
fi

echo "[INFO] Retire.js JSON report → $OUTPUT_FILE"