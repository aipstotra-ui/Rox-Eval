#!/usr/bin/env bash
# Install step of the rub-agent contract. Runs from the bundle folder in the task sandbox.
set -eu
mkdir -p /opt/rub-agent
cp -r ./. /opt/rub-agent/
if ! python3 -c "import openai, mcp" 2>/dev/null; then
  python3 -m pip install --quiet "openai>=1.40" "mcp>=1.0,<2"
fi
python3 -c "import openai, mcp; print('rub-agent deps ok')"
