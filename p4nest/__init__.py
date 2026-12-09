from .model.errors import (
    BuildError,
    ControlPlaneError,
    FlowError,
    NetworkError,
    P4NestError,
    PathResolutionError,
    PlanError,
    PrerequisiteError,
    TopologyError,
    TrafficError,
)
from .model.manifest import ProgramManifest, ProgramRecord
from .model.paths import PathResolver
from .model.plan import PlanBuilder, ProgramPlan, SwitchPlan, TopologyPlan
from .model.topology import (
    Endpoint,
    HostSpec,
    LinkSpec,
    SwitchSpec,
    Topology,
)

__version__ = "0.13.0"

__all__ = [
    "BuildError",
    "ControlPlaneError",
    "Endpoint",
    "FlowError",
    "HostSpec",
    "Lab",
    "LinkSpec",
    "NetworkError",
    "P4NestError",
    "PathResolutionError",
    "PathResolver",
    "PlanBuilder",
    "PlanError",
    "PrerequisiteError",
    "ProgramManifest",
    "ProgramPlan",
    "ProgramRecord",
    "SwitchCollection",
    "SwitchGroup",
    "SwitchPlan",
    "SwitchSpec",
    "Topology",
    "TopologyError",
    "TopologyPlan",
    "TrafficError",
]


def __getattr__(name: str):
    if name == "Lab":
        from .shell.lab import Lab

        return Lab
    if name in ("SwitchCollection", "SwitchGroup"):
        from .model.groups import SwitchCollection, SwitchGroup

        return {"SwitchCollection": SwitchCollection, "SwitchGroup": SwitchGroup}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
