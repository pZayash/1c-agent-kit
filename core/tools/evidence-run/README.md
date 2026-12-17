# evidence-run

Strict-argv runner для verification evidence. Запускает команду без shell
interpretation, сохраняет stdout/stderr/rc/cwd в artifact и возвращает exact child rc.

## Зачем

Антипаттерн:

```bash
COMMAND 2>&1 | tail -20; echo "RC=$?"
```

`RC` здесь — код `tail`, не `COMMAND`. Для exploration pipe допустим, но для
acceptance/evidence нужен понятный `rc source`: `direct`, `pipefail`,
`PIPESTATUS` или `evidence-wrapper`.

## CLI

```bash
python tools/evidence-run/run_evidence.py <label> -- <argv...>
```

Пример:

```bash
./tools/host-sh.sh python tools/evidence-run/run_evidence.py spec-lint -- \
  python tools/spec-lint/spec_lint.py check --path conf/CommonModules/яя_конст
```

Shell-script запускать через explicit executable:

```bash
./tools/host-sh.sh python tools/evidence-run/run_evidence.py check-all -- \
  bash ./check-changed.sh --strict
```

## Контракт

- label: `[A-Za-z0-9_.-]+`;
- команда передаётся только как argv после `--`;
- runner не вызывает shell: `|`, `&&`, `;`, redirections и glob expansion
  являются literal arguments, не shell operators;
- opaque shell forms (`bash -c`, `bash -lc`, `sh -c`, `cmd /c`,
  `powershell -Command`) rejected с exit 2;
- stdout/stderr пишутся раздельно в artifact напрямую, без хранения всего
  вывода в памяти;
- console summary ограничен последними ~4000 байт каждого stream;
- exit code runner = child rc; internal/usage error runner = 2.

Artifact:

```text
.tmp/evidence/<utc>-<label>-<pid>/
  meta.json
  stdout.txt
  stderr.txt
  rc.txt
```

`meta.json` содержит schema version, label, exact argv, cwd, timestamps,
duration, rc и best-effort `git_head` на момент старта команды.

## Ограничения

Это не универсальный shell wrapper. Если verification действительно требует
shell composition, вынеси её в маленький reviewed script и запусти через
`bash script.sh`; либо используй direct/pipefail/PIPESTATUS evidence с явным
`rc source` по shell-safety playbook.

Полный output artifact не ограничен по размеру. Не запускай команды с заведомо
гигантским stdout без собственного фильтра/лимита.

## Тесты

```bash
python harness/core/tools/evidence-run/test_run_evidence.py
```
