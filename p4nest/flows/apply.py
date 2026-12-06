from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from p4.v1 import p4runtime_pb2

from ..errors import ControlPlaneError, FlowError
from .config import FlowConfig

_UPDATES = {
    "insert": p4runtime_pb2.Update.INSERT,
    "modify": p4runtime_pb2.Update.MODIFY,
    "delete": p4runtime_pb2.Update.DELETE,
}


def apply_flows(
    controllers: Mapping[str, Any],
    flows: FlowConfig | Path,
) -> None:
    config = flows if isinstance(flows, FlowConfig) else FlowConfig.from_file(Path(flows))
    unknown = set(config.entries) | set(config.members) | set(config.groups)
    unknown = unknown.difference(controllers)
    if unknown:
        raise FlowError(f"flows reference unknown switches: {sorted(unknown)}")
    config.validate()

    for switch in sorted(set(config.members) | set(config.groups) | set(config.entries)):
        controller = controllers[switch]
        for member in config.members_for_switch(switch):
            try:
                controller.write_action_profile_member(
                    member, p4runtime_pb2.Update.INSERT
                )
            except ControlPlaneError as exc:
                raise ControlPlaneError(f"switch {switch}: {exc}") from exc
        for group in config.groups_for_switch(switch):
            try:
                controller.write_action_profile_group(
                    group, p4runtime_pb2.Update.INSERT
                )
            except ControlPlaneError as exc:
                raise ControlPlaneError(f"switch {switch}: {exc}") from exc
        prepared: list[tuple[Any, bool]] = []
        for entry in config.for_switch(switch):
            try:
                message = controller._prepare_entry(entry)
            except ControlPlaneError as exc:
                raise ControlPlaneError(f"switch {switch}: {exc}") from exc
            prepared.append((message, entry.default_action))
        for message, default_action in prepared:
            update = _UPDATES["modify" if default_action else "insert"]
            controller._write_prepared(message, update)
