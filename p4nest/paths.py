from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .model.errors import PathResolutionError

PathLike = str | Path


@dataclass(frozen=True)
class PathResolver:
    """Resolve relative paths against a working directory, then the topology directory."""

    workdir: Path
    topo_dir: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "workdir", Path(self.workdir).expanduser().resolve())
        object.__setattr__(self, "topo_dir", Path(self.topo_dir).expanduser().resolve())

    def candidates(self, raw: PathLike) -> list[Path]:
        path = Path(raw).expanduser()
        if path.is_absolute():
            return [path]

        result: list[Path] = []
        for base in (self.workdir, self.topo_dir):
            candidate = base / path
            if candidate not in result:
                result.append(candidate)
        return result

    def resolve(self, raw: PathLike, *, must_exist: bool = False) -> Path:
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            raise PathResolutionError("path must not be empty")

        candidates = self.candidates(raw)
        for candidate in candidates:
            if candidate.exists():
                return candidate.resolve()

        if must_exist:
            attempted = "\n".join(f"  - {candidate}" for candidate in candidates)
            raise PathResolutionError(
                f"cannot resolve path {str(raw)!r}; tried:\n{attempted}"
            )

        return candidates[0].resolve()

    def try_resolve(self, raw: PathLike) -> Path | None:
        try:
            return self.resolve(raw, must_exist=True)
        except PathResolutionError:
            return None

    def describe(self) -> str:
        return f"workdir={self.workdir}, topo_dir={self.topo_dir}"
