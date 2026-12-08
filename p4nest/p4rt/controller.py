"""兼容层：``Bmv2Controller`` 已移到 mininet-bmv2 插件。

Responsibilities:
    - 保留 ``from p4nest.p4rt.controller import ...`` 旧路径。
    - 不复制实现；直接 re-export 插件实现。

Boundaries:
    - 新代码应直接从插件导入；本模块只用于迁移期兼容。

Thread safety:
    - 仅 re-export，无可变状态。
"""

from __future__ import annotations

from ..plugins.mininet_bmv2.controller import Bmv2Controller, SwitchController

__all__ = ["Bmv2Controller", "SwitchController"]
