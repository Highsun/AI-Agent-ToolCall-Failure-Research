#!/usr/bin/env bash
# Compile one model experiment against the patched Pi tree, then run it.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077

suite="${1:-}"
phase="${2:-}"
model="${3:-}"
case "$model" in
  4|8|glm) ;;
  *) echo 'Usage: bash scripts/run.sh SUITE PHASE 4|8|glm [LIMIT]' >&2; exit 2 ;;
esac
case "$suite:$phase" in
  orders:main|orders:guard|orders:holdout|orders:live) entry=main ;;
  transfer:repeat) [[ "$model" == glm ]] || exit 2; entry=repeat ;;
  transfer:budget) [[ "$model" == 8 ]] || exit 2; entry=budget ;;
  transfer:rooms|transfer:fork) entry=rooms ;;
  benchmarks:orders|benchmarks:live|benchmarks:language|benchmarks:rooms) entry="$phase" ;;
  *) echo "Unknown experiment: $suite/$phase" >&2; exit 2 ;;
esac

export PATH="$PWD/runtime/node-v24.22.3-darwin-arm64/bin:$PATH"
mkdir -p runtime/build
bundle="runtime/build/$suite-$phase-$model.mjs"
(
  cd pi
  node_modules/.bin/esbuild "../src/$suite/$entry.js" \
    --bundle --platform=node --conditions=source \
    --alias:@earendil-works/pi-ai=./packages/ai/src/index.ts \
    --target=node24 --format=esm --outfile="../$bundle"
)
shift 3
exec node "$bundle" "$model" "$phase" "$@"
