#!/bin/sh
set -eu

INPUT_DIR="${1:-/workspace}"
OUTPUT_DIR="${2:-/shared/output}"
OUTPUT_FILE="${OUTPUT_DIR}/${3:-njsscan_result.sarif}"

mkdir -p "$OUTPUT_DIR"

echo "[INFO] Launch njsscan"
cd "$INPUT_DIR"
status=0
njsscan . --sarif -o "$OUTPUT_FILE" || status=$?
# 1 means issues were found; anything higher is a scan that did not finish.
if [ "$status" -gt 1 ]; then
  echo "[ERROR] njsscan failed with status $status"
  exit "$status"
fi

echo "[INFO] njsscan SARIF report → $OUTPUT_FILE"
