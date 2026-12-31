# /// script
# requires-python = ">=3.10"
# dependencies = ["matplotlib==3.10.8"]
# ///
"""Draw the five report figures from archived observations, with no model calls.

From code/: uv run scripts/plot_report.py
A Chinese sans-serif font is required. --output can redirect all five PNGs.
"""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

import matplotlib as mpl

mpl.use("Agg")
from matplotlib import font_manager as fm
from matplotlib import pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import Patch, Rectangle

MODELS = {"glm": "GLM-4.5-Air", "4": "Qwen3-4B", "8": "Qwen3-8B"}
INK, BLUE, ICE = "#162B3D", "#175578", "#A4CFDE"
RUST, GRAY, RULE = "#C4572E", "#E0E6EA", "#CCD5DC"


def configure():
    names = {f.name for f in fm.fontManager.ttflist}
    cjk = next((f for f in ("Hiragino Sans GB", "PingFang SC", "Noto Sans CJK SC",
                           "Source Han Sans SC", "Microsoft YaHei", "WenQuanYi Zen Hei",
                           "Noto Sans CJK JP", "Arial Unicode MS") if f in names), None)
    if not cjk:
        raise SystemExit("Install Noto Sans CJK SC or another Chinese font listed in configure().")
    mpl.rcParams.update({
        "font.family": ["DejaVu Sans", cjk],
        "font.size": 10, "text.color": INK, "axes.labelcolor": INK,
        "xtick.color": INK, "ytick.color": INK, "axes.axisbelow": True,
        "xtick.major.size": 0, "ytick.major.size": 0, "axes.spines.top": False,
        "axes.spines.right": False, "axes.spines.left": False, "axes.edgecolor": RULE,
        "legend.frameon": False, "legend.handlelength": 1.2, "legend.handletextpad": .5,
        "savefig.facecolor": "white", "savefig.dpi": 360,
    })


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def legend(fig, entries, y):
    handles = [Patch(facecolor=color, label=name) for name, color in entries]
    fig.legend(handles=handles, loc="center", bbox_to_anchor=(.5, y), ncol=len(entries))


def paths(study):
    """Show observed event positions, never wall-clock intervals."""
    events = {}
    for line in (study / "after.log").read_text(encoding="utf-8").splitlines():
        if line.startswith("COURSE_TOOL_TRACE "):
            item = json.loads(line.split(" ", 1)[1])
            events[item["name"]] = item
    stages = {"tool_execution_start": "开始", "beforeToolCall": "执行前钩子",
              "execute": "执行工具", "afterToolCall": "执行后钩子",
              "tool_execution_end": "结束事件", "toolResult message_end": "结果消息"}
    rows = {"valid argument": "参数合法", "missing required argument": "缺少 value",
            "execution throws": "执行抛错"}
    fig, ax = plt.subplots(figsize=(7.1, 1.66))
    ax.set_position([.01, .02, .98, .97])
    ax.set(xlim=(-1.57, 6.22), ylim=(-.47, 3.02))
    ax.set_axis_off()
    for j, name in enumerate([*stages.values(), "反馈"]):
        ax.text(j, 2.7, name, ha="center", va="center")
    ax.axhline(2.38, color=RULE, lw=.8)
    for y, (key, name) in zip([2, 1, 0], rows.items()):
        record = events[key]
        last = record["modelResults"][-1][0]
        positions = [list(stages).index(e["stage"]) for e in record["stages"]]
        ax.text(-1.52, y, name, va="center")
        for a, b in zip(positions, positions[1:]):
            ax.plot([a, b], [y, y], lw=1.25, c=BLUE if b == a+1 else "#899EAB",
                    ls="-" if b == a+1 else (0, (3, 3)))
        for j in positions:
            fail = j >= 4 and last["isError"]
            ax.scatter(j, y, s=57, zorder=3, c=RUST if fail else BLUE,
                       marker="X" if fail else "o", edgecolors="white", linewidths=.65)
        ax.text(6, y, "错误" if last["isError"] else "成功", va="center", ha="center",
                color=RUST if last["isError"] else BLUE)
    return fig


def identity(study):
    """Rows are requested IDs, columns are IDs assigned by each offline join."""
    data = [r for r in read(study / "calls.csv") if r["mode"] == "parallel"]
    ids = sorted({r["request"] for r in data})
    count = Counter(r["request"] for r in data)
    colors = LinearSegmentedColormap.from_list("frequency", ["#F2F5F7", ICE, BLUE])
    fig, axes = plt.subplots(1, 2, figsize=(7.1, 2.34))
    fig.subplots_adjust(left=.095, right=.98, top=.81, bottom=.225, wspace=.30)
    for i, (ax, col, name) in enumerate(zip(axes, ["same_position_end", "joined_end"],
                                            ["按位置配对", "按调用标识配对"])):
        freq = Counter((r["request"], r[col]) for r in data)
        values = [[freq[a, b] for b in ids] for a in ids]
        ax.imshow(values, cmap=colors, vmin=0, vmax=max(count.values()), aspect="auto")
        for y, row in enumerate(values):
            for x, n in enumerate(row):
                ax.text(x, y, str(n), ha="center", va="center", fontsize=11,
                        color="white" if n > .65*count[ids[y]] else INK)
        for pos in range(1, len(ids)):
            ax.axhline(pos - .5, color="white", lw=1.5)
            ax.axvline(pos - .5, color="white", lw=1.5)
        ax.set_xticks(range(len(ids)), labels=ids)
        ax.set_yticks(range(len(ids)), labels=ids)
        ax.set_title(f"({chr(97+i)})  {name}", fontsize=11, pad=10)
        ax.spines["bottom"].set_visible(False)
    axes[0].set_ylabel("请求标识", labelpad=6)
    fig.supxlabel("配对得到的结束事件标识", x=.54, y=.016, fontsize=10)
    return fig


def orders(trace):
    rows = [r for r in read(trace / "real/sessions.csv") if r["split"] == "main"]
    arms = {"base": "Base", "assist": "Assist", "guard": "Guard"}
    fig, axes = plt.subplots(1, 3, figsize=(7.1, 2.66), sharey=True)
    fig.subplots_adjust(left=.086, right=.99, top=.72, bottom=.127, wspace=.13)
    legend(fig, [("完整成功", BLUE), ("写入状态正确、任务失败", ICE)], .936)
    reference = {(r["order"], r["fault"]) for r in rows}
    for i, (ax, (model, name)) in enumerate(zip(axes, MODELS.items())):
        for j, arm in enumerate(arms):
            subset = [r for r in rows if r["model"] == model and r["arm"] == arm]
            n = len(subset)
            assert len(reference) == n and reference == {(r["order"], r["fault"]) for r in subset}
            assert all(r["state"] == "True" or r["success"] != "True" for r in subset)
            state = sum(r["state"] == "True" for r in subset)
            success = sum(r["success"] == "True" for r in subset)
            ax.bar(j, state/n, width=.62, color=ICE)
            ax.bar(j, success/n, width=.62, color=BLUE)
            ax.text(j, success/n - .065, str(success), ha="center", va="center",
                    color="white", fontsize=9.5)
        ax.set(xlim=(-.53, 2.53), ylim=(0, 1.02))
        ax.set_title(name, fontsize=10.5, pad=6)
        ax.set_xticks(range(3), arms.values(), fontsize=9)
        ax.set_yticks([0, .25, .5, .75, 1], ["0%", "25%", "50%", "75%", "100%"], fontsize=9)
        ax.grid(axis="y", color=RULE, linewidth=.6)
    return fig


def rooms(trace):
    rows = [r for r in read(trace / "next/sessions.csv")
            if r["arm"] == "guard" and r["cap"] == "8" and r["exp"] in {"rooms", "fork"}]
    fig, ax = plt.subplots(figsize=(7.1, 2.59))
    ax.set_position([.315, .127, .646, .703])
    legend(fig, [("完整成功", BLUE), ("错订", RUST), ("其他失败", GRAY)], .938)
    ax.set(xlim=(0, 1), ylim=(-.52, 6.67))
    ax.set_xticks([0, .25, .5, .75, 1], ["0%", "25%", "50%", "75%", "100%"], fontsize=9)
    ax.set_yticks([])
    ax.grid(axis="x", color=RULE, lw=.65)
    for i, (model, name) in enumerate(MODELS.items()):
        tasks = [r for r in rows if r["model"] == model]
        pairs = {(r["order"], r["fault"], r["rep"]) for r in tasks}
        top = 6.1 - i*2.6
        ax.text(-.47, top-.45, name, va="center", fontsize=9.6)
        for exp, y, label in [("rooms", top, "回执核验"), ("fork", top-.9, "加条件检查")]:
            group = [r for r in tasks if r["exp"] == exp]
            n = len(group)
            assert n == len(pairs) and pairs == {(r["order"], r["fault"], r["rep"]) for r in group}
            assert all(r["success"] != "True" or r["wrong_room"] != "True" for r in group)
            ok = sum(r["success"] == "True" for r in group)
            wrong = sum(r["wrong_room"] == "True" for r in group)
            ax.text(-.022, y, label, va="center", ha="right", fontsize=9)
            left = 0
            for count, color in [(ok, BLUE), (wrong, RUST), (n-ok-wrong, GRAY)]:
                if not count:
                    continue
                portion = count/n
                ax.barh(y, portion, height=.69, left=left, color=color)
                slim = portion < .05
                ax.text(left + (portion+.022 if slim else portion/2), y, str(count),
                        color=INK if color == GRAY else "white", ha="center", va="center")
                left += portion
    return fig


def recovery(trace):
    rows = [r for r in read(trace / "external/external-results.csv")
            if r["run"] == "live" and r["common_set"] == "common_clean" and r["fault"] == "drop"]
    values = {(r["model"], r["case"], r["arm"]): int(r["success"]) for r in rows}
    question = {r["case"]: r["group"] for r in rows}
    assert all(r["injected"] == r["shared"] == "1" for r in rows)
    assert len(values) == len(rows) == 2*len(question)*len(MODELS)
    cells = {(1, 1): ("均成功", BLUE), (0, 1): ("提示后恢复 (+)", "#148977"),
             (0, 0): ("均失败", GRAY), (1, 0): ("提示后退步", RUST)}
    categories = {"simple": "单工具", "multiple": "多选一", "parallel": "并行"}
    fig, ax = plt.subplots(figsize=(7.1, 1.85))
    ax.set_position([.01, .245, .98, .735])
    ax.set_axis_off()
    ax.set(xlim=(-8.1, len(question)+9.5), ylim=(-.79, 4.3))
    cases = []
    start = 0
    for category, name in categories.items():
        ids = sorted((k for k, v in question.items() if v == category),
                     key=lambda k: int(k.rsplit("_", 1)[1].split("-")[0]))
        end = start + len(ids)
        ax.plot([start+.06, end-.06], [3.13, 3.13], color=INK, lw=.7)
        ax.text((start+end)/2, 3.8, f"{name} ({len(ids)})", va="center", ha="center", fontsize=9)
        cases.extend((start+j, k) for j, k in enumerate(ids))
        start = end + .68
    for x, name in [(start+.9, "原始"), (start+5.1, "提示")]:
        ax.text(x, 3.8, name, va="center", ha="center", fontsize=9)
    used = set()
    for i, (model, name) in enumerate(MODELS.items()):
        y = 2.38 - 1.2*i
        ax.text(-8, y, name, va="center", fontsize=9.7)
        scores = []
        for x, case in cases:
            pair = tuple(values[model, case, a] for a in ("base", "assist"))
            used.add(pair)
            scores.append(pair)
            ax.add_patch(Rectangle((x+.05, y-.48), .90, .96, facecolor=cells[pair][1]))
            if pair in {(0, 1), (1, 0)}:
                ax.text(x+.5, y, "+" if pair == (0, 1) else "−", color="white",
                        ha="center", va="center", fontsize=8, weight="bold")
        for x, series in zip([start+.9, start+5.1], zip(*scores)):
            ax.text(x, y, f"{sum(series)}/{len(series)}", va="center", ha="center", fontsize=9.3)
    legend(fig, [item for k, item in cells.items() if k in used], .106)
    return fig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--trace", type=Path, help="Model trace directory with real/, next/ and external/")
    parser.add_argument("--study", type=Path, help="Pi run with after.log and calls.csv")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    outputs = args.code.resolve() / "outputs"
    archive = (outputs / "archives").resolve()
    if bool(args.trace) != bool(args.study):
        parser.error("Supply --trace and --study together to plot a new batch")
    if args.trace:
        trace, study = args.trace.resolve(), args.study.resolve()
        destination = args.output or trace.parent / "figures"
    else:
        trace = archive / "v1/trace"
        study = trace / "study/run-yxztcf5l"
        destination = args.output or outputs / "replay/v1/figures"
    if destination.resolve().is_relative_to(archive):
        parser.error("Choose an output directory outside outputs/archives")
    destination.mkdir(exist_ok=True, parents=True)
    configure()
    for stem, plot, source in [("pi-01", paths, study), ("pi-02", identity, study),
                               ("pi-03", orders, trace), ("pi-05", rooms, trace),
                               ("pi-08", recovery, trace)]:
        figure = plot(source)
        output = destination / f"{stem}.png"
        figure.savefig(output)
        plt.close(figure)
        print(output)


if __name__ == "__main__":
    main()
