<div align="center">

<img src="docs/images/banner.svg" alt="p4nest" width="100%">

# p4nest

**用声明式拓扑，跑起一个可编程的 P4 网络实验室。**

[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-0.13.0-success.svg)](pyproject.toml)

</div>

## 简介

`p4nest` 是一个面向 P4 网络实验的 Python 工具包。它把编译、组网、P4Runtime 管线安装、流表下发和运行时控制串成一条可复现的路径，让实验从“手工拼命令”变成“描述拓扑与意图，然后运行”。

它不替代 Mininet 或 BMv2，而是站在它们之上，提供一套稳定的实验外壳：

```text
拓扑与流表 → 实验编排 → 环境插件 → 真实或模拟网络
```

当前版本 `0.13.0`，已实现的后端是 **BMv2 + Mininet**。Tofino 等后端计划通过同一套拓扑、流表和控制契约接入。

## 设计目标

| 目标 | 做法 |
|---|---|
| 实验可复现 | 拓扑、流表和运行记录都落到文件 |
| 后端可替换 | 通过四个端口隔离编译器、数据面、控制面和探针 |
| 核心保持轻量 | `import p4nest` 不加载 Mininet、gRPC 或 P4Runtime |
| 行为可观察 | `run.json`、日志、pcap 与事务 journal 统一输出 |
| 迁移不丢历史 | 内置旧 `runtime.json` → `flows.json` 转换工具 |

## 架构总览

<p align="center">
  <img src="docs/images/architecture.svg" alt="p4nest 架构总览：入口、内核、核心服务、四端口与环境插件" width="100%">
</p>

整个系统分成六层：

| 层 | 职责 |
|---|---|
| 用户入口 | CLI 与 Python API，负责参数、调用和结果渲染 |
| 实验内核 | 编排实验生命周期，维护插件、能力、状态与 `run.json` |
| 核心服务 | Build、Flows、Control、Traffic 四个可独立测试的服务 |
| 四个端口 | Compiler、DataPlane、ControlPlane、Probe，定义后端能力边界 |
| 环境插件 | `mininet-bmv2` 与 `fake`，实现端口，不反向依赖核心 |
| 运行环境 | Linux + Mininet + BMv2 + P4Runtime，或纯内存假环境 |

核心不依赖具体后端：

```text
contracts / model / kernel / build / flows / control / traffic
    不直接 import Mininet、gRPC 或 P4Runtime
```

所有后端差异都收敛在插件里：

```text
p4nest/plugins/mininet_bmv2/   真实实验环境
p4nest/plugins/fake/           无依赖测试环境
```

## 实验生命周期

<p align="center">
  <img src="docs/images/workflow.svg" alt="p4nest 实验生命周期：校验、计划、编译、启动、连接、安装、下发与运行时控制" width="100%">
</p>

一次实验按下面的顺序推进：

| 阶段 | 做什么 | 失败时 |
|---|---|---|
| 校验拓扑 | 检查字段、引用、端口和链路 | 一次性报告全部问题 |
| 生成计划 | 交换机分组、程序去重、目录规划 | 不创建运行状态 |
| 编译 P4 | `p4c-bm2-ss` 生成 BMv2 JSON 与 P4Info | 保留构建报告 |
| 启动网络 | 创建 Mininet 拓扑与 BMv2 进程 | 回滚已启动资源 |
| 连接控制面 | 等待交换机 ready，建立 P4Runtime 通道 | 关闭已连接通道 |
| 安装并下发 | 安装 pipeline，应用 flows、member 和 group | 由内核统一停止 |
| 运行时控制 | 读写表项、PacketOut、journal 与恢复 | journal 保留待恢复记录 |

实验的可观察输出：

| 输出 | 内容 |
|---|---|
| `<workdir>/logs/run.json` | 状态、交换机端点、控制 socket、flows 路径 |
| `<workdir>/logs/` | 交换机日志、运行日志、控制服务锁 |
| `<workdir>/pcaps/` | 探针抓包结果 |
| `<workdir>/build/` | P4 编译产物 |
| journal | 事务写入记录与 `IN_DOUBT` 恢复依据 |

## 核心概念

| 概念 | 说明 |
|---|---|
| `Topology` | 一次实验的声明式拓扑：主机、交换机、链路 |
| `TopologyPlan` | 由拓扑推导出的后端中立执行计划：交换机、程序、目录 |
| `FlowConfig` | `flows.json` 的不可变模型，负责解析、校验与持久化 |
| `RunRecord` | `run.json` 的领域模型，描述实验状态与端点 |
| `EnvironmentPlugin` | 一套完整环境：编译、数据面、控制面、探针 |
| `Port` | 核心与插件之间的稳定契约：Compiler、DataPlane、ControlPlane、Probe |

## 核心能力

| 能力 | 说明 |
|---|---|
| 拓扑校验 | 字段、引用、端口占用、链路方向一次性检查 |
| P4 编译 | 支持自动、强制、跳过三种构建模式 |
| P4Runtime | pipeline 安装、表项读写、默认动作、PacketOut |
| action profile | member / group 的读写与增删改 |
| 流表模型 | exact、LPM、ternary、range、optional、valid 匹配 |
| 事务控制 | 写串行化、journal、`IN_DOUBT` 恢复 |
| 流量实验 | 报文构造、过滤、抓包解析与结果匹配 |
| 插件诊断 | `plugins list/show` 与 `doctor` |
| 旧格式迁移 | 旧 `runtime.json` 转换为新 `flows.json` |

## 环境要求

| 项目 | 要求 |
|---|---|
| 操作系统 | Linux |
| Python | >= 3.10 |
| 网络环境 | Mininet（含 `mnexec`）、`simple_switch_grpc`、`p4c-bm2-ss`、`tcpdump`、`tc` |
| 权限 | 真实网络实验需要 root |
| Python 依赖 | `grpcio`、`protobuf`、`p4runtime` |

只跑单元测试或 `fake` 插件时，不需要 Mininet、BMv2、`p4c` 和 root。

## 安装

```bash
git clone https://github.com/baeonx/p4nest.git
cd p4nest

python3 -m venv .venv
source .venv/bin/activate

pip install -e ".[dev]"
```

安装后可以用下面的命令检查入口和内置插件：

```bash
p4nest --help
p4nest plugins list
```

> 使用虚拟环境时，`sudo` 可能找不到 `p4nest`。可以改用
> `sudo "$(command -v p4nest)" ...`，或直接写虚拟环境中的绝对路径。

## CLI 概览

| 命令 | 作用 |
|---|---|
| `p4nest validate` | 校验拓扑 JSON |
| `p4nest build` | 编译拓扑引用的 P4 程序 |
| `p4nest run` | 构建、启动、连接、安装 pipeline、下发 flows |
| `p4nest switch` | 运行时表项、member/group、PacketOut、journal、recover |
| `p4nest plugins` | 列出或查看环境插件 |
| `p4nest doctor` | 检查 Python 模块、外部命令和 root 权限 |
| `p4nest migrate-runtime` | 旧 `runtime.json` → `flows.json` |

### 常用参数

| 参数 | 说明 |
|---|---|
| `--topo` | 拓扑 JSON 路径 |
| `--workdir` | 工作目录；默认使用当前目录 |
| `--plugin` | 环境插件名，默认 `mininet-bmv2` |
| `--plugin-opt KEY=VALUE` | 透传插件选项；值优先按 JSON 解析 |
| `--flows` | `flows.json` 路径 |
| `--control` | 在交互式 `run` 期间启动运行时控制服务 |
| `--read-only` | 应用 flows、读回表项后停止 |
| `--no-cli` | 不进入 Mininet 交互式 CLI |
| `--json` | `switch` / `plugins` 的结构化输出 |

`--control` 与 `--no-cli`、`--read-only` 互斥。控制服务需要跟随实验进程存活，实验退出时服务一起停止。

旧后端参数已从 CLI 移除，统一使用 `--plugin-opt`：

| 已移除 | 新写法 |
|---|---|
| `--p4c` | `--plugin-opt p4c=...` |
| `--p4c-arg` | `--plugin-opt p4c_args='[...]'` |
| `--bmv2-exe` | `--plugin-opt bmv2_exe=...` |
| `--grpc-base` | `--plugin-opt grpc_base=...` |
| `--thrift-base` | `--plugin-opt thrift_base=...` |
| `--device-id-base` | `--plugin-opt device_id_base=...` |

### switch 子命令

```text
switch list
switch read
switch insert / modify / delete
switch default
switch apply

switch member  read / insert / modify / delete
switch group   read / insert / modify / delete

switch packet-out
switch journal list / show
switch recover
```

所有 `switch` 命令都通过 `--run <run.json>` 定位实验，默认超时 30 秒，可用 `--timeout` 调整。

## Python API

| 入口 | 作用 |
|---|---|
| `Lab.from_topology(...)` | 从拓扑创建实验 |
| `lab.preflight()` | 启动前检查拓扑、程序和插件能力 |
| `lab.build(force=False)` | 只构建 P4 产物 |
| `lab.up()` | 启动并保持实验运行 |
| `lab.apply_flows()` | 应用流表 |
| `lab.read_flows()` | 读回当前表项 |
| `lab.run()` | 一次性运行 |
| `lab.stop()` | 停止实验并清理资源 |
| `lab.create_group(name)` | 创建交换机分组 |
| `lab.controller(name)` | 获取交换机控制通道 |

`Lab.up()` 会完成构建、启动网络、连接交换机、安装 pipeline、应用 flows，并启动运行时控制服务；`Lab.run()` 是一次性入口，默认不启动运行时控制服务。

公共 API 可以从顶层导入：

```python
from p4nest import Lab, Topology, PathResolver
```

核心错误类型也位于顶层，例如 `TopologyError`、`FlowError`、`ControlPlaneError` 和 `P4NestError`。

## 拓扑模型

拓扑是普通 JSON，顶层字段：

| 字段 | 说明 |
|---|---|
| `name` | 拓扑名；省略时取文件名 |
| `hosts` | 主机名到主机定义的映射 |
| `switches` | 交换机名到交换机定义的映射 |
| `links` | 链路列表，格式为 `[端点, 端点, 可选延迟, 可选带宽]` |

主机字段：

| 字段 | 说明 |
|---|---|
| `ip` | 主机接口地址，例如 `10.0.0.1/24` |
| `mac` | 可选 MAC；省略时由后端分配 |
| `commands` | 主机启动后在命名空间内执行的命令 |

交换机字段：

| 字段 | 说明 |
|---|---|
| `switch_type` | 后端类型，默认 `bmv2`；省略时由插件补全 |
| `p4_source` | P4 源文件路径 |
| `program` / `p4` | 预编译 BMv2 JSON 路径 |
| `p4info` | P4Info 路径 |
| `cpu_port` | CPU 端口，需要 PacketIn/Out 时使用 |
| `priority_queues` | BMv2 优先级队列数量 |
| `grpc_port` / `thrift_port` | 控制面端口；省略时自动分配 |
| `device_id` | P4Runtime device ID；省略时自动分配 |
| `cli_input` | 交换机启动后喂给 CLI 的输入文件 |

链路端点有两种写法：

```text
主机名          例如 h1
交换机名-p端口  例如 s1-p1
```

## flows.json 模型

`flows.json` 是“交换机名 → 记录列表”的对象。一条普通表项支持：

| 字段 | 说明 |
|---|---|
| `table` | 表名，必须与 P4Info 一致 |
| `match` | 匹配字段名到值的映射 |
| `action` | 动作名 |
| `params` / `action_params` | 动作参数 |
| `priority` | 优先级，ternary/range 表项通常需要 |
| `default_action` | 是否为默认动作；默认动作不能带 `match` |
| `member_id` / `group_id` | 指向 action profile member/group |

匹配值写法：

| 匹配类型 | 写法 |
|---|---|
| exact | 标量，例如整数、IP、MAC |
| LPM | CIDR 字符串，或 `[地址, 前缀长度]` |
| ternary | `[值, 掩码]` |
| range | `[下界, 上界]` |
| optional | `null` 或普通值 |
| valid | `true` / `false` |

action profile 记录使用 `type` 区分：

| `type` | 关键字段 |
|---|---|
| `member` | `action_profile`、`member_id`、`action`、`params` |
| `group` | `action_profile`、`group_id`、`members`、`weights`、`max_size` |

`flows` 会在加载时校验：动作来源必须唯一、默认动作不能带 match、member/group 引用必须存在、JSON 不允许重复键。

## 环境插件

| 插件 | 适用场景 | 能力 |
|---|---|---|
| `mininet-bmv2` | 真实实验 | 编译、Mininet 数据面、P4Runtime 控制面、探针、pcap |
| `fake` | 单元测试、迁移验证 | 纯内存数据面、内存控制面、确定性行为 |

查看插件：

```bash
p4nest plugins list
p4nest plugins show mininet-bmv2
```

插件 manifest 会声明：

```text
name / version / contract_version
switch_types
capabilities
required_commands
description
```

`doctor` 和内核能力检查会使用这些声明；当前 `doctor` 仍有一小段 Mininet/BMv2 依赖是硬编码的，后续会改为完全由 manifest 驱动。

## 项目结构

```text
p4nest/
├── cli/            命令行解析、分派、渲染与子命令
├── contracts/      稳定协议、DTO、契约错误
├── kernel/         插件注册、能力检查、实验生命周期
├── model/          拓扑、计划、分组、表项、run.json、错误
├── build/          基于 Compiler 端口的构建编排
├── flows/          flows.json 模型、持久化与应用
├── control/        运行时控制服务/客户端与事务 journal
├── traffic/        报文构造、解析与抓包编排
├── plugins/
│   ├── mininet_bmv2/   Mininet + BMv2 环境实现
│   │   ├── compiler.py
│   │   ├── dataplane.py
│   │   ├── controlplane.py
│   │   ├── entries.py
│   │   ├── codec.py
│   │   ├── match.py
│   │   └── p4info.py
│   └── fake/           无依赖测试环境
├── shell/
│   └── lab.py      Lab 门面
└── migrate/        旧 runtime.json → flows.json 迁移工具
```

## 开发与测试

```bash
# 全量测试
pytest tests -q

# 只跑单元测试
pytest tests/unit -q

# 代码检查
ruff check .
```

测试标记：

| 标记 | 需要的环境 |
|---|---|
| `build` | `p4c` |
| `network` | root、Mininet、BMv2、`tc` |
| `control` | root、Mininet、BMv2、`tc`、`p4c` |
| `smoke` | root、Mininet、BMv2、`p4c` |

普通单元测试使用 `fake` 插件；真实 Mininet/BMv2 测试需要 root 和完整工具链。

## 从 0.12 迁移

`0.13` 删除了兼容 shim，只保留新的导入路径。`Lab` API 和 CLI 命令不变，外部脚本需要更新 import：

| 已移除 | 新路径 |
|---|---|
| `p4nest.session.Lab` | `p4nest.shell.lab.Lab` |
| `p4nest.topology` | `p4nest.model.topology` |
| `p4nest.plan` | `p4nest.model.plan` |
| `p4nest.paths` | `p4nest.model.paths` |
| `p4nest.manifest` | `p4nest.model.manifest` |
| `p4nest.group` | `p4nest.model.groups` |
| `p4nest.errors` | `p4nest.model.errors` |
| `p4nest.network` | `p4nest.plugins.mininet_bmv2` |
| `p4nest.p4rt` | `p4nest.model.table` / 插件 `entries` |
| `p4nest.build.compiler` | `p4nest.plugins.mininet_bmv2.compiler` |
| `p4nest.build.P4Compiler` | `p4nest.plugins.mininet_bmv2.compiler` |

推荐统一从顶层导入公共 API：

```python
from p4nest import Lab, Topology, PathResolver
```

## 常见问题

### 为什么需要 root？

真实实验需要 Mininet 创建网络命名空间、启动 `simple_switch_grpc` 并使用 `tc` 配置链路。只跑单元测试或 `fake` 插件时不需要 root。

### `run --control` 为什么要求交互式 CLI？

控制服务需要跟随实验进程存活。`--control` 与 `--no-cli` / `--read-only` 互斥，否则实验会立刻退出，服务也随之停止。

### `run.json` 在哪里？

默认在 `<workdir>/logs/run.json`。`switch` 命令通过它定位控制 socket、交换机和端口。

### 如何不装 Mininet 也能验证流程？

选择 `fake` 插件即可。它提供纯内存的数据面与控制面，适合单元测试、CLI 流程验证和迁移检查。

### P4 程序和流表名称对不上怎么办？

`flows.json` 中的 `table`、`action`、`params` 必须来自 P4Info。先用 `p4c` 生成 P4Info，再对照表名和动作名检查。

## 贡献

欢迎提交 Issue 和 Pull Request。提交前请确认：

```bash
pytest tests/unit -q
ruff check .
```

行为变更请同时补充测试和文档；重构请保持外部行为不变。

## 许可证

[Apache-2.0](LICENSE)
