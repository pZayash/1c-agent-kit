#!/usr/bin/env python3
"""Проверка ссылок, имён и supersession-графа ADR.

Проверяет:
- имена файлов в docs/adr/ (кроме README.md) → YYMMDD-XX-slug.md     ADR001 warn
- дубликаты YYMMDD-XX                                                 ADR002 warn
- ссылки ADR-YYMMDD-XX резолвятся в docs/adr/                         ADR003 warn
- legacy id: ADR-000N, «ADR Имя YYMMDD», docs/adr/000N-…              ADR004 warn
- правка принятого ADR в git-диффе (только --diff)                    ADR005 FAIL
- Supersedes: → несуществующий ID                                     ADR006 FAIL
- цикл / два ADR supersede одну цель / self-supersede                 ADR007 FAIL
- legacy `Status: superseded by` (перенести в Supersedes: нового)     ADR008 warn
- рассинхрон/битые маркеры индекса docs/adr/README.md                 ADR009 warn
- файл не читается или нет `**Status:**` — статус неизвестен          ADR010 warn
- `**Supersedes:**` объявлен, но ID не распознан                      ADR011 warn
- `**ID:**` в шапке не совпадает с именем файла                       ADR012 warn

Вывод (одна находка — строка):

    path:line: warning CODE: message
    path:line: error CODE: message

Корень: ищется docs/adr/ вверх от cwd или --root/--adr-dir.
--diff: сверка с git HEAD (правки принятых ADR), exit != 0 при error.

Запуск:

    python tools/adr/check.py
    python tools/adr/check.py src/... docs/...
    python tools/adr/check.py --diff
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adr  # noqa: E402

FILENAME_RE = adr.FILENAME_RE
CANON_REF_RE = re.compile(r"\bADR-(\d{6})-(\d{2})\b")
LEGACY_NUM_RE = re.compile(r"\bADR-0*(\d{1,3})\b")
LEGACY_NAME_RE = re.compile(r"ADR\s+\S+\s+(\d{6})\b")
LEGACY_PATH_RE = re.compile(r"docs/adr/0+\d+-")

SKIP_SCAN_PREFIXES = (
    "specs/changes/archive/",
    "openspec/changes/archive/",
)
_extra_skip: tuple[str, ...] = ()

SEVERITY = {
    "ADR005": "error",
    "ADR006": "error",
    "ADR007": "error",
}

_findings: list[str] = []


def emit(path: str, line: int | None, code: str, message: str) -> None:
    loc = f"{path}:{line}" if line is not None else path
    sev = SEVERITY.get(code, "warning")
    line_out = f"{loc}: {sev} {code}: {message}"
    _findings.append(line_out)
    print(line_out)


def _norm(path: str) -> str:
    return path.replace("\\", "/")


def _rel(path: Path, root: Path) -> str:
    try:
        return _norm(str(path.relative_to(root)))
    except ValueError:
        return _norm(str(path))


def load_catalog(adr_dir: Path, root: Path) -> dict[str, list[Path]]:
    """ID short (YYMMDD-XX) → список файлов. Сайд-эффект: ADR001/002."""
    by_id: dict[str, list[Path]] = {}
    if not adr_dir.is_dir():
        return by_id
    for path in sorted(adr_dir.iterdir()):
        if not path.is_file() or path.name == "README.md":
            continue
        if path.suffix.lower() != ".md":
            continue
        match = FILENAME_RE.match(path.name)
        if not match:
            emit(_rel(path, root), None, "ADR001", "имя не YYMMDD-XX-slug.md")
            continue
        short = f"{match.group(1)}-{match.group(2)}"
        by_id.setdefault(short, []).append(path)
    for short, paths in sorted(by_id.items()):
        if len(paths) > 1:
            names = ", ".join(p.name for p in paths)
            emit(_rel(adr_dir, root), None, "ADR002", f"дубликат ID {short}: {names}")
    return by_id


def should_scan(path: str) -> bool:
    p = _norm(path)
    if any(p.startswith(prefix) for prefix in (*SKIP_SCAN_PREFIXES, *_extra_skip)):
        return False
    return p.endswith((".md", ".bsl", ".txt"))


def scan_file(path: Path, root: Path, catalog: dict[str, list[Path]]) -> None:
    rel = _rel(path, root)
    if not should_scan(rel):
        return
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        emit(rel, None, "ADR003", f"не прочитать файл: {exc}")
        return

    for line_no, line in enumerate(text.splitlines(), start=1):
        for match in CANON_REF_RE.finditer(line):
            short = f"{match.group(1)}-{match.group(2)}"
            if short not in catalog:
                emit(rel, line_no, "ADR003",
                     f"нет файла docs/adr/{short}-*.md для ADR-{short}")

        if re.search(r"\bFormerly\b", line, re.IGNORECASE):
            continue

        for match in LEGACY_NUM_RE.finditer(line):
            raw = match.group(0)
            if re.fullmatch(r"ADR-\d{6}-\d{2}", raw):
                continue
            emit(rel, line_no, "ADR004",
                 f"legacy id {raw!r} — замените на ADR-YYMMDD-XX")

        for match in LEGACY_NAME_RE.finditer(line):
            emit(rel, line_no, "ADR004",
                 f"legacy «ADR <имя> {match.group(1)}» — замените на ADR-{match.group(1)}-XX")

        if LEGACY_PATH_RE.search(line):
            emit(rel, line_no, "ADR004",
                 "legacy путь docs/adr/000N-… — используйте YYMMDD-XX-slug.md")


def check_graph(records: list[adr.Adr], root: Path) -> None:
    """Граф + шапки: ADR006/007 (FAIL), ADR008/010/011/012 (WARN)."""
    by_id = {r.id: r for r in records}
    graph = adr.edges(records)
    reverse: dict[str, list[str]] = {}
    for src, targets in graph.items():
        for t in targets:
            reverse.setdefault(t, []).append(src)

    for r in records:
        rel = _rel(r.path, root)
        if r.unreadable:
            emit(rel, None, "ADR010",
                 "файл не читается — статус неизвестен, freeze-защита не работает")
            continue
        if not r.status_declared:
            emit(rel, None, "ADR010",
                 "нет `**Status:**` в шапке — статус считается proposed, "
                 "freeze-защита не работает")
        if r.supersedes_declared and not r.supersedes:
            emit(rel, None, "ADR011",
                 "`**Supersedes:**` объявлен, но ADR-YYMMDD-XX не распознан — "
                 "ребро потеряно")
        if r.id_field and r.id_field != r.id:
            emit(rel, None, "ADR012",
                 f"`**ID:**` ({r.id_field}) ≠ имени файла (ADR-{r.id})")
        if r.legacy_superseded_by:
            src = by_id.get(r.legacy_superseded_by)
            if src is None:
                emit(rel, None, "ADR006",
                     f"legacy `superseded by ADR-{r.legacy_superseded_by}` — "
                     "нет такого файла")
            elif r.id not in src.supersedes:
                emit(rel, None, "ADR008",
                     f"legacy `Status: superseded by ADR-{r.legacy_superseded_by}` — "
                     f"зафиксируйте `Supersedes: ADR-{r.id}` в ADR-{r.legacy_superseded_by} "
                     f"(разовая нормализация, по согласованию)")
        for t in r.supersedes:
            if t not in by_id:
                emit(rel, None, "ADR006", f"Supersedes: ADR-{t} — нет такого файла")
            if t == r.id:
                emit(rel, None, "ADR007", "Supersedes: на самого себя")

    for target, srcs in reverse.items():
        uniq = sorted(set(srcs))
        if len(uniq) > 1:
            emit(_rel(by_id[target].path, root) if target in by_id else f"ADR-{target}",
                 None, "ADR007",
                 f"несколько ADR supersede ADR-{target}: "
                 + ", ".join(f"ADR-{s}" for s in uniq))

    # Циклы через Supersedes (self-loop уже отловлен выше).
    for start in graph:
        seen, stack, cur = set(), [start], start
        while stack:
            cur = stack.pop()
            for nxt in graph.get(cur, []):
                if nxt == cur:
                    continue
                if nxt == start:
                    emit(_rel(by_id[start].path, root) if start in by_id else f"ADR-{start}",
                         None, "ADR007", f"цикл Supersedes через ADR-{start}")
                    stack.clear()
                    break
                if nxt not in seen and nxt in by_id:
                    seen.add(nxt)
                    stack.append(nxt)


def check_index(adr_dir: Path, root: Path) -> None:
    """ADR009: индекс README рассинхронизирован с файлами."""
    readme = adr_dir / "README.md"
    if not readme.is_file():
        return
    try:
        text = readme.read_text(encoding="utf-8")
    except OSError as exc:
        emit(_rel(readme, root), None, "ADR009", f"не прочитать README: {exc}")
        return
    n_start, n_end = text.count(adr.INDEX_START), text.count(adr.INDEX_END)
    if n_start != 1 or n_end != 1:
        emit(_rel(readme, root), None, "ADR009",
             f"маркеры adr-index: start×{n_start}, end×{n_end} (нужно по одному) — "
             "обновите шаблон или запустите `adr index --write`")
        return
    have = text.split(adr.INDEX_START, 1)[1].split(adr.INDEX_END, 1)[0].strip()
    want = adr.index_table(adr.load(adr_dir), adr._existing_kratko(text)).strip()
    if have != want:
        emit(_rel(readme, root), None, "ADR009",
             "таблица индекса устарела — `adr index --write`")


def check_diff(root: Path, a_dir: Path) -> None:
    """ADR005: правка/удаление/ренейм принятого ADR.

    Frozen = любой HEAD-статус ≠ proposed. Видит только незакоммиченное
    (pre-commit гейт), не историю — коммитнутое не проверяется."""
    try:
        rel_dir = _norm(str(a_dir.relative_to(root))) + "/"
    except ValueError:
        rel_dir = _norm(str(a_dir)) + "/"
    try:
        out = subprocess.run(
            ["git", "-c", "core.quotepath=false", "status", "--porcelain",
             "--", rel_dir],
            cwd=root, capture_output=True, text=True, check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        emit(rel_dir, None, "ADR005", f"git status недоступен: {exc}")
        return
    for line in out.splitlines():
        if len(line) < 4:
            continue
        status, raw_path = line[:2], line[3:].strip()
        if status == "??" or not any(c in status for c in "MDR"):
            continue
        # Ренейм: 'R  old -> new' — замороженным мог быть старый путь.
        path = raw_path.split(" -> ")[0].strip('"')
        if path.endswith("README.md") or not path.endswith(".md"):
            continue
        try:
            head = subprocess.run(
                ["git", "show", f"HEAD:{path}"],
                cwd=root, capture_output=True, text=True, check=True,
            ).stdout
        except subprocess.CalledProcessError:
            continue
        # Та же модель шапки, что у adr.py — иначе freeze-парсер расходится.
        h = adr.parse_header(head.splitlines())
        head_status = (h["status"] or "proposed").lower()
        if not h["status_declared"]:
            emit(_norm(path), None, "ADR005",
                 f"правка ADR со статусом без `**Status:**` в HEAD шапке — "
                 "замороженность не определить")
        elif not head_status.startswith("proposed"):
            emit(_norm(path), None, "ADR005",
                 f"правка принятого ADR (HEAD status: {head_status}) — файл заморожен; "
                 "отмена только новым ADR с Supersedes:")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="Проверка ADR")
    parser.add_argument("files", nargs="*",
                        help="Файлы для сканирования ссылок (по умолчанию — только docs/adr)")
    parser.add_argument("--root", help="корень репозитория")
    parser.add_argument("--adr-dir", help="путь к каталогу ADR (иначе <root>/docs/adr)")
    parser.add_argument("--diff", action="store_true",
                        help="сверка с git HEAD: правки принятых ADR → error, exit!=0")
    parser.add_argument("--skip-prefix", action="append", default=[],
                        help="префикс пути для пропуска сканирования (repeatable)")
    args = parser.parse_args(argv)

    global _extra_skip
    _extra_skip = tuple(_norm(p) for p in args.skip_prefix)

    root = Path(args.root).resolve() if args.root else adr.find_root()
    if not root:
        root = Path.cwd()
    a_dir = Path(args.adr_dir).resolve() if args.adr_dir else root / "docs" / "adr"

    catalog = load_catalog(a_dir, root)

    records = adr.load(a_dir)
    check_graph(records, root)
    check_index(a_dir, root)
    if args.diff:
        check_diff(root, a_dir)

    targets: list[Path] = []
    if args.files:
        for raw in args.files:
            p = Path(raw)
            if not p.is_absolute():
                p = root / p
            if p.is_file():
                targets.append(p)
    elif a_dir.is_dir():
        targets.extend(
            p for p in sorted(a_dir.iterdir()) if p.is_file() and p.suffix.lower() == ".md"
        )

    for p in targets:
        scan_file(p, root, catalog)

    has_error = any(": error " in f for f in _findings)
    return 1 if args.diff and has_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
