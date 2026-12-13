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
CHECKOUT_DOMAINS = {"weaving", "quilting", "subtitles", "lighting"}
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
    local = item["domain"] in CHECKOUT_DOMAINS
    return {
        "domain": item["domain"], "version": item["version"],
        "task": item["intent"], "profile": item["selection_hints"],
        "prerequisites": item["prerequisites"], "runner": "Python 3.12",
        "archive": item["release_assets"][0],
        "setup": "Temporary npm project" if node else "Temporary virtual environment",
        "dependencies": "Installation can contact package registries. Use --cli for a preinstalled copy.",
        "input": "Bundled synthetic fixtures only",
        "checkout_available": local,
        "checkout_argv": ["python", "-I", "-S", "-B", "tools/try_workflow.py", item["domain"],
                          "--checkout", "--out", "local-" + item["domain"]] if local else None,
        "checkout_note": ("Uses the trusted local source tree and Python 3.12. No package install or "
                          "network required for the example. Does not verify a release archive.") if local else None,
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
def provision(item, cli, cache, checkout=False):
    if checkout:
        require(item["domain"] in CHECKOUT_DOMAINS, "This workflow requires separately installed dependencies")
        require(cli is None and cache is None, "Choose one package source")
        script = ROOT / "tools" / "source_cli.py"
        require(script.is_file(), "The source CLI is missing from this checkout")
        yield script, "local-checkout"
        return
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
    return verify_result(result, item, out)


def verify_result(result, item, out):
    hashes = checked_files(out, result, item)
    require(hashes == result.get("sha256"), "Artifact bytes differ from the local receipt")
    return {"domain": item["domain"], "version": item["version"], "verified": True,
            "matched_files": len(hashes), "scope": "Local receipt and file consistency only"}


def safe_summary(item, out):
    """Summarize a bundled workflow without forwarding local free text."""
    receipt = out / RECEIPT
    require(not receipt.is_symlink() and receipt.is_file() and receipt.stat().st_size <= 1024 * 1024,
            "Expected a regular workflow receipt up to 1 MiB")
    actual = json.loads(receipt.read_text(encoding="utf-8"))
    sample_dir = EXAMPLES / item["domain"] / "sample"
    expected = json.loads((sample_dir / RECEIPT).read_text(encoding="utf-8"))
    require(isinstance(actual, dict) and actual.get("input_kind") == "synthetic"
            and actual.get("artifacts") == expected["artifacts"]
            and actual.get("checks") == expected["checks"],
            "Expected the complete bundled synthetic example")
    sources = {item["release_assets"][0]["sha256"]: "release archive",
               "local-checkout": "local source", "existing-cli": "existing CLI"}
    key = actual.get("package_source")
    require(isinstance(key, str) and key in sources, "Unrecognized example source")
    checked = verify_result(actual, item, out)
    count = len(expected["checks"])
    matches = checked["matched_files"]
    match_text = ("One local file matches its recorded hash." if matches == 1
                  else f"All {matches} local files match their recorded hashes.")
    return {
        "domain": item["domain"], "version": item["version"], "input_kind": "synthetic",
        "reported_source": sources[key], "checks_recorded": count, "files_matched": matches,
        "summary": (f"{item['domain']} {item['version']} bundled synthetic example ({sources[key]}). "
                    f"The receipt records {count} passing checks. "
                    f"{match_text}"),
        "scope": "A consistent receipt cannot prove who ran the example or confirm independent use.",
        "sharing": "No upload. Review locally. Public reports are optional and require user permission.",
    }


def execute(item, out, cli=None, cache=None, checkout=False):
    require(not out.exists() and not out.is_symlink(), "Output path already exists. Choose a new directory.")
    require(out.parent.is_dir(), "Create the parent directory first.")
    driver = EXAMPLES / item["domain"] / "run.py"
    require(driver.is_file(), "Use the full project checkout with the verified examples directory")
    if item["domain"] == "publishing":
        require(shutil.which("typst") and os.environ.get("ADP_FONT_DIR"),
                "Publishing requires Typst 0.15.1 and ADP_FONT_DIR. See packages/publishing/README.md")
    with provision(item, cli, cache, checkout) as (binary, origin):
        env = os.environ.copy()
        if not checkout:
            env["PATH"] = str(binary.parent) + os.pathsep + env.get("PATH", "")
        env["PYTHONUTF8"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.pop("PYTHONPATH", None)
        flags = ["-I", "-S", "-B", "-X", "utf8"] if checkout else ["-B"]
        args = [sys.executable, *flags, str(driver), "--package", str(ROOT / item["source"]),
                "--source-cli" if checkout else "--cli", str(binary), "--out", str(out.absolute())]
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
    # Piped JSON must have the same encoding as the receipt, including
    # bilingual cue text on Windows installations with a legacy code page.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    index = platforms()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domain", choices=sorted(index))
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--plan", action="store_true", help="Print the task, input limits and setup without installing")
    action.add_argument("--out", type=Path, help="Run the example and create this new directory")
    action.add_argument("--verify", type=Path, help="Recheck saved artifacts without installing or rerunning")
    action.add_argument("--summary", type=Path, help="Check a bundled run and print a short local summary. No upload.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--checkout", action="store_true",
                        help="Use local source for weaving, quilting (JSON), subtitles or lighting")
    source.add_argument("--archive-dir", type=Path, help="Look for the release archive here instead of downloading it")
    source.add_argument("--cli", type=Path, help="Use an existing executable, or the installed garment .mjs file")
    args = parser.parse_args()
    if not args.out and (args.cli or args.archive_dir or args.checkout):
        parser.error("--cli, --checkout and --archive-dir require --out")
    if args.checkout and args.domain not in CHECKOUT_DOMAINS:
        parser.error("--checkout supports weaving, quilting (JSON), subtitles and lighting")
    item = index[args.domain]
    try:
        if args.plan:
            result = plan(item)
        elif args.verify:
            result = verify(item, args.verify)
        elif args.summary:
            result = safe_summary(item, args.summary)
        else:
            result = execute(item, args.out, args.cli, args.archive_dir, args.checkout)
        print(dump(result))
    except (OSError, ValueError, ExampleError, subprocess.SubprocessError) as error:
        reason = ("Could not summarize this folder. Inspect the receipt locally with --verify."
                  if args.summary else str(error))
        print(dump({"ok": False, "domain": args.domain, "error": reason}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
