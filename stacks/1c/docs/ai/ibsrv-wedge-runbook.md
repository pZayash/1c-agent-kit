# Runbook: зависший узел ibsrv

/caveman full

Практика для dev-узла автономного сервера `ibsrv`. Это **не** разрешение на
рестарт: владение shared runtime и политика `ALLOW ... once` задаются
потребителем/оркестратором. Helper ниже read-only: собирает evidence и health,
но не делает `stop`, `start`, `taskkill`, `session terminate`, `schtasks`.

## 1. Когда применять

Подозрение на wedge, если одновременно:

- операция (`config apply`, импорт, MCP-вызов, тонкий клиент) не прогрессирует;
- MCP/admin gateway недоступен или висит до timeout;
- по двум замерам нет прогресса I/O и файла ИБ.

Высокий CPU сам по себе **не** wedge: server-side `apply`/UpdateDB может идти
десятки минут после смерти клиентского `ibcmd`.

## 2. Сначала evidence

Команда из корня потребителя:

```bash
python .agents/skills/db-server/scripts/ibsrv-wedge.py evidence \
  --operation 'коротко: какая операция/тред/время начала' \
  --sample-interval 30 --timeout 20
```

Пишет `.tmp/<BB_THREAD_ID|ibsrv-wedge>/ibsrv-wedge/<timestamp>/`:

- `evidence.json` — машинный evidence;
- `summary.md` — короткая сводка;
- `session-list.txt` — сырой `ibcmd session list` без кредов.

Собирает:

- `db-server.py -Action status` (pid/порты/владелец/hold/lock);
- процессы `ibsrv/ibcmd/1cv8/1cv8c`, command line с маскировкой `/P`/`-P`;
- два CPU/I/O замера и размер/mtime `1Cv8.1CD`;
- HTTP root, `/hs/mcp/health`, MCP `version_get`;
- лёгкий metadata probe `list_metadata_objects(metaType=Catalogs,maxItems=1)`;
- `ibcmd session list --pid` с timeout.

Один snapshot — не финальное доказательство. `wedge_evidence=yes` helper ставит
только при `--sample-interval >=300` (строгий 5-минутный критерий). Быстрый прогон
30 сек — разведка; при спорном результате повторить через 5–10 минут и сравнить
`io_progress`, размер/mtime ИБ и логи либо запустить с `--sample-interval 300`.

## 3. Классификация сеансов

Helper парсит блочный формат по полю `session`, не по последнему uuid перед
`app-id` (uuid `infobase` — не uuid сеанса).

Классы:

| class | смысл |
| --- | --- |
| `foreign_client` | любой `1CV8C` / web / thin client, включая hibernate |
| `active_designer` | Designer/Конфигуратор и есть живой процесс designer |
| `ghost_designer` | Designer-сессия без живого designer-процесса или hibernate |
| `infrastructure` | ibcmd/background/service |
| `unknown` | неизвестный или нераспарсенный вид сеанса |

Консервативно:

- `foreign_sessions=yes` → рестарт запрещён, эскалация оператору;
- `foreign_sessions=unknown` → чужие сеансы не исключены, тоже эскалация;
- отсутствие `session list` из-за мёртвого admin gateway → `unknown`, а не safe.

Локальная политика может разрешать точечное снятие доказанного ghost. Если она
не разрешила явно — terminate тоже только через `ALLOW ... once`.

## 4. Planned offline-load

Planned stop/start — часть одобренного offline-load/integrator flow:

- движок `load-changed-files.sh` использует `db-server.py -Action stop --offline`;
- hold `kind=offline` снимается в конце через `hold-release`;
- чужой живой hold не снимать `--force` без отдельного решения;
- wedge restart не маскировать под загрузку и не использовать для обхода владения.

Перед planned stop всё равно проверить активные пользовательские сеансы:
offline-flow останавливает общий runtime.

## 5. Unplanned wedge restart

Только когда evidence показывает wedge и нет активных чужих сеансов:

1. Приложить `summary.md`/путь к evidence в запрос.
2. Получить одноразовое разрешение. Пример формы:

   ```text
   ALLOW ibsrv:restart for dev-ИБ <имя/файл> once; evidence/report required
   ```

   Если fallback `.stop + schtasks` понадобится, он должен быть включён в текст
   разрешения или запрошен отдельно.
3. Выполнить один раз. Рекомендуемый дефолт для unplanned restart — без hold,
   потому что цель вернуть сервис, а не держать offline-окно:

   ```bash
   SK=.agents/skills/db-server/scripts/db-server.py
   MSYS_NO_PATHCONV=1 python "$SK" -Action stop --no-hold
   MSYS_NO_PATHCONV=1 python "$SK" -Action start
   ```

4. `rc=2` на stop — не повторять серию молча: зафиксировать `.stop`, права,
   запрошенный fallback. `rc=3/4/5` читать по таблице `db-server`.
5. Любой повторный restart — новый `ALLOW ... once`.

Не использовать:

- `taskkill /F` напрямую;
- `config apply --session-terminate=force` на ibsrv — известно падение в mdmp;
- массовое завершение сеансов;
- `--force` против чужого `.hold` без явного решения.

## 6. Post-restart health probe

```bash
python .agents/skills/db-server/scripts/ibsrv-wedge.py health --timeout 20
```

`ok=true` требует:

- HTTP root отвечает;
- MCP `version_get` отвечает;
- metadata probe отвечает;
- `ibcmd session list --pid` завершается до timeout.

Дополнительно смотреть текст `db-server.py -Action status`: порт должен
принадлежать ожидаемому `ibsrv`, не чужому процессу. После restart повторно
классифицировать сеансы: restart не доказывает, что ghost исчез.

## 7. Windows/MSYS детали

- `/usr/bin/timeout`, не голый `timeout` в Git Bash;
- `MSYS_NO_PATHCONV=1` для `db-server.py`;
- вывод `ibcmd` может быть CP866/CP1251/UTF-16;
- `grep -i` в MSYS не сворачивает кириллицу;
- elevated-процесс может не убиваться из обычного шелла; rc=2 — штатный сигнал
  про `.stop`/scheduled-task fallback, не приглашение к ручному `taskkill`.

## 8. Что helper не решает

- не доказывает отсутствие удалённых web-пользователей, если admin gateway мёртв;
- не заменяет операторское решение при `foreign_sessions=unknown`;
- не отличает легальный долгий server-side apply только по CPU;
- не является watchdog и не перезапускает узел сам.
