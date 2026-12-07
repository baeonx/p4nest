"""内核、核心服务与插件共享的稳定领域模型。

Responsibilities:
    - 持有核心与插件交换的值对象。

Boundaries:
    - 本包必须保持不依赖后端（Mininet、gRPC、P4Runtime）。
      后端知识属于插件。

Thread safety:
    - 除非模块另有说明，模型都是不可变值。
"""

from __future__ import annotations
