#!/usr/bin/env bash
# Reconstruct the experiment in a fresh, dedicated directory at the project root.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -e pi || -L pi ]]; then
  echo "A pi checkout already exists. Use bash replay.sh all in this directory." >&2
  exit 2
fi
source_repo="${1:-git@github.com:earendil-works/pi.git}"
commit=faac585884ae2c013a6b1400f3e9e77f10b34bac
scratch="$(mktemp -d "$PWD/.pi-install.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
git clone --quiet --single-branch --depth 1 --branch v1.6.0 "$source_repo" "$scratch/pi"
(
  cd "$scratch/pi"
  [[ "$(git rev-parse HEAD)" == "$commit" ]]
  for patch in ../../patch/0[123]-*.patch; do
    git apply --check "$patch"
    git apply "$patch"
  done
  npm ci --ignore-scripts --no-audit --no-fund
  npm run build --workspace packages/schema
  # The model catalog is generated and absent from the Git tree.
  if [[ ! -f ../../runtime/pi-ai-1.6.0.tgz ]]; then
    curl -fsSL --retry 2 -o ../catalog.tgz 'https://registry.npmjs.org/@earendil-works/pi-ai/-/pi-ai-1.6.0.tgz'
    catalog=../catalog.tgz
  else
    catalog=../../runtime/pi-ai-1.6.0.tgz
  fi
  tar -xzf "$catalog" -C packages/ai/src/providers --strip-components 3 package/dist/providers/data
  git diff --check
)
mv -n "$scratch/pi" pi
test ! -d "$scratch/pi"
echo "Pi v1.6.0 is ready. Run bash replay.sh all."
