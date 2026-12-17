#!/usr/bin/env python3
"""run-evidence — strict-argv runner для verification evidence.

Запускает команду без shell interpretation, сохраняет stdout/stderr/rc/cwd в
artifact и печатает compact summary. Не универсальный shell wrapper: pipes,
redirections и shell expansions внутри argv intentionally не работают.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1
TAIL_BYTES = 4000
LABEL_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


class EvidenceRunnerError(RuntimeError):
    """Operational error самого runner. CLI мапит в exit 2."""


def usage() -> str:
    return (
        "usage: run_evidence.py <label> -- <argv...>\n"
        "example: run_evidence.py spec-lint -- python tools/spec-lint/spec_lint.py check --path conf/x"
    )


def _exe_stem(argv0: str) -> str:
    name = Path(argv0).name.lower()
    if name.endswith(".exe"):
        name = name[:-4]
    return name


def reject_opaque_shell(argv: list[str]) -> None:
    """Reject shell-string mode, который снова прячет rc за pipeline."""
    if not argv:
        raise EvidenceRunnerError("empty command after --")
    exe = _exe_stem(argv[0])
    args = argv[1:]
    if exe in {"bash", "sh"}:
        for arg in args:
            if arg == "-c" or (
                arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:]
            ):
                raise EvidenceRunnerError(
                    f"opaque shell invocation is forbidden: {argv[0]} {arg}; "
                    "use direct argv or an explicit reviewed script file"
                )
    elif exe == "cmd":
        for arg in args:
            if arg.lower() in {"/c", "/k"}:
                raise EvidenceRunnerError(
                    "opaque cmd invocation is forbidden; use direct argv"
                )
    elif exe in {"powershell", "pwsh"}:
        for arg in args:
            low = arg.lower()
            if low in {"-c", "-command", "-encodedcommand", "-ec"}:
                raise EvidenceRunnerError(
                    "opaque PowerShell invocation is forbidden; use direct argv"
                )


def parse_cli(args: list[str]) -> tuple[str, list[str]]:
    if len(args) < 3 or args[1] != "--":
        raise EvidenceRunnerError(usage())
    label = args[0]
    if not LABEL_RE.fullmatch(label):
        raise EvidenceRunnerError(
            "label must match [A-Za-z0-9_.-]+; got " + repr(label)
        )
    argv = args[2:]
    reject_opaque_shell(argv)
    return label, argv


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def make_artifact_dir(label: str, cwd: Path) -> Path:
    stamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
    path = cwd / ".tmp" / "evidence" / f"{stamp}-{label}-{os.getpid()}"
    path.mkdir(parents=True, exist_ok=False)
    return path


def rel_or_abs(path: Path, cwd: Path) -> str:
    try:
        return path.relative_to(cwd).as_posix()
    except ValueError:
        return str(path)


def git_head(cwd: Path) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", "replace").strip() or None


def tail_text(path: Path, limit: int = TAIL_BYTES) -> str:
    size = path.stat().st_size
    if size == 0:
        return "(empty)"
    with path.open("rb") as fh:
        if size > limit:
            fh.seek(-limit, os.SEEK_END)
        data = fh.read()
    return data.decode("utf-8", "replace")


def child_exit_code(returncode: int) -> int:
    # POSIX signal returncode от subprocess отрицательный; shell contract — 128+N.
    if returncode < 0:
        return 128 + abs(returncode)
    return returncode


def run(argv: list[str]) -> int:
    try:
        label, child_argv = parse_cli(argv)
    except EvidenceRunnerError as exc:
        print(f"run-evidence error: {exc}", file=sys.stderr)
        return 2

    cwd = Path.cwd()
    try:
        artifact = make_artifact_dir(label, cwd)
    except OSError as exc:
        print(f"run-evidence error: cannot create artifact directory: {exc}", file=sys.stderr)
        return 2

    stdout_path = artifact / "stdout.txt"
    stderr_path = artifact / "stderr.txt"
    rc_path = artifact / "rc.txt"
    meta_path = artifact / "meta.json"
    started = utc_now()
    head_at_start = git_head(cwd)
    runner_error = None

    try:
        with stdout_path.open("wb") as stdout_file, stderr_path.open("wb") as stderr_file:
            try:
                proc = subprocess.Popen(
                    child_argv,
                    cwd=cwd,
                    stdout=stdout_file,
                    stderr=stderr_file,
                    shell=False,
                )
            except OSError as exc:
                runner_error = f"failed to start child process: {exc}"
                stderr_file.write((runner_error + "\n").encode("utf-8", "replace"))
                rc = 2
            else:
                try:
                    rc = child_exit_code(proc.wait())
                except KeyboardInterrupt:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    runner_error = "interrupted by KeyboardInterrupt"
                    rc = 130
    except OSError as exc:
        print(f"run-evidence error: cannot write artifact files: {exc}", file=sys.stderr)
        return 2

    finished = utc_now()
    rc_path.write_text(f"{rc}\n", encoding="utf-8")
    meta = {
        "schema_version": SCHEMA_VERSION,
        "label": label,
        "argv": child_argv,
        "cwd": str(cwd),
        "started_at": iso(started),
        "finished_at": iso(finished),
        "duration_sec": round((finished - started).total_seconds(), 3),
        "rc": rc,
        "git_head": head_at_start,
        "artifact": rel_or_abs(artifact, cwd),
    }
    if runner_error:
        meta["runner_error"] = runner_error
    meta_path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    artifact_rel = rel_or_abs(artifact, cwd)
    print(f"[evidence rc={rc} artifact={artifact_rel}]")
    print("[evidence stdout-tail]")
    print(tail_text(stdout_path))
    print("[evidence stderr-tail]")
    print(tail_text(stderr_path))
    return rc


def main() -> int:
    return run(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
