#!/usr/bin/env bash
# Local CI: lint and type-check once, then run the tests on the oldest and newest supported Python.
set -euo pipefail
cd "$(dirname "$0")/.."

uvx ruff@0.14.0 check src tests
uv run --no-project --isolated --with-editable . --with mypy==1.18.2 python -m mypy src

read -ra pythons <<<"${JDSH_CI_PYTHONS:-3.10 3.13}"
if ((${#pythons[@]} == 0)); then
    echo "JDSH_CI_PYTHONS names no Python version" >&2
    exit 1
fi

for python in "${pythons[@]}"; do
    echo "== pytest (Python ${python})"
    uv run --no-project --isolated --python "$python" \
        --with-editable . --with 'pytest>=8,<10' \
        python -m pytest -q -p no:cacheprovider
done
