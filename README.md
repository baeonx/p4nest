# p4nest

P4 Network Emulation & Switch Toolkit.

Declarative topology in, running BMv2 lab out: compile P4, start Mininet and
`simple_switch_grpc`, install the P4Runtime pipeline, apply flows, and control
tables at runtime through one CLI or Python API.

## Status

Early development. The current code targets BMv2 + Mininet only. Tofino and
other backends are planned behind the same topology, flow, and control
interfaces.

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
p4nest/p4rt/      P4Runtime adapter
p4nest/flows/     flows.json model and persistence
p4nest/control/   runtime control server / client
p4nest/network/   Mininet and BMv2 lifecycle
p4nest/traffic/   test packet construction and capture
```

Top-level modules:

```text
topology.py   topology parsing and validation
build.py      P4 compilation
plan.py       execution plan
session.py    Lab lifecycle
cli.py        command line entry point
```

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
