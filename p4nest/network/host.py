from __future__ import annotations

import logging
import shutil

from mininet.node import Host

logger = logging.getLogger("p4nest.network")


class P4Host(Host):
    def config(self, **params):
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
        intf = self.defaultIntf()
        print("**********")
        print(self.name)
        if intf is None:
            print("default interface: <none>")
        else:
            print(
                "default interface: %s\t%s\t%s"
                % (intf.name, intf.IP(), intf.MAC())
            )
        print("**********")
