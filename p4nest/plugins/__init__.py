"""环境插件包。

Responsibilities:
    - 每个子包实现一种完整环境（数据面 + 控制面 + 编译器 + 探针）。
    - 插件只依赖 ``contracts`` 与 ``model``。

Boundaries:
    - 不在这里急切导入具体插件；由注册表按需加载。
"""

from __future__ import annotations
