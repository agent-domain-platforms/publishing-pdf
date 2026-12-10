"""JSON command-line entry point."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys

from . import __version__
from .engine import DomainError, Engine, capabilities, error_result
from .store import Store, StoreError

REQUEST_LIMIT = 48 * 1024 * 1024


class JsonParser(argparse.ArgumentParser):
    def error(self, message):
        raise DomainError("INVALID_ARGUMENTS", message)


def parser():
    cli = JsonParser(prog="adp-publishing", description="Composable fixed-card publishing operations.")
    cli.add_argument("--state", type=Path, help="local document workspace")
    cli.add_argument("--version", action="version", version=json.dumps({"version": __version__}))
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("capabilities", help="print the machine-readable capability contract")
    for name in ("init", "inspect", "patch", "swap-slots", "validate", "commit", "status", "export"):
        command = commands.add_parser(name)
        command.add_argument("--request", metavar="FILE", help="JSON request file or - for stdin")
        if name == "init":
            command.add_argument("--example", action="store_true", help="use the included synthetic document")
    return cli


def pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError(f"Non-finite JSON number: {value}")


def load_request(args):
    if args.command == "init" and args.example:
        if args.request:
            raise DomainError("INVALID_ARGUMENTS", "Use either --example or --request.")
        return {"operation_id": "init-example", "example": True}
    if args.command == "inspect" and args.request is None:
        return {}
    try:
        if not args.request or args.request == "-":
            content = sys.stdin.buffer.read(REQUEST_LIMIT + 1)
        else:
            with open(args.request, "rb") as handle:
                content = handle.read(REQUEST_LIMIT + 1)
        if len(content) > REQUEST_LIMIT:
            raise ValueError("Request exceeds 48 MiB.")
        value = json.loads(content.decode("utf-8-sig"), object_pairs_hook=pairs, parse_constant=invalid_constant)
        # Reject surrogate escapes or exponent overflow before canonical hashing.
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if not isinstance(value, dict):
            raise ValueError("Request must be a JSON object.")
        return value
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        raise DomainError("INVALID_REQUEST", str(exc)) from exc


def execute(args):
    if args.command == "capabilities":
        return capabilities()
    if args.state is None:
        raise DomainError("STATE_REQUIRED", "Supply --state before the command.")
    request = load_request(args)
    workspace = args.state.resolve()
    database = workspace / "state.sqlite3"
    if args.command == "init":
        workspace.mkdir(parents=True, exist_ok=True)
    elif not database.is_file():
        raise DomainError("NOT_INITIALIZED", "Initialize this workspace first.")
    with Store(database) as store:
        return Engine(store, workspace).run(args.command, request)


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        response = execute(parser().parse_args(argv))
    except (DomainError, StoreError) as exc:
        response = error_result(exc.code, str(exc), exc.details)
    except (OSError, sqlite3.Error) as exc:
        response = error_result("LOCAL_IO_ERROR", str(exc))
    print(json.dumps(response, ensure_ascii=False, sort_keys=True, allow_nan=False))
    return 0 if response.get("ok", True) else 1
