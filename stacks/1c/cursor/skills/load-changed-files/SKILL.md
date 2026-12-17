---
name: load-changed-files
description: >-
  Загрузка conf/cfe.xml в dev-ИБ: предпочтительно из git; --no-extensions если агент не
  трогал cfe.xml (иначе чужие правки расширений блокируют загрузку); --list-file — фолбэк.
  Partial load, -U после правок метаданных.
argument-hint: "[-C] [-U] [-u] [-F] [--no-close] [--no-extensions] [--reset-marker] [--force-partial] [--force-sessions] [--verbose] [--list-file PATH]"
allowed-tools:
  - Bash
  - Read
  - Glob
---

# /load-changed-files — Загрузка изменений conf в dev-ИБ

**Единственный канон** загрузки XML-исходников (`conf/`, `cfe.xml/`)
в рабочую dev-базу проекта.

## Запрещено (путаница с cc-1c-skills)

**Не вызывать** и **не предлагать** навыки upstream, исключённые из sync проекта:

- `/db-load-git`, `/db-load-xml`, `/db-load-cf`, `/db-update`

Они дублируют часть сценария, но **не** покрывают `.env`, `cfe.xml`, preflight поддержки,
`--auto-unsupport`. Подробнее: [docs/ai/load-config-to-dev.md](../../docs/ai/load-config-to-dev.md).

## Когда использовать

- После правок в `conf/` или `cfe.xml/` — `./load-changed-files.sh` [`-U`]: git-изменения
  (working-tree + committed с маркера, см. ниже). **Предпочтительный режим.**
- После merge другой ветки — `./load-changed-files.sh -U` (маркер или fallback
  `HEAD^1`). Если скрипт вышел 21 или в логе «Неизвестный объект» —
  `./load-changed-files.sh -F -U`, не повторять doomed partial.
- Только `conf/`, без `cfe.xml/` — `./load-changed-files.sh -U --no-extensions`.
- Перед проверкой в dev-ИБ (форма, MCP, e2e) — обычно с `-U`.
- После правок `cfe.xml/MCP_Сервер/` — `./load-changed-files.sh -U` или `./update-mcp-server.sh`.

## Когда `--list-file` (фолбэк)

Только если нужных файлов **нет** среди git-изменений:

- dirty worktree — залить только свои файлы, не весь `git status`;
- resync в dev без актуального git diff;
- изоляция перечня агента от чужих правок в worktree.

Не использовать `--list-file`, если правки уже в `git status`
для `conf/` / `cfe.xml/`.

**Внимание:** `--list-file` выбирает файлы, не hunks. Если target-файл в
общем checkout содержит чужую WIP-правку, она уедет в ИБ целиком. В общей
временной копии по брифу с ownership enforcement перед загрузкой —
`python tools/ownership/ownership_guard.py check --change <slug> --list-file <file>`
(канон: `docs/ai/ownership-enforcement.md`).

## Когда `--no-extensions` (обязательно для агента без правок cfe.xml)

Git-режим подхватывает **все** изменения в `cfe.xml/` из worktree (staged/unstaged/untracked),
в том числе чужие — от другого агента, ветки или незакоммиченной сессии.

Если агент **не менял расширения** (только `conf/`), всегда добавляй `--no-extensions`:

```bash
./load-changed-files.sh -U --no-extensions
```

Иначе скрипт попытается загрузить чужое расширение целиком и упадёт на ошибке
валидации/синтаксиса в `cfe.xml/`, хотя твои правки в `conf/` корректны.
Типичный сценарий: параллельные агенты, один сломал расширение — второй
блокируется при обычном `./load-changed-files.sh -U`.

Без флага `--no-extensions` — только если агент **сам** правил `cfe.xml/` и готов
чинить ошибки расширения при загрузке.

## Merge из других веток (слоты agents/N, хост)

Git-режим: working-tree **плюс** committed с маркера последней успешной
загрузки (`git diff <marker>..HEAD`, включая merge).

Маркер: `.tmp/load-cache/loaded-head-<имя_ИБ>.sha` — SHA `HEAD` **после
успешной заливки файлов**. Per ИБ; слот `/work` изолирован от хоста.

**Не пиши в маркер текущий HEAD до загрузки.** Это обнуляет committed-diff:
скрипт скажет «изменений нет» и при `-U` сделает только UpdateDB — ИБ останется
старой. Выглядит как успех, файлы merge не попали в конфигуратор.

### Что делает скрипт сам

- Нет маркера и `HEAD` — merge-коммит → граница = **первый родитель** (`HEAD^1`),
  дельта merge попадает в список. WARN в логе.
- `Configuration.xml` в списке → **changeset-режим** (без `-partial`/`--partial`):
  корневой файл грузится только так — в `--partial` ibcmd его отвергает
  («не может быть преобразован в полное имя объекта метаданных»), designer идёт
  десятки минут и падает. Changeset применяет свойства корня, добавление и
  **удаление** объектов (ChildObjects — зеркало состава); цена — проверка всей
  конфигурации (на УНФ ~6–9 мин). После merge — WARN, не abort.
  Обход старого поведения: `--force-partial` (ibcmd тогда отвергнет корень).
- Пути `conf/`/`cfe.xml/` есть в индексе и нет на диске (NTFS case-fold после
  merge) → `git restore --worktree`, иначе они выпадут из listFile.
- `--reset-marker` на чистом дереве **не** заливает merge (удаляет маркер).
  Скрипт после сброса всё равно возьмёт `HEAD^1`, если HEAD — merge.
- `-F --no-extensions` **не** сдвигает маркер (чтобы следующий `-U` без флага
  подхватил `cfe.xml/`).

### Канон после merge

```bash
# Обычный случай, маркер уже был на предке: git-discovery + UpdateDB
./load-changed-files.sh -U

# ИБ отстала / exit 21 / лог «Неизвестный объект» / «Неверный путь к данным»:
./load-changed-files.sh -F -U
# Битую типовую форму прячет LOAD_HIDE_FILES в .env (УНФ: РегистрацияСчетовФактурНаАванс).

# Только conf, затем расширения отдельным запуском:
./load-changed-files.sh -F -U --no-extensions
./load-changed-files.sh -U
```

Стоп-сигнал: `Загрузка пропущена; только UpdateDB` сразу после merge при
ненулевой дельте `conf/` — это **не** синхронизация. Смотри exit 21.

**Обновление маркера:** успешная загрузка committed-изменений, без `--list-file`
и без `--no-extensions`. `--list-file` / `--no-extensions` маркер не двигают
(кроме предупреждения после `-F --no-extensions`).

**Сброс** (rebase, reset, force-push, когда SHA маркера мёртв):

```bash
./load-changed-files.sh --reset-marker
# затем -U или -F -U; не ожидай, что один --reset-marker -U зальёт merge на чистом дереве
# без fallback HEAD^1 (fallback есть, если HEAD — merge).
```

Env: `RESET_LOAD_MARKER=true`, `LOAD_HIDE_FILES`, `FORCE_PARTIAL=true`.

## UpdateDB упёрся в HTTP-клиентов (вторая публикация ИБ)

Симптом:

```text
ОШИБКА:   Динамическое обновление конфигурации БД невозможно:
          обнаружены клиенты, работающие по HTTP
```

Причина: ИБ публикует вторая служба Apache (например MCP на другом порту),
её скрипт не гасит (`APACHE_SERVICE_NAME` — только одна служба). Сеансы
держит именно она.

Рабочая команда (designer): `/UpdateDBCfg -Dynamic- -SessionTerminate force`.
Важно: `-SessionTerminate force` работает **только** с `-Dynamic-` — без него
платформа на эксклюзивное обновление не идёт.

Движок делает retry сам при признаке HTTP-клиентов и `UPDATE_DB_FORCE_SESSIONS=true`
(default) или `--force-sessions`, с `WARN`, что сеансы завершаются
принудительно. На prod отключай: `--no-force-sessions` /
`UPDATE_DB_FORCE_SESSIONS=false` — тогда скрипт упадёт с подсказкой, но
никого молча не разорвёт. Без HTTP-ошибки поведение не меняется.

ibcmd-аналог: `infobase config apply ... --force --dynamic=disable
--session-terminate=force`.

## Когда НЕ использовать

- Сборка EPF из conf → [`build-epf-from-conf.sh`](../../build-epf-from-conf.sh)
  на ИБ целевой конфигурации (`IB_CONNECTION` / `EPF_IB_CONNECTION`).
- Полная замена конфигурации в ИБ — вне workflow проекта.
- Выгрузка из ИБ в XML → `db-dump-xml` / `db-dump-cf`.

- **Ложный дифф форм** (Behavior Авто↔Обычное после загрузки с `Configuration.xml`
  формата 8.5) → не этот скилл на 8.5; см.
  [`docs/ai/phantom-form-diff.md`](../../docs/ai/phantom-form-diff.md) и
  `./tools/phantom-form-diff/load.sh --list-file …`.

## Предусловия

1. `cp .env.example .env` и настроены `IB_CONNECTION`, `DESIGNER_PATH`, `CONFIG_PATH`.
2. По желанию: `xml-wellformed` по изменённым `*.xml` перед загрузкой.
   После **`meta-edit`** — [metadata-xml-load-pitfalls.md](../../docs/ai/metadata-xml-load-pitfalls.md)
   (`rg` по `d5p1:`, `Number(N)` в Type, `&#13;`).
3. Имя слота в стартере 1С может отличаться от каталога ИБ — резолв из `ibases.v8i`.

## Команда

Из корня репозитория (без `cd`):

```bash
./load-changed-files.sh
```

### Частые варианты

```bash
# Быстрый ручной тест: залить, обновить БД, открыть тонкий клиент (1cv8c.exe)
./load-changed-files.sh -C

# Загрузить + обновить конфигурацию БД (типично после правок)
./load-changed-files.sh -U

# Объекты на поддержке — снять и загрузить
./load-changed-files.sh -u
./load-changed-files.sh -U -u
./load-changed-files.sh -C -u

# Не закрывать конфигуратор (MCP, ручная работа в конфигураторе)
./load-changed-files.sh -U --no-close

# MCP_Сервер: загрузка + переподключение Cursor MCP
./update-mcp-server.sh

# Фолбэк: явный список, если нужных файлов нет в git-изменениях
./load-changed-files.sh -U --list-file .tmp/agent-load.txt

# Только основная конфигурация, без расширений
./load-changed-files.sh -U --no-extensions

# ИБ отстала от диска после merge (новые объекты, exit 21)
./load-changed-files.sh -F -U

# Старый режим: --partial даже при Configuration.xml в списке
# (ibcmd тогда отвергнет корневой файл — только для отладки/особых случаев)
./load-changed-files.sh -U --force-partial
```

### Явный список (`--list-file`, фолбэк)

**Фолбэк**, когда git-режим не подходит. **Заменяет** git-discovery (не union).
Один путь на строку; `#` — комментарий.
Каталог `.tmp/` уже в `.gitignore`.

```text
CommonModules/яя_/Ext/Module.bsl
Documents/ЗаказПокупателя/Forms/ФормаЗаказНаряда/Ext/Form/Module.bsl
cfe.xml/MCP_Сервер/…/Module.bsl
```

Допустимы префиксы `conf/…`, `cfe.xml/<Расширение>/…` или путь относительно `conf/`.
Путь к расширению → загрузка **всего** каталога расширения (как в git-режиме).
`PATH=-` — читать список из stdin.

**Запрещено:** подменять список для `-listFile` вручную — только флаг `--list-file`
(внутренний `.tmp/changed_files.txt` создаётся и удаляется скриптом).

### Флаги

| Флаг | Назначение |
| --- | --- |
| `-C`, `--open-client` | `-U`, закрыть 1С, открыть `1cv8c.exe ENTERPRISE` |
| `-U`, `--update-db` | `/UpdateDBCfg` после загрузки |
| `-u`, `--auto-unsupport` | Снять с поддержки объекты из списка preflight |
| `-n`, `--no-close` | Не закрывать конфигуратор (с `-C` клиент закроется) |
| `-H`, `--human-mode` | Закрыть и переоткрыть конфигуратор (без `-U`). Файловая ИБ эксклюзивна: перед запуском останавливает узел ibsrv и зависший `ibcmd` на этой базе; `/S` на локальный узел конвертирует в `/F"<IBSRV_DB_PATH>"`. Узел не нужен: `ibcmd` + `/S` на локальный узел → движок сам заменяется на `designer` по `/F` (мёртвый ibsrv — не отказ) |
| `-c`, `--config-path` | Каталог conf (default: `conf`) |
| `-e`, `--extensions-path` | Каталог расширений (default: `cfe.xml`) |
| `-i`, `--ib-connection` | Строка ИБ (иначе `IB_CONNECTION` из `.env`) |
| `-d`, `--designer-path` | Путь к `1cv8.exe` |
| `--force-configuration` | Всегда грузить `Configuration.xml` (остальные файлы — по кэшу) |
| `--list-file PATH` | Фолбэк: явный список (заменяет git); `PATH=-` для stdin |
| `--no-extensions` | Только `conf/`; обязателен, если агент не трогал `cfe.xml/` (env: `SKIP_EXTENSIONS=true`) |
| `--reset-marker` | Сбросить файл маркера (rebase/мёртвый SHA). На merge сам по себе не заменяет `-F` |
| `--force-partial` | Форсировать `--partial` даже при `Configuration.xml` в списке; без флага список с корнем идёт changeset-режимом без `--partial` (env: `FORCE_PARTIAL=true`) |
| `-F`, `--full-resync` | Полная загрузка `conf/` без partial + UpdateDB; когда ИБ отстала от диска |
| `--force-sessions` | Авто-retry UpdateDB при HTTP: `-Dynamic- -SessionTerminate force` (env: default true) |
| `--no-force-sessions` | Не завершать сеансы при HTTP-ошибке (env: `false`) |
| `--verbose` | Полный лог (список файлов, тайминги, команды 1С). По умолчанию — краткий вывод для агентов; `-H`/`-C` включают подробный |
| `-h`, `--help` | Справка |

Лог: `.tmp/load-changed-files.log`. В stdout по умолчанию — кратко (план, WARN/ERROR,
SUCCESS, итог по времени); `--verbose` или `-H`/`-C` — прежний подробный вывод.

Кэш: `.tmp/load-cache/files-<ИБ>-<conf>.manifest` (путь<TAB>SHA-256) — файлы из git/listfile,
чей хеш совпадает с последней успешной загрузкой, не попадают в listfile (быстрее).
Старый `configuration-<ИБ>-<conf>.sha256` мигрируется автоматически.
Сброс: удалить manifest или каталог `.tmp/load-cache/`; `--force-configuration` — только для `Configuration.xml`.
`SKIP_CONFIGURATION_CACHE=true` в `.env` — отключить кэш для всех файлов conf.
`LOAD_HIDE_FILES` — «;»-список путей относительно корня: на время designer
переименовать в `*.hidden-for-load` (УНФ: форма `РегистрацияСчетовФактурНаАванс`).

Маркер merge: `.tmp/load-cache/loaded-head-<ИБ>.sha` — см. раздел «Merge из других веток».

## Алгоритм (кратко)

1. NTFS: пути индекса без файла на диске → restore. Список: git (working-tree +
   committed с маркера или `HEAD^1` на merge) **или** `--list-file`.
2. **Rewrite:** `…/Forms/…/Ext/Form/Module.bsl` (и `CommonForms/…`) → родительский
   `Forms/Имя.xml` / `CommonForms/Имя.xml` — баг платформы partial listFile
   (`…Form.…Ext`). Родитель forced против кэша. См. memory
   `partial-load-form-module-bsl`.
3. Файлы conf из списка с неизменённым SHA-256 (кэш manifest) — убрать из listfile.
4. `Configuration.xml` в списке → **changeset**: `files`/`-listFile` без
   `--partial`/`-partial` (иначе корневой файл не грузится). Один файл в списке
   (ibcmd) → argv-форма, не stdin (кварк одиночного `Configuration.xml` в stdin).
   После merge — WARN: changeset медленнее и применяет удаления.
5. Partial `LoadConfigFromFiles` + listfile **или** `-F` без listfile. Перед
   вызовом — `LOAD_HIDE_FILES` (`.hidden-for-load`, trap на возврат).
6. Изменённые расширения — загрузка каталога расширения целиком (пропуск при `--no-extensions`).
7. При `-U` — `/UpdateDBCfg`; после успешной загрузки conf — обновить кэш хешей.
8. При успешной загрузке committed-изменений (без `--list-file` / `--no-extensions`) —
   обновить маркер HEAD.

Если нечего грузить, а merge тронул `conf/`/`cfe.xml/` и список пуст не из‑за кэша —
**exit 21**, не UpdateDB. Иначе при `-U`/`-C` выполняется `/UpdateDBCfg`. Без `-U`/`-C` —
`exit 0`. При `-H`/`-C` дополнительно закрывается/открывается конфигуратор или клиент.

### Запуск на файловой ИБ (ibsrv)

Файловая база эксклюзивна: пока её держит узел `ibsrv` (или зависший
`ibcmd --db-path`), любой вход по `/F` падает с «Ошибка разделения доступа к
базе данных `…1Cv8.1CD`». Поэтому:

- **`-H` / `--reopen-designer`**: `/S` на локальный узел (`IBSRV_DB_PATH` +
  `IBSRV_NAME` заданы и имя есть в строке) конвертируется в `/F"<IBSRV_DB_PATH>"`;
  узел останавливается (`db-server.py -Action stop`, фолбэк taskkill), зависшие
  `ibcmd` на этой базе добиваются. Узел **не** поднимается обратно — вернуть
  руками: `python .agents/skills/db-server/scripts/db-server.py -Action start`.
  При `-H` + `LOAD_ENGINE=ibcmd` + `/S` на локальный узел движок заранее
  заменяется на `designer` по `/F` — грузим конфигуратором, живой узел не нужен.
- **`-C`**: `/S` остаётся `/S` (тонкий клиент через узел работает); `/F` —
  освобождает базу так же.
- **Движок `designer` на `/F`** (`LOAD_ENGINE=designer`): база освобождается
  до `LoadConfigFromFiles`/`UpdateDBCfg` — иначе импорт падает на разделении
  доступа. Движку `ibcmd --pid` узел нужен живой — не трогается.

## Связанные материалы

- [docs/ai/load-config-to-dev.md](../../docs/ai/load-config-to-dev.md) —
  маршрутизация для агентов.
- [docs/human/development-setup.md](../../docs/human/development-setup.md) —
  настройка `.env`.
- [docs/ai/mcp-config.md](../../docs/ai/mcp-config.md) — MCP после `-U`.
- `xml-wellformed` — проверка XML до загрузки.
