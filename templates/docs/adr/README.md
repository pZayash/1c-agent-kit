# Architecture Decision Records (ADR)

Каталог коротких записей о необратимых и неочевидных архитектурных решениях.

Формат: [harness/core/docs/ai/ADR-FORMAT.md](../../harness/core/docs/ai/ADR-FORMAT.md).

## Индекс

Таблица регенерируется `python tools/adr/adr.py index --write`
(derived-статусы; не править вручную между маркерами).

<!-- adr-index:start -->

| ID | Файл | Status | Кратко |
| --- | --- | --- | --- |

<!-- adr-index:end -->

## Когда появляется файл

В [/explore](../../.cursor/skills/explore/SKILL.md) — лениво, все критерии
из ADR-FORMAT.

## Именование и supersession

`YYMMDD-XX-slug.md`, ссылка `ADR-YYMMDD-XX`. ID стабилен.

Принятый ADR иммутабелен: отмена решения — новый ADR с полем
`**Supersedes:** ADR-…`, старый файл не правится. Действующие —
`python tools/adr/adr.py in-force`.
