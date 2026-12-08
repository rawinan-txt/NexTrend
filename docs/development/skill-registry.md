# Skill Registry

Reviewed 2026-12-05. A small set of trusted skills is better than many redundant ones.

## Used (already installed, no installation needed)
| Skill | Source / maintainer | Scope | Purpose | Security | Used for |
|---|---|---|---|---|---|
| superpowers:test-driven-development | Superpowers plugin (synced, user scope) | user | Red-green test-first workflow | Instructions only, no code execution | Trends importer, YouTube quota/client/collector, taxonomy, CLI. Settings/DB were written before their first test run (honest note) |
| superpowers:using-superpowers | same | user | Skill discovery discipline | Instructions only | Session start |
| Agent tool: `web-fetch` | Claude Code built-in | session | Agent A: read official API docs | Read-only fetch | Quota/endpoint/policy verification |
| Agent tool: `general-purpose` | Claude Code built-in | session | Agent F: independent review | Read-only instruction | Security, correctness and spec review |

## Evaluated, not installed
| Candidate | Source / maintainer | Assessment | Decision |
|---|---|---|---|
| `pyright-lsp` | anthropics/claude-plugins-official (Anthropic) | Useful type checking, but needs a **system-wide** `pyright` install (npm/pip -g) | Deferred: system-wide change needs user approval. Ruff covers lint for M1 |
| `security-guidance` v2.0.23 | anthropics/claude-plugins-official (Anthropic) | Adds hooks on every edit plus LLM diff review on Stop. Always-on and broad | Deferred: overlaps the built-in `security-review` and independent review agent |
| `claude-security` v0.13.1 | anthropics/claude-plugins-official (Anthropic) | Heavy multi-agent scanner with a live-view UI that reads settings | Deferred: too heavy for an M1 codebase; reconsider before public deployment |
| Third-party DuckDB/Python skills (web) | various | Not searched in depth. Unverified executable code is out of policy and adds little over the docs | Not pursued |

## Used in Milestone 3 (2026-12-07)
| Skill | Purpose | Notes |
|---|---|---|
| `dataviz` (bundled) | Chart form, color roles, palette validation (`validate_palette.js`), mark specs | Blue/teal pair validated. Tritan dE 6.4, so the second series also gets a dash. Status colors always carry an icon and a label |
| `frontend-design` (plugin) | Copy and anti-template review (sentence case, no eyebrows or middle dots) | Spec palette and fonts given by the user were kept |
| `webapp-testing` (user skill) | Playwright screenshots via `with_server.py` | Drove the preinstalled Microsoft Edge (`channel="msedge"`). No browser download, no system change |
| Agent `general-purpose` | Dashboard Developer (UI), independent QA + security review | Read-only reviewer |

## Available for later milestones
`code-review`, `simplify`, `security-review` (built-in/installed).
