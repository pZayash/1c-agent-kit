# Безопасный протокол shell

## Зачем

Этот плейбук снижает типовые ошибки при вызове shell-команд в проекте.
Используй как короткий чеклист перед каждым вызовом `Shell`.

Allowlist (автоподтверждение команд): [agent-command-allowlist.md](agent-command-allowlist.md).

## Базовые правила

- **Host-safe вход проектных shell/python команд:** если у потребителя есть
  `tools/host-sh.sh`, вызывать через него:
  `./tools/host-sh.sh ./load-changed-files.sh …`,
  `./tools/host-sh.sh ./check-changed.sh …`,
  `./tools/host-sh.sh python …`.
  Не писать в новые брифы `bash load-changed-files.sh` или голое
  `./load-changed-files.sh`. Wrapper ставит `/usr/bin:/bin` впереди PATH;
  при случайном старте в WSL делает re-exec в Windows Git Bash или fail-closed
  `exit 25`. Это entrypoint, не универсальный sanitizer: правила heredoc,
  `MSYS_NO_PATHCONV` и кодировок остаются в силе. Диагностика:
  `./tools/host-sh.sh --probe`.
- Не использовать `cd ... &&` в командах shell.
- Не использовать `git -C ...`.
- Использовать относительные пути от корня проекта.
- Для поддерживаемых нативных команд ставить префикс `rtk`.
- Для `pnpm`, `npm`, `npx` не использовать `rtk`.
- Команда вне `rtk` с неизвестно большим выводом — byte-cap (`head -c` /
  `tail -c`), не лимит строк. См. § Byte-cap.
- **Python:** на хосте вызывать напрямую (`python`, `python3`, `pip`).
  `agent-sandbox` — reserve/legacy только для permission-limited харнесса
  ([sandbox.md](sandbox.md)).

## Поддерживаемые `rtk` команды

В первую очередь:

- `git`
- `gh`
- `ls`
- `tree`
- `find`
- `grep`

Также применяй `rtk` для других поддерживаемых нативных утилит по правилам проекта.

## Byte-cap неизвестного вывода

`rtk` уже сжимает `git`/`gh`/`ls`/`grep`/`find`. Для **остальных** команд с
неизвестно большим stdout — лимит **байт**, не строк. `head -n` небезопасен:
одна жирная строка (XML формы, JSONL) зальёт контекст.

Паттерн: [Austin1serb/agents-md](https://github.com/Austin1serb/agents-md).

```bash
COMMAND 2>&1 | head -c 4000
COMMAND 2>&1 | tail -c 4000
```

Это **exploration output cap**, не verification evidence. Использовать для
разведки можно; переносить в отчёт/acceptance как результат проверки нельзя,
если не объяснён источник rc (см. ниже).

Примеры exploration:

```bash
rg -n -m 20 'яя_Печать_' conf 2>&1 | head -c 4000
bash -o pipefail -c 'bash check-changed.sh --strict 2>&1 | tail -c 4000'
```

Не клеить кап поверх `rtk`. Не резать skill / `AGENTS.md` / docs / policy
(читай файл целиком, если он не аномально огромный). Кап мало → сузить
команду, потом поднять кап.

## Verification evidence и rc

Если результат команды попадёт в отчёт/acceptance, rc обязан иметь явный
источник:

- `direct` — внешняя shell pipeline отсутствует, rc получен напрямую;
- `pipefail` — pipeline запущен с `pipefail` в том же shell;
- `PIPESTATUS` — rc нужного элемента pipeline взят явно;
- `evidence-wrapper` — команда запущена через strict-argv runner.

Запрещён антипаттерн rc laundering:

```bash
COMMAND 2>&1 | tail -20; echo "RC=$?"
COMMAND 2>&1 | head -c 4000; echo "RC=$?"
```

`$?` здесь — код `tail`/`head`, не `COMMAND`. Даже если usage error виден в
выводе, зелёный внешний rc делает evidence ложным.

Предпочтительные формы:

```bash
# direct: без outer pipeline
./tools/host-sh.sh python tools/spec-lint/spec_lint.py check --path <path>

# evidence-wrapper: artifact + exact child rc
./tools/host-sh.sh python tools/evidence-run/run_evidence.py <label> -- \
  python tools/spec-lint/spec_lint.py check --path <path>
```

`run_evidence.py` принимает strict argv после `--`, не интерпретирует shell
operators и пишет `.tmp/evidence/<timestamp>-<label>-<pid>/` (`meta.json`,
`stdout.txt`, `stderr.txt`, `rc.txt`). Для shell-script допустим explicit
`bash ./script.sh`; opaque `bash -c`/`sh -c` runner отклоняет. Подробнее:
`tools/evidence-run/README.md` у потребителя.

`pipefail` допустим, но не первый выбор: он bash-specific и должен стоять в
том же shell, который реально исполняет pipeline:

```bash
bash -o pipefail -c 'COMMAND 2>&1 | tail -c 4000'
```

Fallback без runner — сохранить output и rc до чтения tail:

```bash
tmp="$(mktemp)"
COMMAND >"$tmp" 2>&1
status=$?
tail -c 4000 "$tmp"
rm -f "$tmp"
exit "$status"
```

`tools/host-sh.sh` — transparent host-safe entrypoint, не `rc source` и не
sanitizer pipeline. Если после него команда direct — source всё равно `direct`.

## Инструменты поиска и чтения

- Для поиска по коду сначала использовать `qmd` или узкий `rg` по пути.
- Не делать широкие сканы без необходимости.
- Для чтения файлов в агенте использовать файловые инструменты, а не `cat`.
- **`strings` в MSYS нет** (`command -v strings` пусто). Для текста из
  бинаря/дампа — `grep -a` (или `rg -a`); `head -c` + `iconv` для смены кодировки.
- **CRLF и диффы**: worktree дампа `conf/` часто CRLF при LF в репо —
  `git diff --ignore-cr-at-eol` (голый `git`, не `rtk`), иначе весь файл «изменён».
  См. [rtk-token-optimized-cmd.md](rtk-token-optimized-cmd.md) § Флаги, которые обёртка не пропускает.

## Windows, WSL и кириллица

- На Windows голый `bash` в PATH часто = `C:\Windows\system32\bash`
  (WSL-лаунчер), а не MSYS — пути и localhost в WSL другие. Канон входа —
  `tools/host-sh.sh` потребителя (см. «Базовые правила»); `/usr/bin/bash` —
  diagnostic/fallback на MSYS-хосте, не portable-канон для Linux/CI.
  preflight в load-changed-files/mcp-call ловит это: виндовые пути → exit 25,
  localhost → WARN.
- `rtk` — token optimizer, не host-safety wrapper: он не гарантирует GNU
  `find`/`timeout` и не лечит WSL. Host-entrypoint — `tools/host-sh.sh`;
  `rtk` допустим внутри уже безопасного shell для поддерживаемых команд.
- Bash в WSL обычно корректно показывает кириллицу.
- В PowerShell перед командами ставить UTF-8:

```powershell
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
```

- Для CMD запускать через PowerShell и включать `chcp 65001`.

## Git-безопасность

- Не делать коммит без явного запроса пользователя.
- Не выполнять `reset --hard`, `checkout --`, force push без явного разрешения.
- Не использовать `--no-verify` и похожие обходы без явного запроса.
- После значимых изменений проверять состояние репозитория.

## Долгие и фоновые команды

- Для ожидаемо долгих команд заранее ставить достаточный `block_until_ms`.
- Для серверов и вотчеров запускать в фоне (`block_until_ms: 0`).
- После фонового старта делать один smoke-check, что процесс поднялся.

## Перед созданием файлов и папок

- Сначала проверить, что родительский путь существует и корректен.
- Только потом создавать директории и файлы.

## Правильно и неправильно

Неправильно:

```bash
cd "c:/repo" && git status
git -C "c:/repo" log --oneline -30
rtk npx markdownlint docs/ai/shell-safety-playbook.md
```

Правильно:

```bash
rtk git status
rtk git log --oneline -30
npx markdownlint docs/ai/shell-safety-playbook.md
```

Неправильно:

```bash
grep -n "Строка" /c/path/to/repo/conf/Configuration.xml
```

Правильно:

```bash
rtk grep -n "Строка" conf/Configuration.xml
```

Неправильно:

```bash
python3 tools/bsl-check/check-bsl.py conf/CommonModules/яя_/Ext/Module.bsl
```

Правильно:

```bash
python tools/bsl-check/check-bsl.py conf/CommonModules/яя_/Ext/Module.bsl
```

## Мини-чеклист перед shell-вызовом

- Нет `cd` в начале команды.
- Нет `git -C`.
- Путь относительный от корня проекта.
- Для поддерживаемой команды добавлен `rtk`.
- Для `npm/pnpm/npx` `rtk` не используется.
- Нет `rtk` и вывод может быть большим → exploration `| head -c 4000` (не `head -n`).
- Команда пойдёт в отчёт/acceptance → нет outer pipe без `rc source`; предпочтительно
  direct или `tools/evidence-run/run_evidence.py`.
- Python/pip на хосте — напрямую, без `tools/sandbox/run.sh`.
- Кодировка PowerShell учтена, если используется PowerShell.
- Команда не разрушительная или есть явное разрешение.
- Для долгой команды выставлен корректный `block_until_ms`.

## Частые нарушения

- Забыт `rtk` перед `git` или `gh`.
- `head -n` вместо `head -c` на неизвестном выводе.
- Использован абсолютный путь вместо относительного.
- Добавлен `cd` в начале команды.
- Запущен второй dev-сервер без проверки уже работающего процесса.
