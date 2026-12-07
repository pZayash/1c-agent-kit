#!/usr/bin/env python3
"""Следующий свободный ID ADR (формат ADR-YYMMDD-XX).

Запуск из корня репозитория:

    python tools/adr/next_id.py
    python tools/adr/next_id.py --slug my-decision
    python tools/adr/next_id.py --date 260713
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adr  # noqa: E402

FILENAME_RE = adr.FILENAME_RE


def today_yymmdd() -> str:
    return date.today().strftime("%y%m%d")


def max_seq_for_day(a_dir: Path, day: str) -> int:
    highest = 0
    if not a_dir.is_dir():
        return highest
    for path in a_dir.iterdir():
        if not path.is_file():
            continue
        match = FILENAME_RE.match(path.name)
        if match and match.group(1) == day:
            highest = max(highest, int(match.group(2)))
    return highest


def next_id(a_dir: Path, day: str | None = None) -> tuple[str, str, str]:
    """Возвращает (ADR-YYMMDD-XX, YYMMDD-XX, day)."""
    yymmdd = day or today_yymmdd()
    if not re.fullmatch(r"\d{6}", yymmdd):
        raise ValueError(f"дата должна быть YYMMDD, получено: {yymmdd!r}")
    seq = max_seq_for_day(a_dir, yymmdd) + 1
    if seq > 99:
        raise RuntimeError(f"за день {yymmdd} уже 99 ADR — смените дату или почистите каталог")
    xx = f"{seq:02d}"
    short = f"{yymmdd}-{xx}"
    return f"ADR-{short}", short, yymmdd


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Следующий свободный ADR-YYMMDD-XX")
    parser.add_argument("--root", help="корень репозитория")
    parser.add_argument("--adr-dir", help="путь к каталогу ADR (иначе <root>/docs/adr)")
    parser.add_argument("--date", metavar="YYMMDD", help="Дата создания (по умолчанию сегодня)")
    parser.add_argument("--slug", metavar="SLUG",
                        help="Если задан — печатает рекомендуемый путь docs/adr/YYMMDD-XX-slug.md")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve() if args.root else (adr.find_root() or Path.cwd())
    a_dir = Path(args.adr_dir).resolve() if args.adr_dir else root / "docs" / "adr"

    try:
        full_id, short, _ = next_id(a_dir, args.date)
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(full_id)
    if args.slug:
        slug = args.slug.strip().lstrip("-")
        try:
            shown = a_dir.relative_to(root)
        except ValueError:
            shown = a_dir
        print(f"{str(shown).replace(chr(92), '/')}/{short}-{slug}.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
