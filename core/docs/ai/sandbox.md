# Agent Sandbox (reserve/legacy)

`agent-sandbox` — **legacy fallback** для харнесса с жёстким permission
allowlist, где прямой запуск Python/pip заблокирован. Для `pi`, `dsh`, `bb`,
Devin и Linux workspace это **не канон**: запускай инструменты напрямую.

Причина перевода в reserve:

- sandbox не является security boundary: workspace смонтирован read-write,
  сеть доступна, `run.sh` умеет произвольный `bash -c`, а без Docker делает
  `exec` на хосте;
- контейнеры и образ занимают диск, mount Windows workspace медленный;
- bootstrap-шум попадает в stdout и тратит контекст агента;
- на современном хосте Python и основные пакеты уже есть.

## Когда использовать

Только если текущий харнесс блокирует прямой `python`/`pip` и требует ручного
approve на каждую команду. Тогда обёртка:

```bash
bash tools/sandbox/run.sh python tools/example/check.py
bash tools/sandbox/run.sh pip install -r tools/sandbox/requirements.txt
```

Не используй sandbox:

- в Linux workspace — workspace сам изолированная Linux-среда;
- в `pi`, `dsh`, `bb`, Devin — прямой запуск разрешён или управляется своим
  permission flow;
- для 1С/`1cv8.exe`, `git`, kit-layout/namespace operations — они всё равно
  должны идти на хосте или в workspace.

## Почему не security boundary

`run.sh` даёт удобный единый интерпретатор, но не изоляцию:

| Свойство | Следствие |
| --- | --- |
| `/workspace` rw | команда может менять репозиторий |
| network enabled | нет сетевой изоляции |
| `bash -c` | allowlist обходится произвольной командой |
| fallback без Docker | выполнение происходит прямо на хосте |
| `pip install` в running container | скрытое мутируемое состояние |

Поэтому документы и skills не должны требовать sandbox «для безопасности».

## Ограничения reserve-режима

- В `agent-sandbox` нет `git` и платформы 1С.
- Windows junction/symlink внутри контейнера может читаться как foreign path.
- `kit_layout.py`, `kit-doctor` и namespace-verify запускать на хосте/в слоте,
  не через sandbox.
- MCP хоста `127.0.0.1` из контейнера обычно доступен как
  `host.docker.internal`.

## Диагностика reserve-режима

| Симптом | Действие |
| --- | --- |
| `No module named …` | `bash tools/sandbox/run.sh pip install -r tools/sandbox/requirements.txt` |
| `docker: command not found` | харнесс не может использовать sandbox; запускай прямо или чини Docker |
| Много `agent-sandbox-*` контейнеров | устаревшие writable layers; остановленные можно удалить после подтверждения оператора |
| Медленные проверки XML | прямой host Python обычно на порядки быстрее Docker mount |

## Связанные документы

- [shell-safety-playbook.md](shell-safety-playbook.md) — shell-протокол
- [agent-command-allowlist.md](agent-command-allowlist.md) — исторический
  Cursor allowlist; не использовать как основание для новых mandatory-правил
