"""mininet-bmv2 外部命令构造测试。"""

from __future__ import annotations

from pathlib import Path

from p4nest.plugins.mininet_bmv2.commands import (
    CommandBuilder,
    InjectCommand,
    MnexecCommand,
    TcpdumpCommand,
)


def test_command_builder_keeps_argument_order() -> None:
    command = (
        CommandBuilder("tcpdump")
        .option("-i", "eth0")
        .flag("-U")
        .positional("ip")
        .extend(("and", "udp"))
        .build()
    )

    assert command == ["tcpdump", "-i", "eth0", "-U", "ip", "and", "udp"]


def test_tcpdump_command_builds_minimal_argv() -> None:
    command = TcpdumpCommand(
        interface="eth0",
        count=2,
        output=Path("/tmp/capture.pcap"),
    ).build()

    assert command == [
        "tcpdump",
        "-i",
        "eth0",
        "-c",
        "2",
        "-U",
        "-Q",
        "in",
        "-w",
        "/tmp/capture.pcap",
    ]


def test_tcpdump_command_appends_snaplen_and_filter() -> None:
    command = TcpdumpCommand(
        interface="eth0",
        count=1,
        output=Path("/tmp/capture.pcap"),
        snaplen=96,
        expression="ip and udp",
        direction="out",
    ).build()

    assert command == [
        "tcpdump",
        "-i",
        "eth0",
        "-c",
        "1",
        "-U",
        "-Q",
        "out",
        "-w",
        "/tmp/capture.pcap",
        "-s",
        "96",
        "ip and udp",
    ]


def test_mnexec_and_inject_commands_prefix_the_namespace() -> None:
    inner = ["tcpdump", "-i", "eth0"]
    mnexec = MnexecCommand("/usr/bin/mnexec", 101, tuple(inner)).build()

    assert mnexec == ["/usr/bin/mnexec", "-a", "101", *inner]

    inject = InjectCommand(
        mnexec="/usr/bin/mnexec",
        python="/usr/bin/python3",
        module="p4nest.plugins.mininet_bmv2.probe",
        pid=101,
        interface="eth0",
        packet_file=Path("/tmp/packet.bin"),
    ).build()

    assert inject == [
        "/usr/bin/mnexec",
        "-a",
        "101",
        "/usr/bin/python3",
        "-m",
        "p4nest.plugins.mininet_bmv2.probe",
        "eth0",
        "/tmp/packet.bin",
    ]
