# Pi 工具调用失败分析与恢复

[**阅读完整实验报告（PDF，10 页）**](docs/实验报告.pdf) · [观测器修复](patch/02-observe-terminal-events.patch) · [会话审计](patch/03-session-audit-and-study.patch) · [实验入口](replay.sh)

工具调用返回错误后，怎样判断工具有没有执行过？如果工单已经写入，重试会不会再创建一张？

本项目基于 [Pi v1.6.0](https://github.com/earendil-works/pi/tree/faac585884ae2c013a6b1400f3e9e77f10b34bac)，沿着模型请求、工具执行、结束事件和会话记录追踪一次调用。通过缺参、抛错、并行乱序和写入超时等实验，分别检查观测器能否记全结果、能否把结果配回原请求，以及智能体能否安全重试。

## 主要发现

| 实验条件 | 对照方法 | 报告中的结果 |
| --- | --- | --- |
| 成功、缺参、执行抛错和混合批次，共 5 次请求 | 将观测点从 `afterToolCall` 移到 `tool_execution_end` | 记录从 3/5 增至 5/5，实际执行次数和下一轮模型反馈保持一致 |
| 12 批受控并行实验，共 36 次调用 | 按结束顺序配对，或按同一轮内唯一的 `toolCallId` 配对 | 请求错配从 24/36 降至 0/36 |
| GLM-4.5-Air，24 对写入后超时实验 | 默认提示与「重试前先查工单」提示 | 成功会话从 10/24 增至 24/24，重复开单从 14/24 降至 0/24 |

缺参请求在 [参数校验](https://github.com/earendil-works/pi/blob/faac585884ae2c013a6b1400f3e9e77f10b34bac/packages/agent/src/agent-loop.ts#L708) 时就会结束，工具没有进入 `execute`。写入后超时也会返回错误，此时工单已经存在。结束事件能补全调用结果，重试前还需要查询业务记录。同一轮出现重复调用标识时，审计扩展将对应关系标为歧义。

## 快速开始

核心实验使用固定的模型响应，无需 API 密钥或模型权重。请准备支持 SHA-256 仓库的 Git、Bash、Node.js 24、npm、Python 3.10+、curl 和 tar。首次安装需要联网。

```bash
git clone https://github.com/Highsun/AI-Agent-ToolCall-Failure-Research.git
cd AI-Agent-ToolCall-Failure-Research
bash scripts/rebuild.sh https://github.com/earendil-works/pi.git
bash replay.sh all
```

[重建脚本](scripts/rebuild.sh) 在 `pi/` 中检出固定提交 `faac585`，依次应用三个补丁并安装依赖。已有这份打好补丁的工作树时，直接运行 `bash replay.sh all`。

### 怎样判断复验成功

[采集脚本](scripts/collect.py) 依次运行以下四个阶段。`before` 故意还原漏记问题，采集器会核对失败用例和退出码。下表是报告中的复验记录。

| 阶段 | 预期结果 | 检查内容 |
| --- | --- | --- |
| `upstream` | 1 项通过 | 上游参数校验用例 |
| `before` | 2 项通过，2 项失败，退出码为 1 | 初版观测器漏记缺参请求，影响缺参和混合批次 |
| `after` | 44 项通过 | 修复后逐项核对请求、执行过程和模型收到的反馈 |
| `study` | 29 项通过 | 核对并行顺序、取消、会话落盘和分支恢复等行为 |

运行时，终端的 `Evidence:` 行会给出本次结果目录 `outputs/pi/run-…/`。`results.json` 汇总各组对照，`calls.csv` 逐行记录并行和顺序调用的配对结果。四个同名 `.log` 文件保留各阶段输出。

要查看单次请求，可以运行下面的命令。第一个例子中，Pi 先把字符串 `"5.9"` 转成整数 `5`，再检查范围。第二条命令核对[四组边界输入](fixtures/boundary/expectations.json)。

```bash
bash replay.sh probe '{"count":"5.9"}'
bash replay.sh boundary
```

要在浏览器中逐条查看请求顺序、结束顺序和执行记录，把 `<结果目录>` 换成 `all` 输出的路径，运行 `python3 demo/lab/build.py "<结果目录>"`，打开同目录生成的 `Pi-Lab.html`。

## 模型实验（可选）

完整批次使用 GLM-4.5-Air 和两款本地 Qwen3 模型（4B、8B，MLX 4 位量化）。需要 Apple Silicon Mac、uv 和 Python 3.13。下列步骤会下载模型权重和公开数据，执行 `--fresh` 会调用 GLM API 并消耗额度。

1. 完成上面的 Pi 环境准备，运行 `bash scripts/setup_models.sh`。按 [.env.example](.env.example) 在本机 `.env` 中填写 `GLM_API_KEY`。
2. 运行 `bash scripts/reproduce.sh benchmarks --sources`，准备 Olist 订单、BFCL 问题与参考答案，以及 AgentLogs 汇总数据。
3. 在同一个终端依次执行以下命令。`transfer` 会复用 `orders` 的对照记录，两者需要使用同一批次名。

```bash
batch="run-$(date +%Y%m%d-%H%M%S)"
bash scripts/reproduce.sh orders --fresh "$batch"
bash scripts/reproduce.sh transfer --fresh "$batch"
bash scripts/reproduce.sh benchmarks --fresh "$batch"
```

新结果写入 `outputs/runs/<批次名>/`。例如，运行 `bash scripts/reproduce.sh orders --offline "$batch"` 可以用该批次已有记录重新评分。报告中的 `bash replay.sh offline` 读取历史归档 `outputs/archives/v1/`，该归档仅在本地保留。

## 代码导航

| 路径 | 内容 |
| --- | --- |
| [补丁 01](patch/01-fixture-and-initial-observer.patch) · [02](patch/02-observe-terminal-events.patch) · [03](patch/03-session-audit-and-study.patch) | 固定输入和初版观测器、结束事件修复、会话审计扩展与回归用例 |
| [src/orders](src/orders/) · [src/transfer](src/transfer/) · [src/benchmarks](src/benchmarks/) | 订单核账、跨任务迁移、公开任务的实验与评分程序 |
| [src/models](src/models/) · [src/shared](src/shared/) | 模型接口、本地推理、执行循环和预约工具 |
| [external](external/) · [fixtures/boundary](fixtures/boundary/) | 公开数据准备程序、中文请求和参数边界预期 |
| [scripts](scripts/) · [demo](demo/) | 环境准备、批次调度、结果采集、绘图和交互页面源码 |

仓库保留复现代码、固定边界输入和完整报告。`pi/`、`runtime/`、`fixtures/external/` 与 `outputs/` 由本地安装或实验生成，凭据仅保存在本机 `.env`。
