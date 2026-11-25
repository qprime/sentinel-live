from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from importlib.resources import files
from math import isfinite

from sentinel_live.shop import Point


class PositionFrame(StrEnum):
    MACHINE = "machine"
    WORK = "work"


@dataclass(frozen=True)
class CommandArguments:
    axis: str | None = None
    distance_mm: float | None = None
    work_xy: Point | None = None
    restore: bool = False

    def sender_arguments(self) -> tuple[str, ...]:
        if self.work_xy is not None:
            xy = (f"--x={self.work_xy.x_mm}", f"--y={self.work_xy.y_mm}")
            return (*xy, "--restore") if self.restore else xy
        if self.axis is None:
            return ()
        if self.distance_mm is None:
            return (self.axis,)
        return (self.axis, str(self.distance_mm))


@dataclass(frozen=True)
class MachineCommand:
    name: str
    allowed_from: tuple[str, ...]
    expected_state: str
    requires_machine_reference: bool
    axes: tuple[str, ...] = ()
    requires_distance: bool = False
    keep_connection: bool = False
    requires_verified_jog_envelope: bool = False
    result_position: PositionFrame | None = None
    accepts_work_xy: bool = False

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", self.name):
            raise ValueError(f"Command name is not a valid Sender verb: {self.name!r}")
        if not self.expected_state.strip() or not self.allowed_from:
            raise ValueError("Command name, expected state, and allowed states are required")
        if any(not state.strip() for state in self.allowed_from):
            raise ValueError(f"Command {self.name} has an empty allowed state")
        if len(set(self.allowed_from)) != len(self.allowed_from):
            raise ValueError(f"Command {self.name} has duplicate allowed states")

        if any(axis not in ("x", "y", "z", "all") for axis in self.axes) or len(
            set(self.axes)
        ) != len(self.axes):
            raise ValueError(f"Command {self.name} has invalid or duplicate axes")
        if self.requires_distance and not self.axes:
            raise ValueError(f"Command {self.name} requires a distance without an axis")

    def validate_arguments(self, arguments: CommandArguments) -> None:
        if self.axes and arguments.axis not in self.axes:
            raise ValueError(f"{self.name} requires --axis {'|'.join(self.axes)}")
        if not self.axes and arguments.axis is not None:
            raise ValueError(f"{self.name} does not accept --axis")
        if self.accepts_work_xy:
            if arguments.restore and arguments.work_xy is None:
                raise ValueError("Restoring the offset requires an expected XY origin")
        elif arguments.work_xy is not None or arguments.restore:
            raise ValueError(f"{self.name} does not accept an XY origin")
        distance = arguments.distance_mm
        if self.requires_distance:
            if distance is None or not isfinite(distance) or distance == 0:
                raise ValueError(f"{self.name} requires a finite, nonzero --distance-mm")
        elif distance is not None:
            raise ValueError(f"{self.name} does not accept --distance-mm")


@dataclass(frozen=True)
class CommandList:
    commands: tuple[MachineCommand, ...]

    def __post_init__(self) -> None:
        if not self.commands:
            raise ValueError("The command list is empty")
        if len({command.name for command in self.commands}) != len(self.commands):
            raise ValueError("The command list contains duplicate names")

    def find(self, name: str) -> MachineCommand | None:
        return next((command for command in self.commands if command.name == name), None)


def parse_commands(source: str) -> CommandList:
    document = tomllib.loads(source)
    records: object = document.get("command")
    if not isinstance(records, list):
        raise ValueError("Expected a list of machine commands")

    commands = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Expected a command record")
        name = record.get("name")
        allowed = record.get("allowed_from")
        expected = record.get("expected_state")
        reference = record.get("requires_machine_reference")
        axes = record.get("axes", [])
        distance = record.get("requires_distance", False)
        keep_connection = record.get("keep_connection", False)
        envelope = record.get("requires_verified_jog_envelope", False)
        position = record.get("result_position")
        work_xy = record.get("accepts_work_xy", False)
        if (
            not isinstance(name, str)
            or not isinstance(allowed, list)
            or any(not isinstance(state, str) for state in allowed)
            or not isinstance(expected, str)
            or not isinstance(reference, bool)
            or not isinstance(axes, list)
            or any(not isinstance(axis, str) for axis in axes)
            or not isinstance(distance, bool)
            or not isinstance(keep_connection, bool)
            or not isinstance(envelope, bool)
            or not isinstance(work_xy, bool)
            or (position is not None and not isinstance(position, str))
        ):
            raise ValueError(f"Invalid command record: {name!r}")
        commands.append(
            MachineCommand(
                name,
                tuple(allowed),
                expected,
                reference,
                axes=tuple(axes),
                requires_distance=distance,
                keep_connection=keep_connection,
                requires_verified_jog_envelope=envelope,
                result_position=PositionFrame(position) if position is not None else None,
                accepts_work_xy=work_xy,
            )
        )
    return CommandList(tuple(commands))


@cache
def load_commands() -> CommandList:
    return parse_commands(files("sentinel_live").joinpath("commands.toml").read_text("utf-8"))
