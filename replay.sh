#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
if [[ "${1:-}" == --help || "${1:-}" == help || "${1:-}" == -h ]]; then
  cat <<'USAGE'
Pi v1.6.0 · 工具调用实验
  bash replay.sh offline      从三批历史记录重算 CSV 与模型实验台，需 Python 3.10+
  bash replay.sh all          Pi 基线、预期失败、修复后回归、会话实验
  bash replay.sh boundary     四个整数参数的修订预期与复验
  bash replay.sh probe '{"count":"4.5"}'
Pi 实验需要完整工作树。首次准备步骤见 README.md。
分段入口为 upstream、before、after、session、order、feedback、identity 和 study。
USAGE
  exit 0
fi
if [[ "${1:-}" == offline ]]; then
  cd "$root"
  if ! python3 -c 'import sys; sys.exit(sys.version_info < (3,10))'; then
    echo "Offline scoring requires Python 3.10 or later." >&2
    exit 2
  fi
  for suite in orders transfer benchmarks; do
    bash scripts/reproduce.sh "$suite" --offline
  done
  echo "三批离线评分完成。统计表和页面分别位于 outputs/replay/v1/trace/ 和 outputs/replay/v1/demo/。"
  exit 0
fi
repo="$root/pi"
if [[ ! -d "$repo/.git" && ! -f "$repo/.git" ]]; then
  echo "Prepare Pi with bash scripts/rebuild.sh or use bash replay.sh offline to rescore saved traces." >&2
  exit 2
fi
node_cmd="${PI_LAB_NODE:-node}"
if [[ -z "${PI_LAB_NODE:-}" && "$(uname -sm)" == "Darwin arm64" ]]; then
  bundled_node="$root/runtime/node-v24.22.3-darwin-arm64/bin/node"
  [[ ! -x "$bundled_node" ]] || node_cmd="$bundled_node"
fi
commit=faac585884ae2c013a6b1400f3e9e77f10b34bac

if [[ "$(git -C "$repo" rev-parse HEAD)" != "$commit" ]]; then
  echo "The experiment requires Pi commit $commit." >&2
  exit 2
fi
if [[ ! -f "$repo/node_modules/vitest/dist/cli.js" ]]; then
  echo "Install the locked dependencies using the command in README.md." >&2
  exit 2
fi

run_study() (
  cd "$repo/packages/coding-agent"
  if [[ ! -f ../schema/dist/index.js ]]; then
    "$node_cmd" ../../node_modules/typescript/bin/tsc -p ../schema/tsconfig.build.json
  fi
  "$node_cmd" ../../node_modules/vitest/dist/cli.js --run test/suite/course-tool-study.test.ts --silent=false --reporter=verbose "$@"
)

run_lab() (
  cd "$1/packages/agent"
  shift
  "$node_cmd" ../../node_modules/vitest/dist/cli.js --run test/agent-loop.test.ts "$@"
)

export NO_COLOR=1
unset PI_COURSE_PROBE
if [[ -n "${PI_STUDY_DIR:-}" ]]; then
  PI_STUDY_DIR="$(cd "$PI_STUDY_DIR" && pwd -P)"
  case "$PI_STUDY_DIR/" in
    "$root/outputs/archives/"*) echo 'Choose a study directory outside outputs/archives.' >&2; exit 2 ;;
  esac
  export PI_STUDY_DIR
fi
case "${1:-after}" in
  upstream)
    run_lab "$repo" -t "should prepare tool arguments for validation"
    ;;
  before)
    scratch="$(mktemp -d "${TMPDIR:-/tmp}/pi-tool-observer.XXXXXXXX")"
    trap 'rm -rf -- "$scratch"' EXIT
    git -C "$repo" archive "$commit" | tar -xf - -C "$scratch"
    ln -s "$repo/node_modules" "$scratch/node_modules"
    model_data="packages/ai/src/providers/data"
    if [[ -d "$repo/$model_data" ]]; then
      ln -s "$repo/$model_data" "$scratch/$model_data"
    fi
    git -C "$scratch" apply "$root/patch/01-fixture-and-initial-observer.patch"
    run_lab "$scratch" -t "course tool outcome observer" --silent=false --reporter=verbose
    ;;
  after)
    run_lab "$repo" --silent=false --reporter=verbose
    ;;
  session|order|feedback|identity)
    run_study -t "course $1"
    ;;
  study)
    run_study
    ;;
  probe)
    if [[ $# -ne 2 ]]; then
      echo 'Usage: bash replay.sh probe <JSON object>' >&2
      exit 2
    fi
    "$node_cmd" -e 'const arg=JSON.parse(process.argv[1]); if(!arg || typeof arg!=="object" || Array.isArray(arg))throw new Error("Expected a JSON object");' -- "$2"
    export PI_COURSE_PROBE="$2"
    run_study -t "course personal probe"
    ;;
  boundary)
    python3 "$root/scripts/collect.py" --boundary "${2:-$root/outputs/pi}"
    ;;
  all)
    python3 "$root/scripts/collect.py" "${2:-$root/outputs/pi}"
    ;;
  *)
    echo "Usage: bash replay.sh [upstream|before|after|session|order|feedback|identity|study|offline|boundary [parent_dir]|probe JSON|all [parent_dir]]" >&2
    exit 2
    ;;
esac
