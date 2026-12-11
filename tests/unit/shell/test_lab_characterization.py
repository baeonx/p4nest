"""M0 characterization tests for the Lab facade.

The microkernel refactor turns Lab into a thin facade over a plugin. These
tests pin the facade's current option handling and guard errors so the
refactor can be verified against them.
"""

from __future__ import annotations

import pytest

from p4nest.model.errors import BuildError, PlanError
from p4nest.model.topology import HostSpec, SwitchSpec, Topology
from p4nest.shell.lab import Lab


def make_lab(tmp_path, **options) -> Lab:
    topology = Topology(
        name="t",
        hosts={"h1": HostSpec(name="h1", ip="10.0.0.1/24")},
        switches={"s1": SwitchSpec(name="s1")},
        links=(),
        source=tmp_path / "topology.json",
        workdir=tmp_path,
    )
    return Lab(topology, **options)


def test_lab_uses_plugin_backend_defaults(tmp_path):
    lab = make_lab(tmp_path)

    assert lab.plugin_options == {
        "p4c": "p4c-bm2-ss",
        "p4c_args": (),
        "bmv2_exe": "simple_switch_grpc",
        "grpc_base": 50051,
        "thrift_base": 9090,
        "device_id_base": 0,
        "cpu_port": None,
        "priority_queues": None,
    }


def test_lab_keeps_backend_options_from_plugin_options(tmp_path):
    lab = make_lab(
        tmp_path,
        build="never",
        plugin_options={
            "bmv2_exe": "/opt/bmv2/simple_switch_grpc",
            "grpc_base": 50061,
            "thrift_base": 9091,
            "device_id_base": 7,
            "p4c_args": ["--target", "bmv2"],
        },
        quiet=True,
    )

    assert lab.build_mode == "never"
    assert lab.plugin_options["bmv2_exe"] == "/opt/bmv2/simple_switch_grpc"
    assert lab.plugin_options["grpc_base"] == 50061
    assert lab.plugin_options["thrift_base"] == 9091
    assert lab.plugin_options["device_id_base"] == 7
    assert lab.plugin_options["p4c_args"] == ("--target", "bmv2")
    assert lab.quiet is True


def test_lab_rejects_unknown_build_mode(tmp_path):
    with pytest.raises(BuildError, match="invalid build mode"):
        make_lab(tmp_path, build="sometimes")


def test_plan_is_unavailable_before_build(tmp_path):
    lab = make_lab(tmp_path)

    with pytest.raises(PlanError, match="Lab.build\\(\\) must be called"):
        _ = lab.plan


def test_create_group_rejects_empty_name(tmp_path):
    lab = make_lab(tmp_path)

    with pytest.raises(PlanError, match="group name must not be empty"):
        lab.create_group("  ")


def test_create_group_rejects_duplicate_name(tmp_path):
    lab = make_lab(tmp_path)
    lab.create_group("edge")

    with pytest.raises(PlanError, match="group already exists: edge"):
        lab.create_group("edge")


def test_controllers_mapping_is_read_only(tmp_path):
    lab = make_lab(tmp_path)
    controllers = lab.controllers

    with pytest.raises(TypeError):
        controllers["s1"] = object()
