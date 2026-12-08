# Синхронизация cc-1c-skills в Kit (1c-agent-kit)

Канон sync — **в этом репозитории**, не в потребителе.

## Быстрый старт (maintainer kit)

```bash
# Первый раз — в корне kit-репо
git clone https://github.com/Nikolay-Shirokov/cc-1c-skills.git tools/cc-1c-skills

# Sync upstream → stacks/1c/skills/
python tools/cc-1c-skills-sync/sync.py

# План без записи
python tools/cc-1c-skills-sync/sync.py --dry-run
```

После sync: commit kit → push → bump gitlink `harness/` у потребителей →
`scripts/bootstrap-kit` (kit-layout engine) у потребителя.

## Политика

| Тема | Решение |
| --- | --- |
| Target | `stacks/1c/skills/` (в git kit) |
| Исключены | `db-load-*`, `db-update`, `db-dump-dt`, `web-test` (срез 1) |
| meta-* | После sync — `apply-meta-xml-patches.py` (overlay в `overlays/`) |
| Python в SKILL.md | прямой `python`; sandbox reserve/legacy |
| Потребитель | junction `.agents/skills/<name>` → `harness/stacks/1c/skills/<name>`; `.cursor/skills` — compatibility |

## meta-* overlay

Патчи LoadConfigFromFiles (`Number(D,0)`, `cfg:`, CR entities, …) хранятся в
`tools/cc-1c-skills-sync/overlays/meta-{edit,compile,validate}/`.
Обновление overlay — вручную после правок в `.py`, затем commit kit.

## Initial vendor (миграция)

Initial vendor выполнен один раз при миграции в kit; one-shot scripts у
потребителя удалены. Текущий periodic sync — только `sync.py` + overlays.

Манифест: `last-sync.json`.
