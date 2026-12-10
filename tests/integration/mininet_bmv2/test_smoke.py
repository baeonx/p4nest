"""真实 Mininet + BMv2 冒烟：转发、流表回读与抓包。

依赖 root、Mininet、BMv2、p4c 与 tc；环境不满足时自动跳过。
普通单元测试不运行本文件，可用 ``pytest -m smoke`` 单独执行。
"""

from __future__ import annotations

import importlib.util
import ipaddress
import json
import os
import shutil
from pathlib import Path

import pytest

from p4nest.contracts.probe import ProbeContext
from p4nest.model.runtime import HostRuntime
from p4nest.plugins.mininet_bmv2 import MininetBmv2Plugin
from p4nest.shell.lab import Lab
from p4nest.traffic.packet import PacketBuilder
from p4nest.traffic.parser import PacketParser
from p4nest.traffic.service import TrafficService

FIXTURES = Path(__file__).parent / "data"
P4_SOURCE = FIXTURES / "smoke.p4"
REQUIRED_COMMANDS = (
    "p4c-bm2-ss",
    "simple_switch_grpc",
    "tcpdump",
    "mnexec",
    "tc",
)


def _environment_ready() -> bool:
    """返回当前环境是否满足真实冒烟的前置条件。"""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return False
    if importlib.util.find_spec("mininet") is None:
        return False
    return all(shutil.which(command) for command in REQUIRED_COMMANDS)


pytestmark = [
    pytest.mark.smoke,
    pytest.mark.skipif(
        not _environment_ready(),
        reason="requires root, Mininet, BMv2, p4c, tcpdump, mnexec and tc",
    ),
]


def _write_experiment(workdir: Path) -> tuple[Path, Path]:
    """写入拓扑与 flows，返回两者路径。"""
    topology = {
        "name": "smoke",
        "hosts": {
            "h1": {
                "ip": "10.0.0.1/24",
                "mac": "00:00:00:00:00:01",
                "commands": [
                    (
                        "ip neigh replace 10.0.0.2 "
                        "lladdr 00:00:00:00:00:02 dev eth0"
                    )
                ],
            },
            "h2": {
                "ip": "10.0.0.2/24",
                "mac": "00:00:00:00:00:02",
                "commands": [
                    (
                        "ip neigh replace 10.0.0.1 "
                        "lladdr 00:00:00:00:00:01 dev eth0"
                    )
                ],
            },
        },
        "switches": {
            "s1": {"switch_type": "bmv2", "p4_source": str(P4_SOURCE)}
        },
        "links": [["h1", "s1-p1"], ["h2", "s1-p2"]],
    }
    flows = {
        "s1": [
            {
                "table": "MyIngress.ipv4_lpm",
                "match": {"hdr.ipv4.dstAddr": "10.0.0.1/32"},
                "action": "MyIngress.forward",
                "params": {"port": 1},
            },
            {
                "table": "MyIngress.ipv4_lpm",
                "match": {"hdr.ipv4.dstAddr": "10.0.0.2/32"},
                "action": "MyIngress.forward",
                "params": {"port": 2},
            },
        ]
    }
    topology_path = workdir / "topology.json"
    flows_path = workdir / "flows.json"
    topology_path.write_text(
        json.dumps(topology, indent=2), encoding="utf-8"
    )
    flows_path.write_text(json.dumps(flows, indent=2), encoding="utf-8")
    return topology_path, flows_path


def _probe_context(workdir: Path, network: object) -> ProbeContext:
    """从运行中的网络构造探针上下文。"""
    hosts = {
        name: HostRuntime(
            name=name,
            pid=host.pid,
            interface=host.defaultIntf().name,
        )
        for name, host in network.hosts.items()
    }
    return ProbeContext(
        run_dir=workdir,
        log_dir=workdir / "logs",
        pcap_dir=workdir / "pcaps",
        hosts=hosts,
        options={},
    )


def test_mininet_bmv2_smoke_forwards_applies_and_captures(tmp_path: Path) -> None:
    """验证单交换机 IPv4 转发、流表回读与主机侧抓包。"""
    topology_path, flows_path = _write_experiment(tmp_path)
    lab = Lab.from_topology(
        topology_path,
        workdir=tmp_path,
        flows=flows_path,
        plugin="mininet-bmv2",
        build="auto",
        quiet=True,
    )
    try:
        lab.up()
        network = lab.network
        assert network is not None
        assert network.state == "STARTED"

        ping = network.hosts["h1"].cmd("ping -c 3 -W 2 10.0.0.2")
        assert " 0% packet loss" in ping, ping

        entries = lab.read_flows()["s1"]
        by_destination = {
            str(ipaddress.ip_address(entry.match["hdr.ipv4.dstAddr"][0])): (
                entry.match["hdr.ipv4.dstAddr"][1],
                entry.params["port"],
            )
            for entry in entries
        }
        assert by_destination == {
            "10.0.0.1": (32, 1),
            "10.0.0.2": (32, 2),
        }

        context = _probe_context(tmp_path, network)
        service = TrafficService(MininetBmv2Plugin().probe(), context)
        packet = (
            PacketBuilder()
            .ethernet(src="00:00:00:00:00:01", dst="00:00:00:00:00:02")
            .ipv4(src="10.0.0.1", dst="10.0.0.2", protocol=17)
            .udp(sport=12345, dport=54321)
            .payload(b"p4nest-smoke")
            .build()
        )
        result = service.send_from_host_and_capture(
            "h1",
            packet,
            "h2",
            PacketParser().ethernet().ipv4().udp().payload(),
            filter="udp",
            timeout=5.0,
        )
        assert result.ok
        assert result.received_count == 1
        assert result.pcap_path is not None
        assert result.pcap_path.is_file()

        captured = result.packets[0]
        assert captured.ipv4["src"] == "10.0.0.1"
        assert captured.ipv4["dst"] == "10.0.0.2"
        assert captured.udp["dport"] == 54321
        assert b"p4nest-smoke" in captured.payload
    finally:
        lab.stop()
