#!/usr/bin/env bash
# Score a frozen batch, prepare sources or start/resume an explicit inference run.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
unset PI_REPLICA PI_FOLLOWUP PI_EXTERNAL PI_WINDOW PYTHONOPTIMIZE

usage() {
  echo 'bash scripts/reproduce.sh orders|transfer|benchmarks --offline [run-YYYYMMDD-HHMMSS]'
  echo 'bash scripts/reproduce.sh orders|benchmarks --fresh [run-YYYYMMDD-HHMMSS]'
  echo 'bash scripts/reproduce.sh transfer --fresh run-YYYYMMDD-HHMMSS  # same batch as orders'
  echo 'bash scripts/reproduce.sh benchmarks --sources'
}
suite="${1:-}"
action="${2:-}"
batch="${3:-}"
case "$suite" in
  orders)     folder=real; variable=PI_REPLICA ;;
  transfer)   folder=next; variable=PI_FOLLOWUP ;;
  benchmarks) folder=external; variable=PI_EXTERNAL ;;
  *) usage; exit 2 ;;
esac
if [[ $# -gt 3 || ( $# -eq 3 && ! "$batch" =~ ^run-[0-9]{8}-[0-9]{6}$ ) ]]; then
  usage >&2
  exit 2
fi

score() {
  python3 -m "src.$suite.score" --final
}

case "$action" in
  --offline)
    if [[ -n "$batch" ]]; then
      [[ -d "outputs/runs/$batch/trace/$folder" ]] || { echo "Missing $suite batch: $batch" >&2; exit 2; }
      export "$variable=$batch"
    fi
    score
    exit ;;
  --sources)
    [[ "$suite" == benchmarks && -z "$batch" ]] || { usage >&2; exit 2; }
    mkdir -p runtime fixtures/external outputs/sources
    if [[ ! -x runtime/ext-venv/bin/python ]]; then
      uv venv --cache-dir runtime/uv-cache --python 3.13 runtime/ext-venv
    fi
    uv pip install --cache-dir runtime/uv-cache --python runtime/ext-venv/bin/python 'duckdb==2.0.1'
    for job in fetch questions orders logs; do
      runtime/ext-venv/bin/python "external/$job.py"
    done
    exit ;;
  --fresh) ;;
  *) usage >&2; exit 2 ;;
esac

# The 32 first repetitions and 50 six-turn controls must come from this run.
if [[ "$suite" == transfer ]]; then
  if [[ -z "$batch" || ! -f "outputs/runs/$batch/trace/real/sessions.csv" ]]; then
    echo '请先完成 orders --fresh，再给 transfer --fresh 传入同一批次名。' >&2
    exit 2
  fi
fi
grep -Eq '^[[:space:]]*GLM_API_KEY[[:space:]]*=.{12,}' .env || {
  echo '请在 .env 中配置 GLM_API_KEY。' >&2
  exit 2
}
if [[ -z "$batch" ]]; then
  batch="run-$(date +%Y%m%d-%H%M%S)"
  mkdir -p outputs/runs
  mkdir "outputs/runs/$batch"
fi
export "$variable=$batch"
data="outputs/runs/$batch/trace/$folder"
echo "本轮推理结果写入 $data"
case "$suite" in
  orders)
    for model in glm 4 8; do
      for phase in main guard holdout; do
        bash scripts/run.sh orders "$phase" "$model"
      done
    done ;;
  transfer)
    bash scripts/run.sh transfer repeat glm
    bash scripts/run.sh transfer budget 8
    for model in glm 8 4; do
      bash scripts/run.sh transfer rooms "$model"
      bash scripts/run.sh transfer fork "$model"
    done ;;
  benchmarks)
    # Freeze the inputs once. A resumed batch must keep its original sample.
    if [[ ! -d "$data" ]]; then
      for file in orders questions references; do
        if [[ ! -s "fixtures/external/$file.json" ]]; then
          echo "缺少 fixtures/external/$file.json，请先运行 bash scripts/reproduce.sh benchmarks --sources。" >&2
          exit 2
        fi
      done
      mkdir -p "$data"
      cp fixtures/external/{orders,questions,references}.json "$data/"
      if [[ -f outputs/sources/agentlogs.json ]]; then
        cp outputs/sources/agentlogs.json "$data/"
      fi
    fi
    for file in orders questions references; do
      [[ -s "$data/$file.json" ]] || { echo "Missing input: $data/$file.json" >&2; exit 2; }
    done
    for model in glm 4 8; do
      for phase in orders live language rooms; do
        bash scripts/run.sh benchmarks "$phase" "$model"
      done
      if [[ "$model" == glm ]]; then
        PI_WINDOW=1 bash scripts/run.sh benchmarks language glm
        PI_WINDOW=1 bash scripts/run.sh benchmarks rooms glm
      fi
    done ;;
esac
score
