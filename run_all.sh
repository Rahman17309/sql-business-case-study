#!/usr/bin/env bash
# Rebuild everything from scratch: generate source extracts -> staging and cleaning -> warehouse -> 24 SQL answers -> notebooks (executed in place).
set -euo pipefail
cd "$(dirname "$0")"
python src/generate_data.py          # deterministic (seed 2026); writes data/raw and the answer key in data/truth
python src/clean.py                  # stops if a validation check fails
python src/build_warehouse.py        # star schema + 37 warehouse tests; stops if one fails
python src/run_queries.py           # the 24 business questions (sql/) -> data/answers; stops if a tie-out fails
python src/build_notebooks.py
python src/run_notebooks.py
