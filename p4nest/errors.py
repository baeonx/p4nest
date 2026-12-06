class P4NestError(Exception):
    """Base class for all p4nest errors."""


class TopologyError(P4NestError):
    """Raised when a topology document is malformed or inconsistent."""


class PathResolutionError(P4NestError):
    """Raised when a referenced file cannot be located."""


class PlanError(P4NestError):
    """Raised when switch runtime parameters cannot be planned safely."""


class BuildError(P4NestError):
    """Raised when P4 compilation or artifact handling fails."""


class NetworkError(P4NestError):
    """Raised when Mininet or BMv2 lifecycle operations fail."""


class PrerequisiteError(P4NestError):
    """Raised when the runtime environment is not usable."""


class FlowError(P4NestError):
    """Raised when flows.json is malformed or inconsistent."""


class ControlPlaneError(P4NestError):
    """Raised when P4Runtime control-plane operations fail."""


class TrafficError(P4NestError):
    """Raised when test packet construction or capture fails."""
