#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Try one synthetic example, check its outputs and keep the evidence locally."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen
import venv

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "verified"
RECEIPT = "workflow-result.json"
RELEASES = "https://github.com/agent-domain-platforms/agent-domain-platforms/releases/download/"


class ExampleError(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise ExampleError(reason)


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2)


def platforms():
    catalog = json.loads((ROOT / "capabilities.json").read_text(encoding="utf-8-sig"))
    return {item["domain"]: item for item in catalog["platforms"]}


def plan(item):
    node = item["domain"] == "garment"
    return {
        "domain": item["domain"], "version": item["version"],
        "task": item["intent"], "profile": item["selection_hints"],
        "prerequisites": item["prerequisites"], "runner": "Python 3.12",
        "archive": item["release_assets"][0],
        "setup": "Temporary npm project" if node else "Temporary virtual environment",
        "dependencies": "Installation can contact package registries. Use --cli for a preinstalled copy.",
        "input": "Bundled synthetic fixtures only",
        "example": f"examples/verified/{item['domain']}/README.md",
        "writes": "New output directory with local artifacts and a workflow-result.json receipt",
        "uploads": False,
    }


def checked_archive(asset, directory, cache):
    name = asset["filename"]
    require(name == Path(name).name and name.endswith((".whl", ".tgz")), "Unexpected archive name")
    destination = directory / name
    if cache is not None:
        shutil.copyfile(cache / name, destination)
    else:
        require(asset["url"].startswith(RELEASES) and asset["url"].endswith("/" + name),
                "The download does not match the project release")
        with urlopen(asset["url"], timeout=60) as response:
            require(response.status == 200, "Could not read the release asset")
            content = response.read(asset["size_bytes"] + 1)
        destination.write_bytes(content)
    require(destination.stat().st_size == asset["size_bytes"] and sha256(destination) == asset["sha256"],
            "Release size or SHA-256 mismatch. No package was installed.")
    return destination


def install(cmd, directory):
    result = subprocess.run(cmd, cwd=directory, stdout=sys.stderr, stderr=sys.stderr, timeout=420)
    require(result.returncode == 0, "Installation failed. Review the installer diagnostics on stderr.")


@contextmanager
def provision(item, cli, cache):
    if cli:
        require(cli.is_file(), "--cli must be the path to an installed executable")
        yield cli.absolute(), "existing-cli"
        return
    with tempfile.TemporaryDirectory(prefix="adp-example-") as temp:
        directory = Path(temp).resolve()
        asset = item["release_assets"][0]
        archive = checked_archive(asset, directory, cache)
        if item["domain"] == "garment":
            npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
            require(npm and shutil.which("node"), "Install Node.js 22+ with npm, or pass --cli and provide Node.js")
            (directory / "package.json").write_text('{"private":true}\n', encoding="utf-8")
            install([npm, "install", "--ignore-scripts", "--no-audit", "--no-fund", str(archive)], directory)
            binary = directory / "node_modules" / item["name"] / "bin" / "adp-garment.mjs"
        else:
            env = directory / "env"
            venv.create(env, with_pip=True)
            windows = os.name == "nt"
            scripts = env / ("Scripts" if windows else "bin")
            python = scripts / ("python.exe" if windows else "python")
            install([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                     "--no-input", str(archive)], directory)
            binary = scripts / (item["cli"] + (".exe" if windows else ""))
        require(binary.is_file(), "The installed archive did not provide the expected CLI")
        yield binary, asset["sha256"]


def checked_files(root, result, item):
    require(isinstance(result, dict) and result.get("ok") is True, "Workflow did not pass")
    for key in ("domain", "version"):
        require(result.get(key) == item[key], f"Unexpected {key}")
    for key in ("before", "after", "checks"):
        require(isinstance(result.get(key), dict) and result[key], f"Missing {key} evidence")
    require(all(flag is True for flag in result["checks"].values()), "A workflow check failed")
    paths = result.get("artifacts")
    require(isinstance(paths, list) and paths, "Missing artifact list")
    hashes = {}
    for name in paths:
        require(isinstance(name, str) and name and name != RECEIPT, "Invalid artifact name")
        relative = PurePosixPath(name)
        require(not PureWindowsPath(name).drive and not relative.is_absolute() and "\\" not in name
                and ".." not in relative.parts and relative.as_posix() == name, "Invalid artifact path")
        path = root / name
        require(path.resolve().is_relative_to(root.resolve()) and path.is_file() and not path.is_symlink(),
                f"Missing or invalid artifact: {name}")
        require(name not in hashes and path.stat().st_size > 0, f"Duplicate or empty artifact: {name}")
        hashes[name] = sha256(path)
    return hashes


def verify(item, out):
    result = json.loads((out / RECEIPT).read_text(encoding="utf-8"))
    hashes = checked_files(out, result, item)
    require(hashes == result.get("sha256"), "Artifact bytes differ from the local receipt")
    return {"domain": item["domain"], "version": item["version"], "verified": True,
            "matched_files": len(hashes), "scope": "Local receipt and file consistency only"}


def execute(item, out, cli=None, cache=None):
    require(not out.exists() and not out.is_symlink(), "Output path already exists. Choose a new directory.")
    require(out.parent.is_dir(), "Create the parent directory first.")
    driver = EXAMPLES / item["domain"] / "run.py"
    require(driver.is_file(), "Use the full project checkout with the verified examples directory")
    if item["domain"] == "publishing":
        require(shutil.which("typst") and os.environ.get("ADP_FONT_DIR"),
                "Publishing requires Typst 0.15.1 and ADP_FONT_DIR. See packages/publishing/README.md")
    with provision(item, cli, cache) as (binary, origin):
        env = os.environ.copy()
        env["PATH"] = str(binary.parent) + os.pathsep + env.get("PATH", "")
        env["PYTHONUTF8"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.pop("PYTHONPATH", None)
        args = [sys.executable, "-B", str(driver), "--package", str(ROOT / item["source"]),
                "--cli", str(binary), "--out", str(out.absolute())]
        process = subprocess.run(args, stdout=subprocess.PIPE, env=env, timeout=420)
        if process.returncode:
            if process.stdout:
                print(process.stdout.decode("utf-8", errors="replace")[-1200:], file=sys.stderr)
            raise ExampleError("The example failed. Check stderr and use a new output directory to retry.")
        result = json.loads(process.stdout)
        require(out.is_dir() and not out.is_symlink(), "Expected a new output directory")
        result["sha256"] = checked_files(out, result, item)
        result["package_source"] = origin
        result["input_kind"] = "synthetic"
    with (out / RECEIPT).open("x", encoding="utf-8", newline="\n") as f:
        f.write(dump(result) + "\n")
    verify(item, out)
    return result


def main():
    index = platforms()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domain", choices=sorted(index))
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--plan", action="store_true", help="Print the task, input limits and setup without installing")
    action.add_argument("--out", type=Path, help="Run the example and create this new directory")
    action.add_argument("--verify", type=Path, help="Recheck saved artifacts without installing or rerunning")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--archive-dir", type=Path, help="Look for the release archive here instead of downloading it")
    source.add_argument("--cli", type=Path, help="Use an existing executable, or the installed garment .mjs file")
    args = parser.parse_args()
    if not args.out and (args.cli or args.archive_dir):
        parser.error("--cli and --archive-dir require --out")
    item = index[args.domain]
    try:
        if args.plan:
            result = plan(item)
        elif args.verify:
            result = verify(item, args.verify)
        else:
            result = execute(item, args.out, args.cli, args.archive_dir)
        print(dump(result))
    except (OSError, ValueError, ExampleError, subprocess.SubprocessError) as error:
        print(dump({"ok": False, "domain": args.domain, "error": str(error)}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
