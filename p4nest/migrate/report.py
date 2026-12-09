"""迁移报告值对象。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class MigrationReport:
    """一次 ``runtime.json`` → ``flows.json`` 迁移的结果。

    Attributes:
        output: 写入的 ``flows.json`` 绝对路径。
        entries: 实际迁移的表项总数。
        switches: 至少迁移了一条表项的交换机名，按拓扑遍历顺序。
        references: runtime 中仅记录、不迁移的引用，例如 ``target``。
        warnings: 未迁移字段的警告，例如多播组和 clone session。
    """

    output: Path
    entries: int
    switches: tuple[str, ...]
    references: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def summary(self) -> str:
        """把报告渲染成 CLI 可读的多行文本。

        Returns:
            包含输出路径、交换机/表项计数以及引用和警告的文本。
        """
        lines = [
            f"flows: {self.output}",
            f"switches: {len(self.switches)} entries: {self.entries}",
        ]
        lines.extend(f"reference: {line}" for line in self.references)
        lines.extend(f"warning: {line}" for line in self.warnings)
        return "\n".join(lines)
