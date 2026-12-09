"""``build`` / ``run`` / ``validate`` / ``migrate-runtime`` 命令。"""

from __future__ import annotations

import argparse

from ...model.topology import Topology
from ...shell.lab import Lab
from ..common import parse_plugin_options
from ..render import print_reads


def validate(args: argparse.Namespace) -> int:
    """校验拓扑并打印摘要。"""
    topology = Topology.from_file(
        args.topo, workdir=args.workdir, name=args.name
    )
    topology.validate()
    print(
        f"topology: {topology.name} hosts={len(topology.hosts)} "
        f"switches={len(topology.switches)} links={len(topology.links)}"
    )
    return 0


def migrate(args: argparse.Namespace) -> int:
    """把旧 runtime.json 转成 flows.json。"""
    from ...migrate import migrate_runtime

    report = migrate_runtime(
        args.topo,
        workdir=args.workdir,
        output=args.output,
        force=args.force,
    )
    print(report.summary())
    return 0


def build(args: argparse.Namespace) -> int:
    """构建一次实验的 P4 产物。"""
    report = _lab_from_args(args).build(force=args.force)
    print(report.summary())
    return 0


def run(args: argparse.Namespace) -> int:
    """构建、启动并按需进入交互式 CLI。"""
    lab = _lab_from_args(args)
    result = lab.run(
        cli=not args.no_cli and not args.read_only,
        read_only=args.read_only,
        force=args.force,
        control=getattr(args, "control", False),
    )
    if args.read_only:
        print_reads(result)
    return 0


def _lab_from_args(args: argparse.Namespace) -> Lab:
    """把 CLI 参数映射成 ``Lab`` 配置。"""
    return Lab.from_topology(
        args.topo,
        workdir=args.workdir,
        name=args.name,
        plugin=getattr(args, "plugin", None),
        plugin_options=parse_plugin_options(
            getattr(args, "plugin_opt", None)
        ),
        program=getattr(args, "program", None),
        p4info=getattr(args, "p4info", None),
        p4_source=args.p4_source,
        flows=getattr(args, "flows", None),
        build=args.build,
        build_dir=args.build_dir,
        allow_external_outputs=args.allow_external_outputs,
        p4c=args.p4c,
        p4c_args=args.p4c_arg or (),
        bmv2_exe=getattr(args, "bmv2_exe", None),
        grpc_base=getattr(args, "grpc_base", None),
        thrift_base=getattr(args, "thrift_base", None),
        device_id_base=getattr(args, "device_id_base", None),
        log_dir=getattr(args, "log_dir", None),
        pcap_dir=getattr(args, "pcap_dir", None),
        quiet=getattr(args, "quiet", False),
    )


__all__ = ["build", "migrate", "run", "validate"]
