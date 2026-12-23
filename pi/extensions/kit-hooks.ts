/**
 * kit-hooks — адаптер kit-agent для pi (TUI + RPC/ACP: bb, Zed).
 *
 * Источники истины — в kit, этот файл — тонкий адаптер:
 *   harness/tools/kit-agent/kit_agent.py  — session-start подсказки
 *   harness/tools/kit-agent/guards.json   — guard-правила для bash-команд
 *
 * Поведение:
 * - session_start: один фоновый вызов ядра (таймаут 15с). Непустой вывод →
 *   notify (TUI/RPC) + разовый инжект в контекст на первом промпте
 *   (before_agent_start).
 * - tool_call (bash): оценка команды по guards.json in-process (regex,
 *   без subprocess). block → { block: true }; warn → notify, пропускаем.
 * - tool_call: секреты вебхука Bitrix (`rest/<id>/<token>`) в команде → block
 *   (токен не должен попадать в командную строку/логи); запись в `.tmp/scheta`
 *   чужого worktree (`worktrees/thr_<id>/...`) → block (чтение можно).
 * - tool_result: маска секретов `rest/<id>/<token>` в выводе инструментов.
 * - /kit — ручной прогон session-start проверок.
 *
 * Адаптер НИКОГДА не роняет сессию: любые ошибки → тихий no-op.
 * Раскладка в потребителя: .pi/extensions → harness/pi/extensions
 * (kit-layout alias pi-extensions).
 */

import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { execFile } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import * as path from "node:path";

interface GuardRule {
	id: string;
	match: string;
	action: "block" | "warn";
	message: string;
}

interface CompiledGuard {
	re: RegExp;
	rule: GuardRule;
}

const CORE_TIMEOUT_MS = 15_000;

/**
 * Секреты, недопустимые в логе команд/вывода: вебхук Bitrix REST
 * (`https://<портал>/rest/<user_id>/<token>/...`).
 */
const SECRET_RES: RegExp[] = [/rest\/\d+\/[A-Za-z0-9]{8,}/g];

/** Маска секретов: `rest/<id>/<token>` → `rest/<id>/<redacted>`. */
function maskSecrets(text: string): string {
	let out = text;
	for (const re of SECRET_RES) {
		re.lastIndex = 0;
		out = out.replace(re, "rest/<id>/<redacted>");
	}
	return out;
}

function hasSecret(text: string): boolean {
	return SECRET_RES.some((re) => {
		re.lastIndex = 0;
		const hit = re.test(text);
		re.lastIndex = 0;
		return hit;
	});
}

/**
 * `.tmp/scheta` в чужом worktree (`worktrees/thr_<id>/.../.tmp/scheta`): живая
 * рабочая папка Анны (thr_36sjj8gny2). Читать можно, писать из другого треда —
 * нельзя: агент 17.12 писал туда из thr_2mwsp8nrej (повтор 16.12).
 */
const FOREIGN_SCHETA_RE =
	/worktrees[\/\\](thr_[a-z0-9]+)(?:-\d+)?[^"'\s;|&]*?[\/\\]\.tmp[\/\\]scheta\b/gi;

const WRITE_REDIRECT_RE = /(?:^|[^<>=&\-])>>?\s*(\S+)/g;
const WRITE_CMDS = new Set([
	"rm",
	"rmdir",
	"mv",
	"mkdir",
	"touch",
	"tee",
	"truncate",
	"install",
	"ln",
	"chmod",
	"chown",
	"dd",
	"del",
	"erase",
	"rd",
	"md",
	"set-content",
	"add-content",
	"out-file",
	"copy-item",
	"move-item",
	"new-item",
	"remove-item",
]);
const COPY_CMDS = new Set(["cp", "copy", "xcopy", "robocopy"]);
const PY_WRITE_RE =
	/(write_text|write_bytes|\.save\s*\(|to_excel|to_csv|shutil\.(copy|move|rmtree)|os\.(remove|unlink|rename|replace|mkdir|makedirs)\s*\(|open\s*\([^)]*['"][wax+])/;

/** id треда текущего воркспейса: из cwd (`worktrees/thr_xxx-1/`) или BB_THREAD_ID. */
function currentThreadId(cwd: string | undefined): string | null {
	const m = /worktrees[\/\\](thr_[a-z0-9]+)/i.exec(cwd || "");
	if (m) return m[1].toLowerCase();
	const env = (process.env.BB_THREAD_ID || "").trim().toLowerCase();
	return env || null;
}

/** Чужой ли это worktree (id в пути не совпадает с текущим)? */
function findForeignScheta(text: string, currentId: string | null): string | null {
	if (!text) return null;
	FOREIGN_SCHETA_RE.lastIndex = 0;
	let m: RegExpExecArray | null;
	while ((m = FOREIGN_SCHETA_RE.exec(text)) !== null) {
		const id = m[1].toLowerCase();
		if (!currentId || id !== currentId) return id;
	}
	return null;
}

/** Есть ли в строке запись в чужой `.tmp/scheta` (чтение разрешено)? */
function writesForeignScheta(text: string, currentId: string | null): boolean {
	if (!findForeignScheta(text, currentId)) return false;
	// python/heredoc одним куском: путь и запись могут быть в разных строках
	if (PY_WRITE_RE.test(text)) return true;
	const segments = text.split(/&&|\|\||[;|\n]/);
	for (const seg of segments) {
		if (!findForeignScheta(seg, currentId)) continue;
		// redirect внутри чужой папки: cmd > worktrees/thr_x/.tmp/scheta/file
		WRITE_REDIRECT_RE.lastIndex = 0;
		let r: RegExpExecArray | null;
		while ((r = WRITE_REDIRECT_RE.exec(seg)) !== null) {
			if (findForeignScheta(r[1], currentId)) return true;
		}
		const tokens = seg.trim().split(/\s+/);
		let i = 0;
		while (i < tokens.length && /^(?:[A-Z_][A-Z0-9_]*=\S*|sudo|timeout|\d+[a-z]?)$/i.test(tokens[i])) i++;
		const cmdName = (tokens[i] || "").toLowerCase().replace(/^.*[\\/]/, "");
		if (COPY_CMDS.has(cmdName)) {
			const args = tokens.slice(i + 1).filter((t) => !t.startsWith("-"));
			const dest = args[args.length - 1] || "";
			if (findForeignScheta(dest, currentId)) return true;
			continue;
		}
		if (WRITE_CMDS.has(cmdName)) return true;
		if (cmdName === "sed" && tokens.some((t) => /^-[a-z]*i/.test(t))) return true;
		if (cmdName === "dd" && tokens.some((t) => /^of=/.test(t))) return true;
	}
	return false;
}

/** Достать текстовый путь/команду из input инструмента (write/edit/bash/...). */
function toolPath(input: unknown): string {
	const o = (input || {}) as Record<string, unknown>;
	const p = o.path ?? o.file_path ?? o.filePath;
	return typeof p === "string" ? p : "";
}

export default function (pi: ExtensionAPI) {
	let corePath: string | null = null;
	let harnessDir: string | null = null;
	let guards: CompiledGuard[] = [];
	let pendingHint: string | null = null;

	function init(cwd: string): void {
		const rel = process.env.HARNESS_REL || "harness";
		const harness = path.join(cwd, rel);
		const core = path.join(harness, "tools", "kit-agent", "kit_agent.py");
		if (!existsSync(core)) return; // kit не подключен — тихий no-op
		harnessDir = harness;
		corePath = core;
		try {
			const raw = readFileSync(
				path.join(harness, "tools", "kit-agent", "guards.json"),
				"utf8",
			);
			const parsed = JSON.parse(raw) as { rules: GuardRule[] };
			guards = parsed.rules.flatMap((rule) => {
				try {
					return [{ re: new RegExp(rule.match), rule }];
				} catch {
					return [];
				}
			});
		} catch {
			guards = [];
		}
	}

	function runCoreSessionStart(
		cwd: string,
		onHint: (hint: string) => void,
	): void {
		const core = corePath;
		if (!core) return;
		execFile(
			"python",
			[core, "session-start", "--root", cwd],
			{ timeout: CORE_TIMEOUT_MS },
			(err, stdout) => {
				// Никогда не трогаем ctx/host-объекты здесь: после завершения
				// сессии/команды они становятся stale. Только данные.
				try {
					if (err || !stdout || !stdout.trim()) return;
					onHint(stdout.trim());
				} catch {
					/* no-op */
				}
			},
		);
	}

	pi.on("session_start", async (_event, ctx) => {
		try {
			init(ctx.cwd);
			if (!corePath) return;
			const hasUI = ctx.hasUI;
			const ui = ctx.ui;
			runCoreSessionStart(ctx.cwd, (hint) => {
				pendingHint = hint;
				if (!hasUI) return;
				try {
					ui.notify(hint, "warning");
				} catch {
					/* stale ui — skip */
				}
			});
		} catch {
			/* no-op */
		}
	});

	pi.on("before_agent_start", async (_event, _ctx) => {
		if (!pendingHint) return undefined;
		const hint = pendingHint;
		pendingHint = null;
		return {
			message: {
				customType: "kit-hooks",
				content: `[kit-agent] Состояние harness:\n${hint}`,
				display: true,
			},
		};
	});

	function recordFriction(
		cwd: string,
		ruleId: string,
		kind: "block" | "warn",
		cmd: string,
	): void {
		const core = corePath;
		if (!core) return;
		// fire-and-forget: сигнал в memory/rule-friction (канон kit), не ждём
		execFile(
			"python",
			[
				core,
				"record-friction",
				"--root",
				cwd,
				"--rule-id",
				ruleId,
				"--kind",
				kind,
				"--command",
				maskSecrets(cmd).slice(0, 300),
			],
			{ timeout: 5000 },
			() => {
				/* best-effort */
			},
		);
	}

	pi.on("tool_call", async (event, ctx) => {
		try {
			const cwd = ctx.cwd;
			const hasUI = ctx.hasUI;
			const ui = ctx.ui;
			const tool = event.toolName;
			const input = event.input as {
				command?: string;
				path?: string;
			};
			const currentId = currentThreadId(cwd);
			const isShell = tool === "bash" || tool === "powershell";
			const cmd = isShell ? input?.command : undefined;

			// Секрет вебхука в командной строке/heredoc — блок
			if (cmd && hasSecret(cmd)) {
				recordFriction(cwd, "secret-in-command", "block", cmd);
				return {
					block: true,
					reason:
						"BLOCK [secret-in-command]: в команде секрет (вебхук Bitrix rest/<id>/<token>). " +
						"Токен нельзя передавать в командную строку/heredoc. Отправка в Bitrix — только " +
						"bb bitrix send / send-file; личный вебхук владельца не использовать.",
				};
			}

			// Запись в .tmp/scheta чужого worktree — блок (чтение можно)
			if (isShell && cmd && writesForeignScheta(cmd, currentId)) {
				recordFriction(cwd, "foreign-scheta-write", "block", cmd);
				return {
					block: true,
					reason:
						"BLOCK [foreign-scheta-write]: запись в .tmp/scheta чужого worktree " +
						"(worktrees/thr_<id>/…). Это живая папка Анны: читать можно, писать и чистить " +
						"нельзя. Свои файлы — в .tmp/scheta своего worktree.",
				};
			}
			const p = toolPath(event.input);
			if ((tool === "write" || tool === "edit") && findForeignScheta(p, currentId)) {
				recordFriction(cwd, "foreign-scheta-write", "block", `${tool} ${p}`);
				return {
					block: true,
					reason:
						"BLOCK [foreign-scheta-write]: запись в .tmp/scheta чужого worktree " +
						"(worktrees/thr_<id>/…). Это живая папка Анны: читать можно, писать и чистить " +
						"нельзя. Свои файлы — в .tmp/scheta своего worktree.",
				};
			}

			if (tool !== "bash" || guards.length === 0) return undefined;
			if (!cmd) return undefined;
			for (const { re, rule } of guards) {
				if (!re.test(cmd)) continue;
				const masked = maskSecrets(cmd);
				recordFriction(cwd, rule.id, rule.action, masked);
				if (rule.action === "block") {
					return { block: true, reason: `BLOCK [${rule.id}]: ${rule.message}` };
				}
				if (hasUI) {
					try {
						ui.notify(`WARN [${rule.id}]: ${rule.message}`, "warning");
					} catch {
						/* stale ui — skip */
					}
				}
			}
		} catch {
			/* no-op */
		}
		return undefined;
	});

	pi.on("tool_result", async (event) => {
		try {
			const content = (event as { content?: unknown }).content;
			if (!Array.isArray(content)) return undefined;
			let changed = false;
			const out = content.map((part: unknown) => {
				if (part && typeof part === "object") {
					const o = part as Record<string, unknown>;
					if (typeof o.text === "string") {
						const masked = maskSecrets(o.text);
						if (masked !== o.text) {
							changed = true;
							return { ...o, text: masked };
						}
					}
				}
				return part;
			});
			return changed ? { content: out } : undefined;
		} catch {
			return undefined;
		}
	});

	pi.registerCommand("kit", {
		description: "kit-agent: прогнать session-start проверки harness",
		handler: async (_args, ctx) => {
			try {
				if (!corePath) init(ctx.cwd);
				if (!corePath) {
					if (ctx.hasUI) ctx.ui.notify("kit не подключен (нет harness/)", "info");
					return;
				}
				const cwd = ctx.cwd;
				const hasUI = ctx.hasUI;
				const ui = ctx.ui;
				const core = corePath;
				execFile(
					"python",
					[core, "session-start", "--root", cwd],
					{ timeout: CORE_TIMEOUT_MS },
					(err, stdout) => {
						// ctx в колбэке может быть stale — работаем только с
						// зафиксированными hasUI/ui, любые сбои — no-op.
						try {
							if (!hasUI) return;
							if (err) {
								ui.notify("kit-agent: ошибка ядра (no-op)", "warning");
							} else if (stdout && stdout.trim()) {
								ui.notify(stdout.trim(), "warning");
							} else {
								ui.notify("kit-agent: harness в порядке", "info");
							}
						} catch {
							/* stale ui — skip */
						}
					},
				);
			} catch {
				/* no-op */
			}
		},
	});
}
