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
from .manifest import ProgramManifest, ProgramRecord
from .paths import PathResolver
from .plan import PlanBuilder, ProgramPlan, SwitchPlan, TopologyPlan
from .topology import (
    Endpoint,
    HostSpec,
    LinkSpec,
    SwitchSpec,
    Topology,
)

__version__ = "0.12.0"

__all__ = [
    "P4NestError",
    "PathResolutionError",
    "PlanError",
    "TopologyError",
    "BuildError",
    "ControlPlaneError",
    "FlowError",
    "NetworkError",
    "PrerequisiteError",
    "TrafficError",
    "PathResolver",
    "PlanBuilder",
    "ProgramManifest",
    "ProgramPlan",
    "ProgramRecord",
    "SwitchPlan",
    "TopologyPlan",
    "Endpoint",
    "HostSpec",
    "LinkSpec",
    "SwitchSpec",
    "Topology",
    "Lab",
    "SwitchCollection",
    "SwitchGroup",
    "P4Host",
    "Bmv2Switch",
    "MininetNetwork",
    "build_network",
]


def __getattr__(name: str):
    if name == "Lab":
        from .session import Lab

        return Lab
    if name in ("SwitchCollection", "SwitchGroup"):
        from .model.groups import SwitchCollection, SwitchGroup

        return {"SwitchCollection": SwitchCollection, "SwitchGroup": SwitchGroup}[name]
    if name in ("P4Host", "Bmv2Switch", "MininetNetwork", "build_network"):
        from . import network

        return getattr(network, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
