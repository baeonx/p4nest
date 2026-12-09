# p4nest

P4 Network Emulation & Switch Toolkit.

Declarative topology in, running BMv2 lab out: compile P4, start Mininet and
`simple_switch_grpc`, install the P4Runtime pipeline, apply flows, and control
tables at runtime through one CLI or Python API.

## Status

Early development (`0.13`). The current code targets BMv2 + Mininet only.
Tofino and other backends are planned behind the same topology, flow, and
control interfaces.

## Requirements

- Linux
- Python >= 3.10
- Mininet, `simple_switch_grpc`, `p4c-bm2-ss`, `tc`
- Root for real network runs

Python dependencies: `grpcio`, `protobuf`, `p4runtime`.

## Install

```bash
pip install -e .
```

## Layout

```text
p4nest/
├── cli/            command line parser, dispatch and commands
├── contracts/      stable protocols, DTOs and contract errors
├── kernel/         plugin registry, capabilities and experiment lifecycle
├── model/          topology, plan, groups, tables, run.json and errors
├── build/          build orchestration over the Compiler port
├── flows/          flows.json model, persistence and apply logic
├── control/        runtime control server / client and journal
├── traffic/        packet construction, parsing and capture orchestration
├── plugins/
│   ├── mininet_bmv2/   Mininet + BMv2 environment (compiler, dataplane,
│   │                   controlplane, probe, entries, codec, match, p4info)
│   └── fake/           dependency-free environment for tests
├── shell/
│   └── lab.py      Lab facade over the kernel
└── migrate/        legacy runtime.json → flows.json migration tool
```

Core packages do not import Mininet, gRPC or P4Runtime. Those live behind the
environment plugin. `import p4nest` is intentionally lightweight.

## Migration from 0.12

`0.13` removes the compatibility shims. Use the new import paths:

| Removed | Replacement |
|---|---|
| `p4nest.session.Lab` | `p4nest.shell.lab.Lab` |
| `p4nest.topology` | `p4nest.model.topology` |
| `p4nest.plan` | `p4nest.model.plan` |
| `p4nest.paths` | `p4nest.model.paths` |
| `p4nest.manifest` | `p4nest.model.manifest` |
| `p4nest.group` | `p4nest.model.groups` |
| `p4nest.errors` | `p4nest.model.errors` |
| `p4nest.network` | `p4nest.plugins.mininet_bmv2` |
| `p4nest.p4rt` | `p4nest.model.table` / plugin `entries.py` |
| `p4nest.build.compiler` | `p4nest.plugins.mininet_bmv2.compiler` |

The `Lab` API and CLI commands are unchanged; only the internal import paths
moved.

## CLI

```bash
p4nest validate --topo <topology.json>
p4nest plugins list
p4nest plugins show fake
p4nest doctor
p4nest build --topo <topology.json> --workdir <dir>
p4nest build --topo <topology.json> --plugin mininet-bmv2 \
  --plugin-opt p4c=/opt/p4c
p4nest run   --topo <topology.json> --workdir <dir> --flows <flows.json>
p4nest run   --topo <topology.json> --workdir <dir> --flows <flows.json> --control
p4nest run   --topo <topology.json> --plugin mininet-bmv2 \
  --plugin-opt grpc_base=60001
p4nest switch list --run <run.json>
p4nest switch read --run <run.json> --switch <name>
p4nest switch insert --run <run.json> --switch <name> --entry <entry.json>
```

`--plugin` selects the environment plugin; `--plugin-opt KEY=VALUE` passes an
option through to that plugin (values are parsed as JSON when possible).
`--p4c`, `--bmv2-exe`, `--grpc-base`, `--thrift-base` and `--device-id-base`
remain as deprecated aliases and emit a deprecation warning when used.

`--control` starts the runtime control service while the interactive Mininet CLI is
running, so `switch` commands can connect from another terminal. The service is
stopped when `run` exits; for a long-lived lab, keep a `Lab.up()` process alive from
the Python API.

## Library

```python
from p4nest import Lab

lab = Lab.from_topology(
    "topology.json",
    workdir=".",
    flows="flows.json",
)
try:
    lab.up()
    print(lab.read_flows())
finally:
    lab.stop()
```

`Lab.up()` builds, starts, connects, installs pipelines, applies flows, starts
the runtime control server, and keeps the network running. `Lab.run()` remains
one-shot and does not start the runtime control server.

## License

Apache-2.0.
