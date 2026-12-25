#!/usr/bin/env bash
# Local CI: lint once, then run the tests on the oldest and newest supported Python.
set -euo pipefail
cd "$(dirname "$0")/.."

uvx ruff@0.14.0 check src tests

for python in ${JDSH_CI_PYTHONS:-3.8 3.13}; do
    echo "== pytest (Python ${python})"
    uv run --no-project --isolated --python "$python" \
        --with-editable . --with 'pytest>=8,<10' \
        python -m pytest -q -p no:cacheprovider
done
