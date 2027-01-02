# Skill: Max for Other AI Agents

Max ships a skill, a short guide that AI agents read. With it, Claude Code, Codex and other agents know Max is on your computer, which command does which job, and when to ask you first. You then ask your agent as usual ("shrink the videos in this folder") and it runs Max.

Install [Max](../installation.md) first: the skill tells an agent how to use `max`, and doesn't include it.

## install

```bash
max skill install                    # for you, in every project
max skill install --project          # only for the project in the current folder
max skill install --agent claude     # only for Claude Code
```

Start a new agent session afterwards.

| `--agent` | Folder | Read by |
|-----------|--------|---------|
| `claude` | `~/.claude/skills/max-cli/` | Claude Code |
| `agents` | `~/.agents/skills/max-cli/` | Codex, Gemini CLI, Cursor, GitHub Copilot, OpenCode |

Without `--agent`, Max writes both. With `--project`, the same folders are made in the current folder, so you can commit them for your team.

After you update Max, run `max skill install` again to get the new version of the skill. When a copy differs from the one in Max, because it's older or you edited it, Max asks before replacing it; `--force` replaces it without asking.

You can also install it with the [skills](https://github.com/vercel-labs/skills) tool, straight from GitHub:

```bash
npx skills add https://github.com/Abubakr-Alsheikh/max-cli/tree/main/src/max_cli/skills/max-cli
```

## show

```bash
max skill show
```

Prints the skill. Use it to read what your agent will be told, or to paste it into an agent that has no skills folder. An agent needs a terminal on your computer to run Max, so a chat website on its own can't.

## What the skill asks agents to do

- Ask you before anything that moves, renames, overwrites or deletes files, and before `--force`.
- Ask you before commands that use your AI key, and before long batches.
- Leave your settings file and its API keys alone.

These are instructions, and an agent can get them wrong. Max's own confirmation questions stay: with no terminal to answer in, a command that asks stops and changes nothing.
