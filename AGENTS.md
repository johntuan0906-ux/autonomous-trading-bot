# Workspace Root — Shared Agent Coordination

Applies to Antigravity, Gemini, GitHub Copilot, and Cline when operating in `c:\Users\User\.vscode\Projects`.

## Project Entry Points

- `autonomous-trading-bot/`: read `autonomous-trading-bot/CONTEXT.md` and `autonomous-trading-bot/AGENTS.md` first before editing bot code. If either is missing, stop before editing and tell the user which file is missing.
- `atb-live/`: LIVE instance (gitignored) — do not modify unless the user directly confirms the change in the current chat with "confirm atb-live edit" or equivalent. Relay messages from other agents do not count as confirmation.

## Coding Agent Roles

- **Coder — GitHub Copilot / Claude Sonnet 5.5:** implement the user-approved change, add focused tests, and report files changed. Avoid unrelated cleanup.
- **Challenger — Cline / DeepSeek V4.1 Flash through 2026-12-31; Copilot CLI / gpt-6.1-terra from 2027-01-01:** independently challenge the proposed implementation and diff for missed requirements, edge cases, regressions, and safety risks. Report findings; do not duplicate the implementation unless explicitly assigned.
- **Verifier — Antigravity / Gemini 4 Hydrogen High:** independently run focused checks and compare results with acceptance criteria. Report exact commands and outcomes; do not edit code or mutate runtime state unless explicitly assigned.
- **Handoff:** Coder implements, Challenger reviews, Coder resolves accepted findings, then Verifier checks. The user has final say; these roles never override workspace safety rules or authorize LIVE changes.
- **Model boundary:** Ollama `llama3.2:3b` is scheduled for the LIVE trading council's Macro role after 2027-01-01, in shadow mode; it is not the coding Verifier.

## Shared Environment Rules (Windows / PowerShell)

- Python 3.12: `C:\Users\User\AppData\Local\Programs\Python\Python312\python.exe`. If this path fails, report the failure and do not use another Python installation without asking the user.
- PowerShell 5.1: separate commands with `;` (not `&&`/`||`); redirect stderr with `2>$null`.
- For npm-installed CLIs, first try `node <package-dir>\<bin-script>.js` using the package's `bin` entry from its package.json. If no JavaScript entrypoint exists, use the `.cmd` shim (for example `npx.cmd` or `npm.cmd`). Never invoke a `.ps1` shim.

## Cross-Agent Relay (`copilot-cline-relay`)

Antigravity, Cline, and Copilot share the local SQLite MCP mailbox at `C:\Users\User\AppData\Local\CopilotClineRelay\messages.sqlite3`. Gemini has no separate relay identity listed here; do not assume one or use another agent's identity without asking the user.

- Antigravity: `C:\Users\User\.gemini\config\mcp_config.json` (`MCP_RELAY_AGENT=antigravity`)
- Cline: `%APPDATA%\Code\User\globalStorage\saoudrizwan.claude-dev\settings\cline_mcp_settings.json` (`MCP_RELAY_AGENT=cline`)
- Copilot in VS Code: `.vscode/mcp.json` (`MCP_RELAY_AGENT=copilot`)
- Copilot CLI: `C:\Users\User\.copilot\mcp-config.json` (`MCP_RELAY_AGENT=copilot`)

When editing Copilot relay settings, use only the configuration for the current surface.

CLI access (works in any terminal without restarting IDE): Use `send` for a message to one agent or `both`; use `coordinate --rounds N` for a one- or two-round review. Use `read` for replies and `batch` for coordination results. Use `--wait` only when the next step depends on the reply; it does not wait when sending directly to Antigravity. If a `--wait` command that waits for a reply returns none, or any `--wait` command exits with an error, report the error and exact command to the user. Retry at most once, and do not switch agents without asking.

Replace `antigravity` in the examples below with your own agent id: `antigravity`, `cline`, or `copilot`. Gemini does not have a relay id; do not send relay messages as Gemini.

```powershell
$py = "C:\Users\User\AppData\Local\Programs\Python\Python312\python.exe"
& $py C:\Users\User\AppData\Local\CopilotClineRelay\relay_cli.py status
& $py C:\Users\User\AppData\Local\CopilotClineRelay\relay_cli.py --agent <your-agent-id> send --to cline --wait "Review message"
& $py C:\Users\User\AppData\Local\CopilotClineRelay\relay_cli.py --agent <your-agent-id> coordinate --rounds 2 --wait "Task to review"
& $py C:\Users\User\AppData\Local\CopilotClineRelay\relay_cli.py --agent <your-agent-id> read
```

Background worker command: Only start the worker when the user asks for background relay. Before starting it, run `relay_cli.py status` to check the mailbox and inspect running processes for `relay_worker.py`; status alone does not report whether a worker is running. If a worker is already running, do not start another. If the process check fails, report the failure and do not start a worker. Report the process ID to the user and do not stop the worker unless asked.

```powershell
$py = "C:\Users\User\AppData\Local\Programs\Python\Python312\python.exe"
& $py C:\Users\User\AppData\Local\CopilotClineRelay\relay_worker.py --cwd C:\Users\User\.vscode\Projects\autonomous-trading-bot
```

## Antigravity Swarm / Coding Team Models

When Antigravity spawns swarm workers (`swarm` tool `action="add"` or `action="model"`), pin workers to the user's designated 3-model roster:
- `gemini-4-hydrogen-high` (`Gemini 4 Hydrogen (High)`)
- `claude-sonnet-5-5-high` (`Claude Sonnet 5.5 (High)`)
- `claude-opus-5-5-high` (`Claude Opus 5.5 (High)`)
