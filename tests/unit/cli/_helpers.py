"""CLI 单元测试共享数据与假对象。"""

from __future__ import annotations

import json
from pathlib import Path


def minimal_payload() -> dict[str, object]:
    """返回一份最小可校验拓扑。"""
    return {
        "name": "t",
        "hosts": {"h1": {"ip": "10.0.0.1/24"}},
        "switches": {"s1": {}},
        "links": [["h1", "s1-p1"]],
    }


def write_topology(tmp_path: Path, payload: object) -> Path:
    """把拓扑写入临时目录并返回路径。"""
    path = tmp_path / "topology.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def write_run_json(tmp_path: Path) -> Path:
    """写入一份最小 run.json，供 switch list 测试使用。"""
    path = tmp_path / "run.json"
    path.write_text(
        json.dumps(
            {
                "status": "started",
                "control_socket": "/tmp/control.sock",
                "flows_path": "/tmp/flows.json",
                "switches": {
                    "s1": {
                        "grpc_port": 50051,
                        "device_id": 0,
                        "p4info_path": "/tmp/s1.p4info.txtpb",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    return path


class FakeReport:
    """最小构建报告。"""

    def summary(self) -> str:
        return "fake report"


class FakeLab:
    """只实现 CLI 测试用到的 Lab 方法。"""

    def build(self, *, force: bool = False):
        return FakeReport()

    def run(self, **kwargs):
        return None
