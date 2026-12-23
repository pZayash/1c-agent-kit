#!/usr/bin/env python3
"""Read-only evidence/health helper для зависшего узла ibsrv.

Не выполняет stop/start/taskkill/session terminate/schtasks. Единственное
изменение на диске — evidence-артефакты в .tmp при action=evidence.
"""

from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

IB_NAMES = {"ibsrv.exe", "ibcmd.exe", "1cv8.exe", "1cv8c.exe"}
CLIENT_TOKENS = (
    "1cv8c", "webclient", "web-client", "thinclient", "thin-client",
    "веб-клиент", "тонкий клиент", "тонкий",
)
INFRA_TOKENS = ("ibcmd", "backgroundjob", "scheduledjob", "service")


def read_env(root: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for name in (".env.example", ".env"):
        path = root / name
        if not path.is_file():
            continue
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            env[key.strip()] = value
    return env


def cfg(root: Path) -> dict[str, object]:
    env = read_env(root)
    return {
        "env": env,
        "http_port": int(env.get("IBSRV_HTTP_PORT", "8315") or 8315),
        "pid_file": root / env.get("IBSRV_PID_FILE", ".tmp/ibsrv/ibsrv.pid"),
        "db_path": env.get("IBSRV_DB_PATH", ""),
        "ib_name": env.get("IBSRV_NAME", ""),
        "user": env.get("IBSRV_USER") or env.get("IB_USER") or env.get("WEB_TEST_USER") or "",
        "password": env.get("IBSRV_PASSWORD") or env.get("IB_PASSWORD") or env.get("WEB_TEST_PASSWORD") or "",
        "designer": env.get("DESIGNER_PATH", ""),
    }


def run_capture(cmd: list[str], timeout: int, input_bytes: bytes | None = None) -> dict[str, object]:
    started = time.time()
    try:
        proc = subprocess.run(
            cmd,
            input=input_bytes,
            capture_output=True,
            timeout=timeout,
        )
        return {
            "command": cmd,
            "rc": proc.returncode,
            "stdout": decode_best(proc.stdout),
            "stderr": decode_best(proc.stderr),
            "elapsed_sec": round(time.time() - started, 3),
            "timeout": False,
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "command": cmd,
            "rc": None,
            "stdout": decode_best(exc.stdout or b""),
            "stderr": decode_best(exc.stderr or b""),
            "elapsed_sec": round(time.time() - started, 3),
            "timeout": True,
        }
    except OSError as exc:
        return {"command": cmd, "rc": None, "stdout": "", "stderr": str(exc), "elapsed_sec": 0, "timeout": False, "error": type(exc).__name__}


def decode_best(data: bytes) -> str:
    if not data:
        return ""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")) or data[:200].count(b"\x00") > 20:
        for enc in ("utf-16", "utf-16-le", "utf-16-be"):
            try:
                return data.decode(enc).strip("\x00")
            except UnicodeDecodeError:
                pass
    for enc in ("utf-8", "cp866", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", errors="replace")


def basic_header(user: str, password: str) -> dict[str, str]:
    if not user and not password:
        return {}
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def http_json_or_status(url: str, timeout: int, headers: dict[str, str], payload: dict | None = None) -> dict[str, object]:
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = dict(headers)
    if payload is not None:
        req_headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST" if payload is not None else "GET")
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(256 * 1024)
            return {"ok": 200 <= resp.status < 300, "status": resp.status, "body": decode_best(body), "elapsed_sec": round(time.time() - started, 3)}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": exc.code, "body": decode_best(exc.read(8192)), "elapsed_sec": round(time.time() - started, 3)}
    except Exception as exc:  # noqa: BLE001 - evidence helper фиксирует класс сбоя
        return {"ok": False, "status": None, "error": f"{type(exc).__name__}: {exc}", "elapsed_sec": round(time.time() - started, 3)}


def mcp_call(c: dict[str, object], tool: str, args: dict, timeout: int) -> dict[str, object]:
    url = f"http://localhost:{c['http_port']}/hs/mcp/rpc"
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
    res = http_json_or_status(url, timeout, basic_header(str(c["user"]), str(c["password"])), payload)
    res["tool"] = tool
    if res.get("body"):
        try:
            outer = json.loads(str(res["body"]))
            result = outer.get("result") or {}
            content = result.get("content") or []
            text = "".join(str(x.get("text", "")) for x in content if isinstance(x, dict))
            res["rpc_error"] = outer.get("error")
            res["tool_is_error"] = bool(result.get("isError"))
            res["tool_text_preview"] = text[:1000]
            if not res["rpc_error"] and not res["tool_is_error"]:
                res["ok"] = bool(res.get("status")) and 200 <= int(res.get("status") or 0) < 300
        except Exception as exc:  # noqa: BLE001
            res["parse_error"] = f"{type(exc).__name__}: {exc}"
            res["ok"] = False
    return res


def norm_path_text(value: str) -> str:
    return value.replace("/", "\\").rstrip("\\").lower()


def process_matches_target(row: dict[str, object], c: dict[str, object], target_pid: int | None) -> bool:
    try:
        pid = int(row.get("ProcessId") or 0)
    except (TypeError, ValueError):
        pid = 0
    if target_pid and pid == target_pid:
        return True
    cmd = str(row.get("CommandLine") or "")
    cmd_norm = norm_path_text(cmd)
    db_path = norm_path_text(str(c.get("db_path") or ""))
    ib_name = str(c.get("ib_name") or "").lower()
    if target_pid and f"--pid={target_pid}" in cmd:
        return True
    if db_path and db_path in cmd_norm:
        return True
    image = str(row.get("Name") or "").lower()
    if ib_name and image in {"1cv8.exe", "1cv8c.exe"} and ib_name in cmd.lower():
        return True
    return False


def process_sample(c: dict[str, object]) -> dict[str, object]:
    if os.name != "nt":
        return {"supported": False, "reason": "process counters implemented for Windows/Win32_Process", "processes": []}
    ps = (
        "$names=@('ibsrv.exe','ibcmd.exe','1cv8.exe','1cv8c.exe');"
        "$rows=Get-CimInstance Win32_Process | Where-Object {$names -contains $_.Name} | "
        "Select-Object ProcessId,Name,CommandLine,KernelModeTime,UserModeTime,ReadOperationCount,WriteOperationCount,WorkingSetSize;"
        "if ($null -eq $rows) { '[]' } else { @($rows) | ConvertTo-Json -Compress -Depth 3 }"
    )
    res = run_capture(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], 20)
    rows = []
    if res.get("stdout"):
        try:
            parsed = json.loads(str(res["stdout"]))
            rows = parsed if isinstance(parsed, list) else [parsed]
        except Exception as exc:  # noqa: BLE001
            res["parse_error"] = str(exc)
    target_pid, pid_meta = effective_node_pid(c)
    matched = []
    for row in rows:
        if not isinstance(row, dict) or not process_matches_target(row, c, target_pid):
            continue
        if isinstance(row.get("CommandLine"), str) and len(row["CommandLine"]) > 500:
            row["CommandLine"] = row["CommandLine"][:500] + "…"
        matched.append(row)
    return {
        "supported": not res.get("error"),
        "target_pid": target_pid,
        "pid_meta": pid_meta,
        "processes": matched,
        "filtered_out_count": max(len(rows) - len(matched), 0),
        "collector": {k: v for k, v in res.items() if k != "command"},
        "captured_at": iso_now(),
    }


def db_file_sample(db_path: str) -> dict[str, object]:
    if not db_path:
        return {"available": False, "reason": "IBSRV_DB_PATH не задан"}
    db = Path(db_path) / "1Cv8.1CD"
    try:
        st = db.stat()
    except OSError as exc:
        return {"available": False, "path": str(db), "error": str(exc)}
    return {"available": True, "path": str(db), "size": st.st_size, "mtime_ns": st.st_mtime_ns, "captured_at": iso_now()}


def diff_samples(first: dict[str, object], second: dict[str, object], interval: float) -> dict[str, object]:
    first_rows = {int(p.get("ProcessId", 0)): p for p in first.get("processes", []) if isinstance(p, dict) and p.get("ProcessId")}
    second_rows = {int(p.get("ProcessId", 0)): p for p in second.get("processes", []) if isinstance(p, dict) and p.get("ProcessId")}
    deltas = []
    for pid, end in second_rows.items():
        start = first_rows.get(pid)
        if not start:
            continue
        def num(row: dict, key: str) -> int:
            try:
                return int(row.get(key) or 0)
            except (TypeError, ValueError):
                return 0
        cpu_ticks = (num(end, "KernelModeTime") + num(end, "UserModeTime")) - (num(start, "KernelModeTime") + num(start, "UserModeTime"))
        deltas.append({
            "pid": pid,
            "name": end.get("Name"),
            "cpu_seconds_delta": round(cpu_ticks / 10_000_000, 3),
            "cpu_cores_approx": round((cpu_ticks / 10_000_000) / max(interval, 0.001), 3),
            "read_ops_delta": num(end, "ReadOperationCount") - num(start, "ReadOperationCount"),
            "write_ops_delta": num(end, "WriteOperationCount") - num(start, "WriteOperationCount"),
        })
    db1 = first.get("db_file", {}) or {}
    db2 = second.get("db_file", {}) or {}
    db_delta = {
        "size_delta": int(db2.get("size", 0) or 0) - int(db1.get("size", 0) or 0),
        "mtime_changed": db1.get("mtime_ns") != db2.get("mtime_ns"),
    }
    io_progress = any(d["read_ops_delta"] or d["write_ops_delta"] for d in deltas) or bool(db_delta["size_delta"] or db_delta["mtime_changed"])
    return {"process_deltas": deltas, "db_file_delta": db_delta, "io_progress": io_progress}


def read_pid(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def load_db_server_module():
    script = Path(__file__).with_name("db-server.py")
    spec = importlib.util.spec_from_file_location("ibsrv_db_server", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def effective_node_pid(c: dict[str, object]) -> tuple[int | None, dict[str, object]]:
    """Пид узла: владелец HTTP-порта важнее протухшего pid-файла."""
    if "_effective_pid" in c:
        return c["_effective_pid"], c["_effective_pid_meta"]
    file_pid = read_pid(Path(str(c["pid_file"])))
    port_pid = 0
    port_error = ""
    try:
        module = load_db_server_module()
        port_pid = int(module.Node.port_owner(None, int(c["http_port"])))
    except Exception as exc:  # noqa: BLE001
        port_error = f"{type(exc).__name__}: {exc}"
    pid = port_pid or file_pid
    meta = {"pid_file_pid": file_pid, "port_owner_pid": port_pid or None, "pid_mismatch": bool(file_pid and port_pid and file_pid != port_pid), "port_owner_error": port_error}
    c["_effective_pid"] = pid
    c["_effective_pid_meta"] = meta
    return pid, meta


def find_ibcmd(c: dict[str, object]) -> str | None:
    env = c["env"]
    override = str(env.get("IBCMD_PATH", "") or "")
    if override and Path(override).is_file():
        return override
    designer = str(c.get("designer") or "")
    if designer:
        suffix = ".exe" if designer.lower().endswith(".exe") else ""
        candidate = Path(designer).with_name("ibcmd" + suffix)
        if candidate.is_file():
            return str(candidate)
    return shutil.which("ibcmd")


def session_probe(c: dict[str, object], timeout: int) -> dict[str, object]:
    pid, pid_meta = effective_node_pid(c)
    ibcmd = find_ibcmd(c)
    if not pid:
        return {"status": "no_pid", "pid_meta": pid_meta, "sessions": [], "raw": ""}
    if not ibcmd:
        return {"status": "no_ibcmd", "pid": pid, "sessions": [], "raw": ""}
    credentials = f"{c['user']}\n{c['password']}\n".encode("utf-8")
    res = run_capture([ibcmd, "session", "list", f"--pid={pid}"], timeout, credentials)
    raw = str(res.get("stdout", ""))
    status = "timeout" if res.get("timeout") else ("ok" if res.get("rc") == 0 else "unavailable")
    sessions = parse_session_blocks(raw) if raw else []
    return {"status": status, "pid": pid, "pid_meta": pid_meta, "ibcmd": ibcmd, "sessions": sessions, "raw": raw, "probe": {k: v for k, v in res.items() if k != "command"}}


def parse_session_blocks(text: str) -> list[dict[str, str]]:
    blocks: list[dict[str, str]] = []
    current: dict[str, str] = {}

    def flush() -> None:
        nonlocal current
        if current.get("session") or len(current) >= 2:
            blocks.append(current)
        current = {}

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush()
            continue
        match = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if not match:
            continue
        key = match.group(1).lower()
        value = match.group(2).strip()
        if key == "session" and "session" in current:
            flush()
        current[key] = value
    flush()
    return blocks


def classify_session(block: dict[str, str], designer_process_present: bool = False) -> str:
    app = (block.get("app-id") or block.get("app") or "").lower()
    hibernate = (block.get("hibernate") or "").lower() in {"1", "true", "yes", "да"}
    if "designer" in app or "конфигуратор" in app:
        return "active_designer" if designer_process_present and not hibernate else "ghost_designer"
    if any(token in app for token in CLIENT_TOKENS):
        return "foreign_client"
    if any(token in app for token in INFRA_TOKENS):
        return "infrastructure"
    return "unknown"


def classify_sessions(sessions: list[dict[str, str]], processes: list[dict[str, object]]) -> dict[str, object]:
    designer_process_present = any(
        str(p.get("Name", "")).lower() == "1cv8.exe" and "designer" in str(p.get("CommandLine", "")).lower()
        for p in processes
    )
    rows = []
    for block in sessions:
        rows.append({"session": block.get("session", ""), "app_id": block.get("app-id", ""), "user": block.get("user-name") or block.get("user", ""), "class": classify_session(block, designer_process_present), "fields": block})
    classes = [row["class"] for row in rows]
    if any(cls == "foreign_client" or cls == "active_designer" for cls in classes):
        foreign = "yes"
    elif any(cls == "unknown" for cls in classes):
        foreign = "unknown"
    else:
        foreign = "no"
    return {"foreign_sessions": foreign, "rows": rows, "ghost_designer_count": classes.count("ghost_designer"), "unknown_count": classes.count("unknown")}


def collect_status(root: Path) -> dict[str, object]:
    script = Path(__file__).with_name("db-server.py")
    res = run_capture([sys.executable, str(script), "-Action", "status", "--root", str(root)], 30)
    res.pop("command", None)
    return res


def collect_evidence(root: Path, out: Path, operation: str, sample_interval: float, timeout: int) -> dict[str, object]:
    c = cfg(root)
    first = process_sample(c)
    first["db_file"] = db_file_sample(str(c["db_path"]))
    time.sleep(max(sample_interval, 0))
    second = process_sample(c)
    second["db_file"] = db_file_sample(str(c["db_path"]))
    deltas = diff_samples(first, second, sample_interval)
    sess = session_probe(c, timeout)
    headers = basic_header(str(c["user"]), str(c["password"]))
    base = f"http://localhost:{c['http_port']}"
    probes = {
        "http_root": http_json_or_status(base + "/", min(timeout, 15), headers),
        "mcp_health": http_json_or_status(base + "/hs/mcp/health", min(timeout, 20), headers),
        "mcp_version_get": mcp_call(c, "version_get", {}, min(timeout, 20)),
        "mcp_metadata_probe": mcp_call(c, "list_metadata_objects", {"metaType": "Catalogs", "maxItems": 1}, min(timeout, 30)),
    }
    classification = classify_sessions(sess["sessions"], second.get("processes", []))
    if sess["status"] != "ok":
        classification["foreign_sessions"] = "unknown"
    admin_bad = sess["status"] in {"timeout", "unavailable"}
    mcp_bad = not bool(probes["mcp_version_get"].get("ok"))
    sample_sufficient = sample_interval >= 300
    if admin_bad and not deltas["io_progress"] and sample_sufficient:
        wedge = "yes"
    elif admin_bad or mcp_bad:
        wedge = "unclear"
    else:
        wedge = "no"
    safe = "yes" if wedge == "yes" and classification["foreign_sessions"] == "no" else "no"
    evidence = {
        "schema": "ibsrv-wedge-evidence-v1",
        "generated_at": iso_now(),
        "root": str(root),
        "operation": operation,
        "node": {"http_port": c["http_port"], "pid_file": str(c["pid_file"]), "db_path": c["db_path"]},
        "db_server_status": collect_status(root),
        "process_sample_first": first,
        "process_sample_second": second,
        "deltas": deltas,
        "session_probe": sess,
        "session_classification": classification,
        "probes": probes,
        "verdict": {"wedge_evidence": wedge, "foreign_sessions": classification["foreign_sessions"], "safe_to_request_restart": safe, "sample_interval_sufficient_for_5min_rule": sample_sufficient},
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "evidence.json").write_text(json.dumps(redact_commands(evidence), ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "session-list.txt").write_text(str(sess.get("raw", "")), encoding="utf-8", errors="replace")
    (out / "summary.md").write_text(summary_markdown(evidence), encoding="utf-8")
    return evidence


def redact_secret_text(text: str) -> str:
    # В command line 1cv8/ibcmd могут быть /P<пароль>, /P <пароль>, -P<пароль>.
    text = re.sub(r"(?i)(/P\s*)(?:\"[^\"]*\"|\S+)", r"\1<redacted>", text)
    text = re.sub(r"(?i)(/P)(?=[^\s/])\S+", r"\1<redacted>", text)
    text = re.sub(r"(?i)(-P\s*)(?:\"[^\"]*\"|\S+)", r"\1<redacted>", text)
    text = re.sub(r"(?i)(-P)(?=[^\s-])\S+", r"\1<redacted>", text)
    text = re.sub(r"(?i)(Authorization:\s*Basic\s+)\S+", r"\1<redacted>", text)
    return text


def redact_commands(obj):
    if isinstance(obj, dict):
        return {k: ("<redacted>" if k == "command" else redact_commands(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_commands(x) for x in obj]
    if isinstance(obj, str):
        return redact_secret_text(obj)
    return obj


def summary_markdown(e: dict[str, object]) -> str:
    verdict = e["verdict"]
    sc = e["session_classification"]
    rows = sc.get("rows", [])
    lines = [
        "# ibsrv wedge evidence summary",
        "",
        f"- generated_at: `{e['generated_at']}`",
        f"- operation: {e.get('operation') or '—'}",
        f"- wedge_evidence: **{verdict['wedge_evidence']}**",
        f"- foreign_sessions: **{verdict['foreign_sessions']}**",
        f"- safe_to_request_restart: **{verdict['safe_to_request_restart']}**",
        f"- io_progress: `{e['deltas'].get('io_progress')}`",
        f"- sample_interval_sufficient_for_5min_rule: `{verdict.get('sample_interval_sufficient_for_5min_rule')}`",
        "",
        "## sessions",
    ]
    if rows:
        for row in rows:
            lines.append(f"- `{row['class']}` app=`{row['app_id']}` user=`{row['user']}` session=`{row['session']}`")
    else:
        lines.append("- сеансы не получены или отсутствуют; см. evidence.json/session_probe.status")
    lines += ["", "## probes"]
    for name, probe in e["probes"].items():
        lines.append(f"- {name}: ok=`{probe.get('ok')}` status=`{probe.get('status')}` error=`{probe.get('error', '')}`")
    lines.append("")
    return "\n".join(lines)


def health(root: Path, timeout: int) -> dict[str, object]:
    c = cfg(root)
    headers = basic_header(str(c["user"]), str(c["password"]))
    base = f"http://localhost:{c['http_port']}"
    sess = session_probe(c, min(timeout, 20))
    result = {
        "schema": "ibsrv-health-v1",
        "generated_at": iso_now(),
        "db_server_status": collect_status(root),
        "http_root": http_json_or_status(base + "/", min(timeout, 15), headers),
        "mcp_health": http_json_or_status(base + "/hs/mcp/health", min(timeout, 20), headers),
        "mcp_version_get": mcp_call(c, "version_get", {}, min(timeout, 20)),
        "mcp_metadata_probe": mcp_call(c, "list_metadata_objects", {"metaType": "Catalogs", "maxItems": 1}, min(timeout, 30)),
        "admin_gateway_session_list": {k: v for k, v in sess.items() if k != "raw"},
    }
    result["ok"] = bool(
        result["http_root"].get("ok")
        and result["mcp_version_get"].get("ok")
        and result["mcp_metadata_probe"].get("ok")
        and sess.get("status") == "ok"
    )
    return redact_commands(result)


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def default_out(root: Path) -> Path:
    owner = os.environ.get("BB_THREAD_ID") or os.environ.get("BB_CHANGE") or "ibsrv-wedge"
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", owner)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return root / ".tmp" / safe / "ibsrv-wedge" / stamp


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only evidence/health helper для ibsrv wedge")
    parser.add_argument("action", choices=("evidence", "health"))
    parser.add_argument("--root", default=".", help="корень чекаута")
    parser.add_argument("--out", help="каталог evidence; default .tmp/<thread>/ibsrv-wedge/<timestamp>")
    parser.add_argument("--operation", default="", help="что выполнялось перед подозрением на wedge")
    parser.add_argument("--sample-interval", type=float, default=30.0, help="интервал двух CPU/I/O замеров, сек; >=300 для строгого 5-минутного критерия")
    parser.add_argument("--timeout", type=int, default=20, help="timeout probes/session list, сек")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.action == "evidence":
        out = Path(args.out).resolve() if args.out else default_out(root)
        evidence = collect_evidence(root, out, args.operation, args.sample_interval, args.timeout)
        print(json.dumps({"out": str(out), "verdict": evidence["verdict"]}, ensure_ascii=False, indent=2))
        return 0
    result = health(root, args.timeout)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
