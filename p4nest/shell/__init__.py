"""外壳层：用户门面与命令行入口。

Responsibilities:
    - 把用户参数翻译成内核配置，并选择环境插件。
    - 保持现有 ``Lab`` 与 CLI 行为。

Boundaries:
    - 不实现具体后端；后端位于 :mod:`p4nest.plugins`。
    - 不定义契约；契约位于 :mod:`p4nest.contracts`。
"""

from __future__ import annotations
