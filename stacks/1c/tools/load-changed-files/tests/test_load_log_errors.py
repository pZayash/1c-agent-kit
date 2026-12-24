#!/usr/bin/env python3
"""Регрессия ложного «УСПЕХ»/ложного WARN загрузки (инциденты 09.12 и 23.12.2026).

Два класса ошибок:
1. ibcmd вернул rc=0 при проваленном импорте, а ошибки — только в логе
   (`[ERROR] …`, «… завершено с ошибкой») → нужен ненулевой код, не зелёный успех.
2. Ложный WARN «нет подтверждения успеха» на реальном логе ibcmd: в POSIX locale
   (`LANG`/`LC_ALL` пустые — как в агентской оболочке) MSYS2 grep 3.0 молча не
   матчит кириллицу в `[...]` и не фолдит её по `-i`; плюс CP866-лог,
   прочитанный как CP1251, превращается в мохнатку.

Тест режет НАСТОЯЩИЕ функции движка (`read_1c_log_text`, `ibcmd_check_log_errors`,
`dump_load_log`, `log_has_http_clients`) и гоняет их в POSIX locale (`LC_ALL=C`),
иначе баг класса 2 не воспроизводится и тест — фальшивая зелень.

Запуск:
    python harness/stacks/1c/tools/load-changed-files/tests/test_load_log_errors.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent / "load-changed-files.sh"

IB_IMPORT_OK = (
    "[INFO] Обновление конфигурации базы данных...\n"
    "[INFO] Проверка корректности метаданных...\n"
    "[INFO] Принятие изменений...\n"
    "[INFO] Создано поколение конфигурации: b10ff786c75cc43a8617d443ed19e2b400000000\n"
    "[INFO] Обновление конфигурации базы данных успешно завершено\n"
)
IB_ERROR_RU = "[INFO] Обновление конфигурации базы данных завершено с ошибкой\n"
# log() печатает уровень по-русски: «ПРЕДУПРЕЖДЕНИЕ».
WARN_MARK = "ПРЕДУПРЕЖДЕНИЕ"


def find_bash() -> str | None:
    """Git Bash на Windows, а не WSL-лаунчер System32/WindowsApps."""
    candidates: list[str] = []
    override = os.environ.get("HARNESS_BASH")
    if override:
        candidates.append(override)
    if os.name == "nt":
        for base in (
            os.environ.get("ProgramFiles", r"C:\Program Files"),
            os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ):
            if not base:
                continue
            candidates.extend(
                str(Path(base) / rel)
                for rel in (
                    "Git/bin/bash.exe",
                    "Git/usr/bin/bash.exe",
                    "Programs/Git/bin/bash.exe",
                )
            )
        which = shutil.which("bash")
        if which and "system32" not in which.lower() and "windowsapps" not in which.lower():
            candidates.append(which)
    else:
        which = shutil.which("bash")
        if which:
            candidates.append(which)
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def extract_function(source: str, name: str) -> str:
    lines = source.splitlines()
    start = next(
        (i for i, line in enumerate(lines) if line.startswith(f"{name}()")),
        None,
    )
    if start is None:
        raise AssertionError(f"функция {name} не найдена в {ENGINE}")
    depth = 0
    out: list[str] = []
    for line in lines[start:]:
        out.append(line)
        depth += line.count("{") - line.count("}")
        if depth <= 0 and line.strip() == "}":
            break
    if depth != 0:
        raise AssertionError(f"не удалось вырезать функцию {name}")
    return "\n".join(out)


def encode(text: str, encoding: str) -> bytes:
    if encoding == "utf-8":
        return text.encode("utf-8")
    if encoding == "cp866":
        return text.encode("cp866")
    if encoding == "cp1251":
        return text.encode("cp1251")
    if encoding == "utf-16le":
        return b"\xff\xfe" + text.encode("utf-16-le")
    raise AssertionError(f"неизвестная кодировка {encoding}")


def main() -> int:
    bash = find_bash()
    if not bash:
        print("SKIP: bash не найден (нужен Git Bash на Windows или bash на *nix)")
        return 0
    source = ENGINE.read_text(encoding="utf-8")
    funcs = "\n".join(
        extract_function(source, name)
        for name in (
            "log",
            "read_1c_log_text",
            "dump_load_log",
            "ibcmd_check_log_errors",
            "log_has_http_clients",
        )
    )
    failures = 0
    # POSIX locale — как в агентской оболочке (там баг и проявляется).
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    env.pop("LC_CTYPE", None)

    with tempfile.TemporaryDirectory(prefix="load-log-test-") as tmp:
        tmp_dir = Path(tmp)
        runner = tmp_dir / "runner.sh"
        runner.write_text(
            "#!/usr/bin/env bash\n"
            f"{funcs}\n"
            'mode="$1"; shift\n'
            'if [[ "$mode" == "conflict" ]]; then\n'
            '    log_has_http_clients "$1"; rc=$?\n'
            '    printf "kind=%s rc=%s\\n" "$LOG_CONFLICT_KIND" "$rc"\n'
            "    exit 0\n"
            "fi\n"
            'ibcmd_check_log_errors "$1" "test-label" "$2" "${3:-true}"\n',
            encoding="utf-8",
        )

        def run(args: list[str]) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [bash, runner.as_posix(), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                env=env,
            )

        def case(
            name: str,
            rc: int,
            log_text: str,
            warn: str,
            expected_rc: int,
            expected_out: str | None = None,
            forbidden_out: str | None = None,
            encoding: str = "utf-8",
        ) -> None:
            nonlocal failures
            log_file = tmp_dir / f"{name}.log"
            log_file.write_bytes(encode(log_text, encoding))
            proc = run(["check", str(rc), log_file.as_posix(), warn])
            out = proc.stdout + proc.stderr
            ok = proc.returncode == expected_rc
            if expected_out is not None and expected_out not in out:
                ok = False
            if forbidden_out is not None and forbidden_out in out:
                ok = False
            if ok:
                print(f"ok   {name}")
            else:
                failures += 1
                print(
                    f"FAIL {name}: rc={proc.returncode} (ожидали {expected_rc}), "
                    f"out={out!r}"
                )

        def conflict_case(
            name: str,
            log_text: str,
            expected_kind: str,
            encoding: str = "utf-8",
        ) -> None:
            nonlocal failures
            log_file = tmp_dir / f"{name}.log"
            log_file.write_bytes(encode(log_text, encoding))
            proc = run(["conflict", log_file.as_posix()])
            out = proc.stdout + proc.stderr
            ok = f"kind={expected_kind} " in out
            if ok:
                print(f"ok   {name}")
            else:
                failures += 1
                print(f"FAIL {name}: ожидали kind={expected_kind}, out={out!r}")

        # ── ошибки в логе при rc=0 ──────────────────────────────────────────
        case(
            "rc0_error_in_log_fails",
            0,
            "[ERROR] Неверный путь к данным\n",
            "true",
            1,
            "НЕУСПЕШЕН",
        )
        case(
            "rc0_completed_with_errors_fails",
            0,
            "Import completed with errors\n",
            "true",
            1,
            "НЕУСПЕШЕН",
        )
        case(
            "rc0_error_cyrillic_utf8_fails",
            0,
            IB_ERROR_RU,
            "true",
            1,
            "НЕУСПЕШЕН",
        )
        case(
            "rc0_error_cyrillic_cp866_fails",
            0,
            IB_ERROR_RU,
            "true",
            1,
            "НЕУСПЕШЕН",
            encoding="cp866",
        )
        case(
            "rc0_error_cyrillic_cp1251_fails",
            0,
            IB_ERROR_RU,
            "true",
            1,
            "НЕУСПЕШЕН",
            encoding="cp1251",
        )
        case(
            "nonzero_rc_preserved",
            2,
            "Операция успешно завершена\n",
            "true",
            2,
        )
        # ── успех: без ложного WARN в любой кодировке ───────────────────────
        case(
            "success_ibcmd_utf8_no_warning",
            0,
            IB_IMPORT_OK,
            "true",
            0,
            forbidden_out=WARN_MARK,
        )
        case(
            "success_legacy_phrase_no_warning",
            0,
            "Операция успешно завершена\n",
            "true",
            0,
            forbidden_out=WARN_MARK,
        )
        case(
            "success_ibcmd_cp866_no_warning",
            0,
            IB_IMPORT_OK,
            "true",
            0,
            forbidden_out=WARN_MARK,
            encoding="cp866",
        )
        case(
            "success_ibcmd_cp1251_no_warning",
            0,
            IB_IMPORT_OK,
            "true",
            0,
            forbidden_out=WARN_MARK,
            encoding="cp1251",
        )
        case(
            "success_ibcmd_utf16le_no_warning",
            0,
            IB_IMPORT_OK,
            "true",
            0,
            forbidden_out=WARN_MARK,
            encoding="utf-16le",
        )
        # ── пустой лог: designer без проверки успеха ────────────────────────
        case(
            "empty_log_designer_no_warn",
            0,
            "",
            "false",
            0,
            forbidden_out=WARN_MARK,
        )
        case(
            "empty_log_designer_no_warn_true",
            0,
            "",
            "true",
            0,
            forbidden_out=WARN_MARK,
        )
        # ── WARN: неизвестный формат — печатаем хвост лога ──────────────────
        case(
            "unrecognized_log_ibcmd_warns",
            0,
            "some output without confirmation\nпоследняя-строка-маркер\n",
            "true",
            0,
            WARN_MARK,
        )
        case(
            "warn_prints_log_tail",
            0,
            "первая-строка-шум\nпоследняя-строка-маркер\n",
            "true",
            0,
            "последняя-строка-маркер",
        )
        # ── классификация конфликта сеансов (лог UpdateDB) ──────────────────
        conflict_case("conflict_http_utf8", "Работающие по HTTP клиенты: 3\n", "http")
        conflict_case(
            "conflict_http_cp866",
            "Сеанс: Работающие по HTTP клиенты: 3\n",
            "http",
            encoding="cp866",
        )
        conflict_case(
            "conflict_lock_cyrillic_upper",
            "Исключительная блокировка установлена\n",
            "lock",
        )
        conflict_case(
            "conflict_lock_cyrillic_tooltip",
            "Активные сеансы: 2\n",
            "lock",
        )
        conflict_case("conflict_none", "Обновление завершено\n", "")

    print(f"\n{failures} failures")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
