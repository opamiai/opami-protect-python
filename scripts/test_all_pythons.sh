#!/bin/sh
# Run the test suite on every supported Python, one venv per version.
set -eu

for v in 3.10 3.11 3.12 3.13 3.14; do
  echo "== Python $v =="
  UV_PROJECT_ENVIRONMENT=".venv-py$v" OPAMI_EXPECT_PYTHON="$v" \
    uv run --locked --python "$v" pytest -q -rs "$@"
done
