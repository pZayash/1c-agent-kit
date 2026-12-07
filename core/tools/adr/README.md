# tools/adr — инструментарий ADR

Работа с Architecture Decision Records у потребителя (`docs/adr/`).
Формат файлов: [ADR-FORMAT.md](../../docs/ai/ADR-FORMAT.md).
Монтируется потребителю как `tools/adr/` (kit-layout, core-tools).

## Модель supersession

Принятый ADR иммутабелен. Отмена решения — новый ADR с полем
`**Supersedes:** ADR-YYMMDD-XX`. Действующее множество (in-force)
выводится обходом графа: `accepted` минус цели `Supersedes` от accepted
ADR. Legacy `Status: superseded by ADR-X` читается как ребро `X → этот`.

## Команды

Из корня репозитория потребителя (корень = ближайший `docs/adr/` вверх
от cwd или `--root`):

```bash
python tools/adr/adr.py in-force      # действующие ADR (для гейта design)
python tools/adr/adr.py graph         # цепочки supersession
python tools/adr/adr.py index --write # регенерация таблицы в docs/adr/README.md
python tools/adr/next_id.py --slug x  # следующий ADR-YYMMDD-XX
python tools/adr/check.py             # статические проверки
python tools/adr/check.py --diff      # + правки принятых ADR (exit!=0 при error)
python tools/adr/test_adr.py          # регрессионные тесты
```

## Коды check.py

| Код | Severity | Что |
| --- | --- | --- |
| ADR001 | warning | имя файла не `YYMMDD-XX-slug.md` |
| ADR002 | warning | дубликат ID |
| ADR003 | warning | ссылка `ADR-YYMMDD-XX` без файла |
| ADR004 | warning | legacy id (`ADR-000N`, `docs/adr/000N-…`) |
| ADR005 | error | правка принятого ADR (HEAD status ≠ proposed), только `--diff` |
| ADR006 | error | `Supersedes:` на несуществующий ID |
| ADR007 | error | цикл Supersedes / два ADR supersede одну цель / self-supersede |
| ADR008 | warning | legacy `Status: superseded by` — перенести в `Supersedes:` нового |
| ADR009 | warning | индекс README рассинхронизирован / битые маркеры (`adr index --write`) |
| ADR010 | warning | файл не читается или нет `**Status:**` в шапке — freeze-защита не работает |
| ADR011 | warning | `**Supersedes:**` объявлен, но ADR-YYMMDD-XX не распознан — ребро потеряно |
| ADR012 | warning | `**ID:**` в шапке не совпадает с именем файла |

Exit code: `1` только с `--diff` при наличии error-находок; без `--diff`
всегда `0` (warning-only поведение для check-all).

## Индекс README

Таблица генерируется между маркерами `<!-- adr-index:start -->` /
`<!-- adr-index:end -->`. Колонка Status — derived (вычисленная), не
копия поля файла.
