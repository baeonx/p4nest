"""CLI 子命令实现。

Responsibilities:
    - 每个模块负责一组命令的参数到执行映射与输出。
    - 共享解析与渲染由 ``cli.common``/``cli.render`` 提供。

Boundaries:
    - 不构造 argparse parser；由 ``cli.parser`` 负责。
"""
