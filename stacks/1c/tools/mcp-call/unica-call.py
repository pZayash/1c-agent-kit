#!/usr/bin/env python3
r"""unica-call — вызов unica (stdio MCP orchestrator) одной командой.

Спавнит `unica.exe mcp`, делает initialize-handshake, вызывает инструмент
`unica.*`, дожидается асинхронную задачу через `unica.task.result` и печатает
structuredContent результата одним JSON в stdout.

Планы/executionToken/cursor хранятся на диске и переживают рестарт процесса,
поэтому spawn-на-вызов допустим (проверено на v0.16.0-rc.1).

Использование:
  python tools/mcp-call/unica-call.py --list
  python tools/mcp-call/unica-call.py --schema unica.apply
  python tools/mcp-call/unica-call.py unica.view
  python tools/mcp-call/unica-call.py unica.view '{"at": "main:Catalog.Валюты", "limit": 5}'
  python tools/mcp-call/unica-call.py unica.check '{}' --timeout 900
  python tools/mcp-call/unica-call.py unica.apply @args.json

Опции:
  --exe PATH   путь к unica.exe (env UNICA_EXE; по умолчанию ~/unica-runtime/bin/*/unica[.exe])

ВАЖНО: unica.exe должен лежать в каталоге с owner-only ACL —
вне этого репозитория. Юника при спавне user-демона проверяет,
что каталог идентичности демона «принадлежит только владельцу»;
у корня чекаута стоят наследуемые ACE на чужие SID
(DENY (S,DC) + S-1-4-… с W,D,DC + S-1-5-21-… с RX,W) — любой
каталог внутри чекаута наследует их и проверка падает
«open daemon spawn ownership object: os error 5».
Поэтому рантайм — %USERPROFILE%\unica-runtime\bin\win-x64\unica.exe.
Кириллица/«!» в пути exe и cwd — безразличны, проверено.
  --cwd DIR    рабочий корень workspace unica (по умолчанию: cwd)
  --timeout S  общий дедлайн, сек (по умолчанию: 600)
  --raw        печатать весь MCP-result, не только structuredContent
  --verbose    stderr дочернего процесса и диагностика в stderr
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import subprocess
import sys
import time
from pathlib import Path

EXIT_OK = 0
EXIT_TOOL_ERROR = 1
EXIT_RPC_ERROR = 2
EXIT_TRANSPORT_ERROR = 3
EXIT_ARGS_ERROR = 4

PROTOCOL = "2025-03-26"


def _reconfigure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")


def eprint(*args: object) -> None:
    print(*args, file=sys.stderr)


def find_exe(explicit: str | None) -> Path:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("UNICA_EXE")
    if env:
        candidates.append(Path(env))
    if not candidates:
        # exe — вне репозитория: у каталогов чекаута наследуемые ACE
        # на чужие SID, юника требует owner-only каталог для демона.
        home = Path(os.environ.get("USERPROFILE") or Path.home())
        for pattern in (
            str(home / "unica-runtime" / "bin" / "*" / "unica.exe"),
            str(home / "unica-runtime" / "bin" / "*" / "unica"),
        ):
            for hit in sorted(glob.glob(pattern)):
                candidates.append(Path(hit))
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    eprint("unica-call: unica.exe не найден. Положите рантайм в %USERPROFILE%\\unica-runtime\\bin\\<target>\\")
    eprint("(вне чекаута — юника требует owner-only ACL у каталога exe)")
    eprint("или задайте --exe / UNICA_EXE.")
    raise SystemExit(EXIT_ARGS_ERROR)


def load_args(text: str | None) -> dict:
    if not text:
        return {}
    if text.startswith("@"):
        text = Path(text[1:]).read_text(encoding="utf-8")
    data = json.loads(text)
    if not isinstance(data, dict):
        eprint("unica-call: ARGS_JSON должен быть JSON-объектом")
        raise SystemExit(EXIT_ARGS_ERROR)
    return data


class UnicaSession:
    def __init__(self, exe: Path, cwd: Path, verbose: bool) -> None:
        self.proc = subprocess.Popen(
            [str(exe), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=None if verbose else subprocess.DEVNULL,
            cwd=str(cwd),
        )
        self.verbose = verbose
        self.next_id = 1
        assert self.proc.stdin and self.proc.stdout
        self._handshake()

    def _send(self, message: dict) -> None:
        self.proc.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def _recv_response(self) -> dict | None:
        while True:
            line = self.proc.stdout.readline()
            if not line:
                return None
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            # уведомления/прогресс без id — пропускаем
            if message.get("id") is not None:
                if self.verbose and "result" not in message:
                    eprint("unica-call: rpc-ответ:", json.dumps(message, ensure_ascii=False)[:400])
                return message
            if self.verbose:
                method = message.get("method", "?")
                eprint(f"unica-call: notification {method}")

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        self.next_id += 1
        self._send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}})
        response = self._recv_response()
        if response is None:
            eprint("unica-call: процесс unica закрыл stdout до ответа")
            raise SystemExit(EXIT_TRANSPORT_ERROR)
        if "error" in response:
            print(json.dumps(response["error"], ensure_ascii=False))
            raise SystemExit(EXIT_RPC_ERROR)
        return response.get("result") or {}

    def _handshake(self) -> None:
        result = self._rpc(
            "initialize",
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "unica-call", "version": "1"},
            },
        )
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        if self.verbose:
            info = result.get("serverInfo") or {}
            eprint(f"unica-call: handshake {info.get('name')} {info.get('version')}")

    def list_tools(self) -> list[dict]:
        return self._rpc("tools/list").get("tools") or []

    def call_tool(self, name: str, args: dict, deadline: float) -> dict:
        result = self._rpc("tools/call", {"name": name, "arguments": args})
        # Асинхронная задача: data.task.status == working → поллим unica.task.result
        while True:
            data = (result.get("structuredContent") or {}).get("data") or {}
            task = data.get("task")
            if not isinstance(task, dict) or task.get("status") != "working":
                return result
            task_id = task.get("taskId")
            if not task_id:
                return result
            wait_ms = int(task.get("pollIntervalMs") or 1000)
            result = self._rpc(
                "tools/call",
                {
                    "name": "unica.task.result",
                    "arguments": {"taskId": task_id, "waitMs": wait_ms},
                },
            )
            if time.monotonic() > deadline:
                eprint(f"unica-call: дедлайн --timeout во время задачи {task_id}")
                print(json.dumps(result.get("structuredContent") or result, ensure_ascii=False))
                raise SystemExit(EXIT_TRANSPORT_ERROR)

    def close(self) -> None:
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="unica-call", description="CLI к unica stdio MCP")
    parser.add_argument("tool", nargs="?", help="имя инструмента unica.*")
    parser.add_argument("args", nargs="?", help="JSON-объект аргументов или @файл")
    parser.add_argument("--list", action="store_true", help="tools/list")
    parser.add_argument("--schema", metavar="TOOL", help="inputSchema инструмента")
    parser.add_argument("--exe", help="путь к unica.exe")
    parser.add_argument("--cwd", default=".", help="корень workspace (по умолчанию: cwd)")
    parser.add_argument("--timeout", type=float, default=600, help="общий дедлайн, сек")
    parser.add_argument("--raw", action="store_true", help="печатать весь result")
    parser.add_argument("--verbose", action="store_true")
    ns = parser.parse_args(argv)

    _reconfigure_stdio()
    deadline = time.monotonic() + ns.timeout
    session = UnicaSession(find_exe(ns.exe), Path(ns.cwd).resolve(), ns.verbose)
    try:
        if ns.list:
            for tool in session.list_tools():
                print(f"{tool['name']}\t{(tool.get('description') or '')[:120]}")
            return EXIT_OK
        if ns.schema:
            for tool in session.list_tools():
                if tool["name"] == ns.schema:
                    print(json.dumps(tool.get("inputSchema") or {}, ensure_ascii=False, indent=2))
                    return EXIT_OK
            eprint(f"unica-call: инструмент не найден: {ns.schema}")
            return EXIT_ARGS_ERROR
        if not ns.tool:
            parser.error("нужен TOOL, --list или --schema")
        result = session.call_tool(ns.tool, load_args(ns.args), deadline)
    finally:
        session.close()

    structured = result.get("structuredContent")
    payload = result if ns.raw or structured is None else structured
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if result.get("isError") or (isinstance(structured, dict) and structured.get("ok") is False):
        return EXIT_TOOL_ERROR
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
