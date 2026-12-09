<div align="center">

<img src="docs/images/banner.svg" alt="p4nest" width="100%">

# p4nest

**一个可编程、可观测、易搭建的 P4 网络实验室。**

[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-0.13.0-success.svg)](pyproject.toml)

</div>

`p4nest` 是微内核、插件化的 P4 网络实验工具包：通过声明式拓扑与流表描述实验，自动完成 P4 编译、组网、P4Runtime 管线安装、流表下发和运行时表项控制。

## 亮点

- **微内核 + 插件化**：核心保持稳定，后端通过四个端口接入；新增环境只写插件。
- **异构 P4 部署**：每台交换机可绑定独立的 P4 源文件，同一拓扑内支持多种 pipeline 混合部署，适配分布式实验。
- **声明式实验**：用拓扑和 flows 描述意图，端口与 `device_id` 自动分配。
- **端到端编排**：一条 `run` 完成构建、组网、P4Runtime 安装、流表下发与清理。
- **运行时可观测**：表项读写、默认动作、PacketOut、member/group、journal 与恢复；`run.json`、日志和 pcap 统一输出。
- **匹配语义完整**：支持 exact、LPM、ternary、range、optional、valid。
- **离线可验证**：`fake` 插件在内存中跑完整流程，无需 root、Mininet 或 BMv2。

## 架构

<p align="center">
  <img src="docs/images/architecture.svg" alt="p4nest 架构总览" width="100%">
</p>

p4nest 的核心是 **微内核 + 插件化**：

- **微内核保持稳定**：核心只依赖 `contracts` 和 `model`，负责生命周期、构建、流表、控制和流量这些通用能力。
- **插件承接变化**：真实后端通过 Compiler、DataPlane、ControlPlane、Probe 四个端口接入；新增 Tofino 等环境只写插件，核心不动。
- **测试可以离线**：没有 Mininet、BMv2 或 root 时，用 `fake` 插件在内存中跑完整流程。
- **依赖保持轻量**：`import p4nest` 不会加载 Mininet、gRPC 或 P4Runtime。
- **故障容易定位**：编译、数据面、控制面、探针边界独立，出错时能落到具体一层。

## 实验流程

<p align="center">
  <img src="docs/images/workflow.svg" alt="p4nest 实验生命周期" width="100%">
</p>

## 安装

需要 Python 3.10+。推荐使用虚拟环境，已有 Python 环境可跳过创建和激活虚拟环境这两步。

```bash
git clone https://github.com/baeonx/p4nest.git
cd p4nest

python3 -m venv .venv
source .venv/bin/activate

# 普通使用
pip install -e .

# 需要运行测试时，改用
# pip install -e ".[dev]"

p4nest --help
```

`.[dev]` 表示安装当前项目，并额外安装 `pyproject.toml` 中 `dev` 组的测试依赖（`pytest`、`pytest-cov`）；普通使用只需 `pip install -e .`。如果系统没有 `venv`，Debian/Ubuntu 可先安装 `python3-venv`，或直接使用已有的 Python 环境。

真实实验需要 Linux、Mininet、`simple_switch_grpc`、`p4c-bm2-ss`、`tcpdump`、`tc` 和 root；只跑单元测试或 `fake` 插件不需要这些依赖。

## 用法

| 命令 | 作用 |
|---|---|
| `p4nest validate` | 校验拓扑 JSON |
| `p4nest build` | 编译拓扑引用的 P4 程序 |
| `p4nest run` | 构建、启动、连接、安装 pipeline、下发 flows |
| `p4nest switch` | 运行时表项、member/group、PacketOut、journal、recover |
| `p4nest plugins` | 列出或查看环境插件 |
| `p4nest doctor` | 检查运行依赖 |
| `p4nest migrate-runtime` | 旧 `runtime.json` → `flows.json` |

常用参数：

```text
--topo <path>              拓扑文件
--workdir <dir>            工作目录
--plugin <name>            环境插件，默认 mininet-bmv2
--plugin-opt KEY=VALUE     透传插件选项，值优先按 JSON 解析
--flows <path>             flows.json
--control                  交互式 run 期间启动运行时控制服务
```

Python API：

| 入口 | 作用 |
|---|---|
| `Lab.from_topology(...)` | 从拓扑创建实验 |
| `lab.build()` | 只构建 P4 产物 |
| `lab.up()` | 启动并保持实验运行 |
| `lab.read_flows()` | 读回当前表项 |
| `lab.run()` | 一次性运行 |
| `lab.stop()` | 停止并清理资源 |

## 项目结构

```text
p4nest/
├── cli/            命令行
├── contracts/      稳定协议与 DTO
├── kernel/         插件注册与实验生命周期
├── model/          拓扑、计划、表项、run.json
├── build/          构建编排
├── flows/          flows.json 模型与应用
├── control/        运行时控制与事务 journal
├── traffic/        报文构造、解析与抓包
├── plugins/        mininet-bmv2 / fake
├── shell/          Lab 门面
└── migrate/        runtime.json 迁移
```

## 开发

```bash
# 单元测试（使用 fake 插件，无需 root）
pytest tests/unit -q

# 全量测试
pytest tests -q
```

普通单元测试不依赖 Mininet、BMv2 或 root；真实网络测试需要完整工具链。

## 贡献

欢迎提交 Issue 和 Pull Request。

- 行为变更：附带测试与文档。
- 重构：保持外部行为不变。
- 提交前：运行 `pytest tests/unit -q`。

## 许可证

本项目使用 [Apache-2.0](LICENSE) 许可证。
