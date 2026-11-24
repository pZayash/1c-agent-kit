#!/usr/bin/env python3
"""ADR supersession-граф: in-force множество, цепочки, регенерация индекса.

Модель (канон: core/docs/ai/ADR-FORMAT.md):
- принятый ADR иммутабелен;
- отмена решения — новый ADR с полем `**Supersedes:** ADR-YYMMDD-XX`;
- in-force = accepted − {цели Supersedes от accepted ADR};
- legacy `Status: superseded by ADR-X` читается как ребро X → этот файл.

Запуск из корня репозитория:

    python tools/adr/adr.py in-force
    python tools/adr/adr.py graph
    python tools/adr/adr.py index --write
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

FILENAME_RE = re.compile(r"^(\d{6})-(\d{2})-(.+)\.md$", re.IGNORECASE)
FIELD_RE = re.compile(r"^\s*\*\*\s*(ID|Status|Supersedes)\s*:\s*\*\*\s*(.+?)\s*$",
                      re.IGNORECASE)
ANY_FIELD_RE = re.compile(r"^\s*\*\*[^*\n]+:\*\*")
ADR_REF_RE = re.compile(r"ADR-(\d{6})-(\d{2})", re.IGNORECASE)
LEGACY_SUPERSEDED_RE = re.compile(r"superseded\s+by\s+\[?ADR-(\d{6})-(\d{2})", re.IGNORECASE)
HEADER_SCAN_LINES = 60
INDEX_START = "<!-- adr-index:start -->"
INDEX_END = "<!-- adr-index:end -->"


def find_root(start: Path | None = None) -> Path | None:
    """Ближайший каталог с docs/adr/ вверх от start; не выходит за границу репо."""
    cur = (start or Path.cwd()).resolve()
    for cand in (cur, *cur.parents):
        if (cand / "docs" / "adr").is_dir():
            return cand
        if (cand / ".git").exists():
            break
    return None


def adr_dir(root: Path) -> Path:
    return root / "docs" / "adr"


def short_id(match: re.Match) -> str:
    return f"{match.group(1)}-{match.group(2)}"


def parse_header(lines: list[str]) -> dict:
    """Поля шапки ADR.

    Шапка — непрерывный блок в начале файла: `# Заголовок`, пустые строки и
    строки `**Поле:** значение`. Первый посторонний контент (`---`, `##`,
    списки, код-блоки, проза) завершает шапку — тело не парсится."""
    out: dict = {
        "title": "",
        "id": None,
        "status": None,
        "supersedes": [],
        "status_declared": False,
        "supersedes_declared": False,
    }
    for line in lines[:HEADER_SCAN_LINES]:
        s = line.strip()
        if not s:
            continue
        if not out["title"] and s.startswith("# "):
            out["title"] = s[2:].strip()
            continue
        m = FIELD_RE.match(line)
        if m:
            field, value = m.group(1).lower(), m.group(2).strip().rstrip("*").strip()
            if field == "id":
                m_id = ADR_REF_RE.search(value)
                out["id"] = short_id(m_id) if m_id else value
            elif field == "status":
                out["status"] = value
                out["status_declared"] = True
            elif field == "supersedes":
                out["supersedes_declared"] = True
                out["supersedes"] += [short_id(r) for r in ADR_REF_RE.finditer(value)]
            continue
        if ANY_FIELD_RE.match(line):
            continue
        break
    return out


class Adr:
    """Распарсенная шапка ADR-файла."""

    def __init__(self, path: Path, sid: str, slug: str) -> None:
        self.path = path
        self.id = sid          # YYMMDD-XX
        self.slug = slug
        self.title = ""
        self.id_field: str | None = None
        self.status = "proposed"
        self.status_declared = False
        self.supersedes: list[str] = []
        self.supersedes_declared = False
        self.legacy_superseded_by: str | None = None
        self.unreadable = False
        self._parse()

    @property
    def ref(self) -> str:
        return f"ADR-{self.id}"

    @property
    def accepted(self) -> bool:
        return self.status.lower().startswith("accepted")

    def _parse(self) -> None:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            self.unreadable = True
            return
        h = parse_header(lines)
        self.title = h["title"]
        self.id_field = h["id"]
        self.status = h["status"] or "proposed"
        self.status_declared = h["status_declared"]
        self.supersedes = h["supersedes"]
        self.supersedes_declared = h["supersedes_declared"]
        leg = LEGACY_SUPERSEDED_RE.search(self.status)
        if leg:
            self.legacy_superseded_by = short_id(leg)


def load(adr: Path) -> list[Adr]:
    """Все валидно названные ADR из каталога."""
    out: list[Adr] = []
    if not adr.is_dir():
        return out
    for path in sorted(adr.iterdir()):
        if not path.is_file() or path.name == "README.md":
            continue
        m = FILENAME_RE.match(path.name)
        if not m:
            continue
        out.append(Adr(path, short_id(m), m.group(3)))
    return out


def edges(records: list[Adr]) -> dict[str, list[str]]:
    """Рёбра supersession: source_id → [target_id] (dedup). Legacy-фолбэк."""
    result: dict[str, list[str]] = {}
    for r in records:
        for t in r.supersedes:
            result.setdefault(r.id, []).append(t)
        if r.legacy_superseded_by:
            # «этот superseded by X» = ребро X → этот
            result.setdefault(r.legacy_superseded_by, []).append(r.id)
    return {src: sorted(set(targets)) for src, targets in result.items()}


def in_force(records: list[Adr]) -> list[Adr]:
    """Действующие: accepted, не убитые Supersedes-ребром от accepted ADR."""
    by_id = {r.id: r for r in records}
    graph = edges(records)
    killed = {
        t
        for src, targets in graph.items()
        if by_id.get(src) and by_id[src].accepted
        for t in targets
    }
    return [r for r in records if r.accepted and r.id not in killed]


def _existing_kratko(text: str) -> dict[str, str]:
    """ID → «Кратко» из текущей таблицы README (сохранение ручных описаний)."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        m = ADR_REF_RE.search(line)
        if not m:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 4 and cells[3] and cells[3] not in ("…", "Кратко"):
            out[short_id(m)] = cells[3]
    return out


def index_table(records: list[Adr], preserve: dict[str, str] | None = None) -> str:
    """Markdown-таблица индекса с derived-статусами."""
    preserve = preserve or {}
    graph = edges(records)
    reverse: dict[str, list[str]] = {}
    for src, targets in graph.items():
        for t in targets:
            reverse.setdefault(t, []).append(src)
    accepted_src = {r.id for r in records if r.accepted}

    lines = [
        "| ID | Файл | Status | Кратко |",
        "| --- | --- | --- | --- |",
    ]
    for r in records:
        sup_by = [s for s in reverse.get(r.id, [])
                  if s in accepted_src and s != r.id]
        if sup_by:
            status = f"superseded by ADR-{sorted(sup_by)[0]} (derived)"
        else:
            status = r.status
        title = preserve.get(r.id) or r.title or "…"
        lines.append(f"| ADR-{r.id} | `{r.path.name}` | {status} | {title} |")
    return "\n".join(lines)


def cmd_in_force(root: Path) -> int:
    for r in in_force(load(adr_dir(root))):
        print(f"ADR-{r.id}\t{r.path.name}\t{r.title}")
    return 0


def cmd_graph(root: Path) -> int:
    records = load(adr_dir(root))
    graph = edges(records)
    by_id = {r.id: r for r in records}
    active = {s for s in graph if by_id.get(s) and by_id[s].accepted}
    legacy_pairs = {
        (r.legacy_superseded_by, r.id) for r in records if r.legacy_superseded_by
    }
    killed = {r.id for r in records if r.accepted} - {r.id for r in in_force(records)}
    for src in sorted(graph):
        if src not in by_id:
            mark = "  (источник отсутствует в каталоге)"
        elif src not in active:
            mark = "  (pending: source not accepted)"
        else:
            mark = ""
        for t in sorted(set(graph[src])):
            explicit = t in by_id[src].supersedes if src in by_id else False
            kind = "  ~(legacy)~" if (src, t) in legacy_pairs and not explicit else ""
            dead = "  (superseded)" if t in killed else ""
            print(f"ADR-{src} --Supersedes--> ADR-{t}{mark}{kind}{dead}")
    live = {r.id for r in in_force(records)}
    if live:
        print("\nin-force: " + ", ".join(f"ADR-{i}" for i in sorted(live)))
    else:
        print("\nin-force: (пусто)")
    return 0


def cmd_index(root: Path, write: bool) -> int:
    d = adr_dir(root)
    readme = d / "README.md"
    block = f"{INDEX_START}\n\n{index_table(load(d))}\n\n{INDEX_END}"
    if not readme.is_file():
        if not write:
            print(f"нет {readme}", file=sys.stderr)
            return 2
        d.mkdir(parents=True, exist_ok=True)
        readme.write_text(f"# Architecture Decision Records (ADR)\n\n{block}\n",
                          encoding="utf-8", newline="\n")
        print(f"created {readme}")
        return 0
    text = readme.read_text(encoding="utf-8")
    block = f"{INDEX_START}\n\n{index_table(load(d), _existing_kratko(text))}\n\n{INDEX_END}"
    has_start, has_end = INDEX_START in text, INDEX_END in text
    if has_start and has_end:
        pre = text.split(INDEX_START)[0]
        post = text.split(INDEX_END, 1)[1]
        new = pre + block + post
    elif has_start:
        # Висячий start без end — заменяем маркер целым блоком.
        new = text.replace(INDEX_START, block, 1)
    elif has_end:
        new = text.replace(INDEX_END, block, 1)
    elif re.search(r"^##\s+Индекс\s*$", text, re.MULTILINE):
        # Вставка после заголовка «## Индекс» (до его содержимого).
        new = re.sub(r"(^##\s+Индекс\s*\n)",
                     lambda m: m.group(1) + "\n" + block + "\n", text, count=1,
                     flags=re.MULTILINE)
    else:
        new = text.rstrip() + "\n\n" + block + "\n"
    if not write:
        print(new, end="")
        return 0
    if new == text:
        print("index: без изменений")
        return 0
    readme.write_text(new, encoding="utf-8", newline="\n")
    print(f"updated {readme}")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description="ADR supersession-граф")
    p.add_argument("--root", help="корень репозитория (иначе ищется docs/adr вверх от cwd)")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=argparse.SUPPRESS,
                        help="корень репозитория")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("in-force", parents=[common], help="действующие ADR")
    sub.add_parser("graph", parents=[common], help="цепочки supersession")
    pi = sub.add_parser("index", parents=[common],
                        help="индекс README: печать или --write")
    pi.add_argument("--write", action="store_true")
    args = p.parse_args(argv)

    root = Path(args.root).resolve() if args.root else find_root()
    if not root:
        print("error: не найден docs/adr/ вверх от cwd (или передайте --root)", file=sys.stderr)
        return 2
    if args.cmd == "in-force":
        return cmd_in_force(root)
    if args.cmd == "graph":
        return cmd_graph(root)
    return cmd_index(root, args.write)


if __name__ == "__main__":
    raise SystemExit(main())
