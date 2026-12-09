"""C19 迁移支持：把旧 ``runtime.json`` 转成 ``flows.json``。

Responsibilities:
    - 读取拓扑引用的旧 runtime 文件并转换成 ``flows.json`` 记录。
    - 记录未能迁移的引用与字段，生成可读的迁移报告。

Boundaries:
    - 只依赖 ``model`` 与 ``flows``；不导入插件、内核或网络后端。
    - 不启动实验，也不向交换机写入表项。

Thread safety:
    - 只做本地文件读写，不共享可变状态。
"""

from .report import MigrationReport
from .service import migrate_runtime

__all__ = ["MigrationReport", "migrate_runtime"]
