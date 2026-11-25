from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from functools import cache
from importlib.resources import files


@dataclass(frozen=True)
class MachineCommand:
    name: str
    allowed_from: tuple[str, ...]
    expected_state: str
    requires_machine_reference: bool

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", self.name):
            raise ValueError(f"Command name is not a valid Sender verb: {self.name!r}")
        if not self.expected_state.strip() or not self.allowed_from:
            raise ValueError("Command name, expected state, and allowed states are required")
        if any(not state.strip() for state in self.allowed_from):
            raise ValueError(f"Command {self.name} has an empty allowed state")
        if len(set(self.allowed_from)) != len(self.allowed_from):
            raise ValueError(f"Command {self.name} has duplicate allowed states")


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
        if (
            not isinstance(name, str)
            or not isinstance(allowed, list)
            or any(not isinstance(state, str) for state in allowed)
            or not isinstance(expected, str)
            or not isinstance(reference, bool)
        ):
            raise ValueError(f"Invalid command record: {name!r}")
        commands.append(MachineCommand(name, tuple(allowed), expected, reference))
    return CommandList(tuple(commands))


@cache
def load_commands() -> CommandList:
    return parse_commands(files("sentinel_live").joinpath("commands.toml").read_text("utf-8"))
