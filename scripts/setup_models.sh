#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
if [[ "$(uname -s)-$(uname -m)" != Darwin-arm64 ]]; then
  echo '这套 MLX 环境需要 Apple Silicon Mac。'; exit 2
fi
mkdir -p runtime/models
export PATH="$PWD/runtime/node-v24.22.3-darwin-arm64/bin:$PATH"
if [[ ! -f .env ]]; then printf 'GLM_API_KEY=\n' > .env; fi
if [[ ! -e pi/.git ]]; then bash scripts/rebuild.sh; fi
if [[ ! -e runtime/llm-venv/bin/python ]]; then
  uv venv --cache-dir runtime/uv-cache --python 3.13 runtime/llm-venv
fi
uv pip install --cache-dir runtime/uv-cache --python runtime/llm-venv/bin/python -r src/models/requirements.txt
python3 src/models/download.py 4 8
