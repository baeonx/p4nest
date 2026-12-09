"""P4 主机：重命名默认接口并关闭网卡 offload。

Responsibilities:
    - 把 Mininet 默认接口统一命名为 ``eth0``。
    - 在可用时用 ``ethtool`` 关闭 rx/tx/sg offload，并禁用 IPv6。

Boundaries:
    - 不构造报文、不抓包；这些属于探针或流量核心。

Thread safety:
    - 每个主机实例只在 Mininet 启动阶段配置一次。
"""

from __future__ import annotations

import logging
import shutil

from mininet.node import Host

logger = logging.getLogger("p4nest.plugins.mininet_bmv2")


class P4Host(Host):
    """P4 主机：统一接口名并关闭 offload。"""
    def config(self, **params):
        """配置接口名、offload 与 IPv6。"""
        result = super().config(**params)

        intf = self.defaultIntf()
        if intf is not None and intf.name != "eth0":
            intf.rename("eth0")

        ethtool = shutil.which("ethtool")
        if ethtool:
            for offload in ("rx", "tx", "sg"):
                self.cmd(f"{ethtool} --offload eth0 {offload} off")
        else:
            logger.debug(
                "P4Host %s: ethtool not found; skipping offload settings", self.name
            )

        for key in (
            "net.ipv6.conf.all.disable_ipv6",
            "net.ipv6.conf.default.disable_ipv6",
            "net.ipv6.conf.lo.disable_ipv6",
        ):
            self.cmd(f"sysctl -w {key}=1")

        return result

    def describe(self) -> None:
        """打印主机接口信息。"""
        intf = self.defaultIntf()
        print("**********")
        print(self.name)
        if intf is None:
            print("default interface: <none>")
        else:
            print(
                f"default interface: {intf.name}\t{intf.IP()}\t{intf.MAC()}"
            )
        print("**********")
