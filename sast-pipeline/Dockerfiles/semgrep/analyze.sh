#!/bin/bash
set -e

INPUT_DIR="${1:-/workspace}"
OUTPUT_DIR="${2:-/shared/output}"
OUTPUT_FILE="${OUTPUT_DIR}/${3:-semgrep_result.json}"

mkdir -p "$OUTPUT_DIR"

echo "[INFO] Running Semgrep Code analysis..."
cd "$INPUT_DIR"

# Findings alone exit 0, so any other status is a scan that did not finish.
semgrep scan --json --json-output="$OUTPUT_FILE"

echo "[INFO] Semgrep analysis complete. Results saved to: $OUTPUT_FILE"
