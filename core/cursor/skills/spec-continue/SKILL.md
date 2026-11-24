---
name: spec-continue
description: Continue a spec change by creating the next missing artifact (one per invocation). Use when the user wants staged artifact creation, to continue a change after proposal, or hand off artifacts between roles. Triggers: /spec-continue, «продолжи спеку», «следующий артефакт», «поэтапно», «сделай design/tasks по спеке».
---

Continue a change — создать **один** следующий артефакт и остановиться.

**Компаньоны**: если для стека `<s>` из `.kit.json stacks[]` существует
`.cursor/skills/spec-continue-<s>/SKILL.md` — прочти все такие компаньоны
до шага 1, в порядке `stacks:[]`.

Инструмент: `python harness/tools/kit-spec/kit_spec.py` (далее `kit_spec`).
Канон: `harness/core/docs/ai/spec-workflow.md`.

Порядок артефактов: `proposal.md` → `design.md` → `tasks.md` → дельты
`specs/<cap>/spec.md`. Роли (advisory): proposal — постановщик/любой;
design — аналитик/developer; tasks — developer; apply — developer.

**Input**: имя change (аргумент) или infer из контекста; ambiguous —
спросить.

## Steps

1. **Select the change** — как в spec-apply (аргумент → контекст →
   `kit_spec list` недавние → AskUserQuestion; рекомендуемый = самый
   недавний). Announce: "Using change: <name>".

2. **Check status**

   ```bash
   python harness/tools/kit-spec/kit_spec.py status "<name>" --json
   ```

   Поля: `artifacts{proposal,design,tasks}`, `deltas`, `tasks.done/total`.
   Внимание: `kit_spec new` создаёт пустые заготовки design/tasks →
   `artifacts.X=true` по факту существования. Артефакт «готов», только
   если файл заполнен: заготовку видно по незаменённым плейсхолдерам
   шаблона (`<title>`, `<Что сделать…>`, строки `<…>`). Заготовка =
   недостающий артефакт, писать на шаге 4.

3. **Advisory commit-gate**

   ```bash
   git status --porcelain -- specs/changes/<name>/
   ```

   Непусто → warn: «предыдущие артефакты не закоммичены — при handoff
   лучше закоммитить». Предложить коммит, **не стоп** — коммит только
   по разрешению оператора.

4. **Create ONE artifact** — первый недостающий в порядке
   (недостающий = файла нет **или** это незаполненная заготовка
   шаблона):

   - proposal недостаёт → `proposal`
   - design недостаёт → `design`
   - tasks недостаёт → `tasks`
   - иначе дельты: список капабилитей из proposal/design; для каждой
     без `specs/<cap>/spec.md` → `instructions delta --cap <cap>` и
     написать недостающий файл. Существующие spec.md не перетирать.
     Все недостающие дельты за один вызов — это один шаг.
   - Всё есть (все файлы заполнены + все дельты на месте) →
     поздравить: «Planning complete — план готов к ревью. Дальше
     `spec-apply`.» STOP.

   ```bash
   python harness/tools/kit-spec/kit_spec.py instructions <artifact> --change "<name>" --json
   ```

   `rules`/`context` — констрейнты для тебя, НЕ копировать в файл.
   Перечитай готовые артефакты-зависимости **с диска** (оператор мог
   править после прошлого вызова).

   **Частично-написанный артефакт** (файл есть, но незакончен по
   шаблону) — дописать его; это и есть артефакт вызова. Если неясно,
   пропуск сознательный или обрыв — спроси.

5. **Update proposal «Артефакты»** — оглавление по фактическому списку
   файлов change.

6. **Report** — показать:

   - созданный артефакт (или дописанный);
   - прогресс (`status` после: какие артефакты готовы);
   - следующий артефакт + рекомендуемая роль;
   - handoff-фраза: «передать следующему исполнителю:
     `spec-continue <name>`» — артефакты в git, продолжает любой
     оператор в своей сессии.

## Guardrails

- **Один артефакт за вызов** — никогда не создавать два за раз, не
  пропускать порядок.
- Зависимости перечитывать с диска, не из памяти разговора.
- Не выдумывать готовность: файл проверить на диске после записи.
- `rules`/`context`/`instruction` — констрейнты, не контент файла.
- Дельты писать по списку капабилитей из proposal/design, не выдумывать
  капабилити.
- Коммиты между артефактами — по разрешению; gate advisory.
