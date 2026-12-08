---
name: ai-wrap
description: Use when the user asks for their AI Wrap / Claude Wrapped / Codex Wrapped / "Spotify Wrapped for AI" / a year-in-review of their Claude Code or Codex usage, or wants shareable slides of their yearly AI-agent stats. Generates an animated story-slide deck (HTML) and optional 1080x1920 PNGs from the local Claude Code and Codex session history.
---

# AI Wrap

## Overview

Builds a Spotify-Wrapped-style year in review of the user's **Claude Code** and
**Codex** usage, plus Antigravity CLI (`agy`) data (experimental). It wraps whichever is installed; with several, a lineup slide compares them:
about 20 animated story slides (top projects, tools, models, golden hour, streaks,
most-repeated prompt, manners, tokens, code shipped, subagents, cost, AI
personality, summary card). It reads only local files and needs no network
or dependencies.

The helper does all the counting. Your job is to run it with the right flags,
check the result and hand the user their highlights. Don't recompute stats yourself.

## Inputs

Invoke as: `/ai-wrap [year] [share] [png]`

| Arg | Meaning | Default |
|-----|---------|---------|
| `year` | calendar year to wrap | current year |
| `claude` / `codex` / `agy` | wrap only one agent (`--source claude\|codex\|agy`) | all found |
| `share` | hide prompt excerpts and replace project names with "Project A, B, …" | off |
| `png` | also export every slide as a 1080×1920 PNG (story format) | off |

Loose phrasing maps naturally: "for sharing" or "anonymized" means `--share`. "As pictures",
"images" or "for Instagram/LinkedIn" means `--png`. "Show project names" means no `--share`.
If the user wants images *and* real project names, use `--png` without `--share`.

## Workflow

1. **Generate**: run the helper from anywhere:
   ```bash
   python3 <skill-directory>/scripts/wrap.py --year <year> --json [--share] [--png] [--open]
   ```
   It writes `~/ai-wrap/ai-wrap-<year>.html` (+ `.json` with the raw stats, and
   `ai-wrap-<year>-slides/*.png` with `--png`). Pass `--out <path.html>` for another
   location and `--name <Name>` if the auto-detected first name (OS full name, then
   `git config user.name`) is wrong. Scanning thousands of transcripts takes seconds,
   and PNG export about 30–60 s. Use `--open` only when the user is at their machine
   and wants to see it.

   **Running inside Codex:** the default sandbox lets the script read `~/.claude` and
   `~/.codex`, but writing `~/ai-wrap/` and launching a browser for `--png` happen
   outside the workspace. Request escalated permissions for that command, or pass
   `--out <workspace>/ai-wrap-<year>.html` if the user prefers the file there.

2. **Read the JSON** (`~/ai-wrap/ai-wrap-<year>.json`) and pick 6–8 highlights for
   your reply: prompts and hours together, #1 project, model of the year, golden
   hour, longest streak, most-repeated prompt, the most surprising manners stat,
   personality. With both agents, add the `lineup` split. Report numbers exactly as
   written; don't round them differently.

3. **Check data coverage.** Claude Code deletes old transcripts (`cleanupPeriodDays`
   in `~/.claude/settings.json`). The helper backfills *prompt* stats from
   `~/.claude/history.jsonl` (`from_history` in the JSON counts those), but tokens,
   tools, models and code only exist where transcripts survive. If `months` show
   activity but `month_tokens` are zero for those months, tell the user that the
   token/tool slides only cover part of the year.

4. **If PNGs were exported**, look at two or three of them (e.g. `-01`, the project
   slide, the summary) to confirm they rendered, not blank or cut off.

5. **Before the user shares**, point out what is in the slides besides numbers:
   the first prompt of the year (quoted verbatim unless `--share`), the automation
   slide's repeated cron/loop prompts, project names, and the API-equivalent cost.
   Offer `--share` or dropping single PNGs.

## Quick Reference

| Need | Command |
|------|---------|
| This year's deck | `python3 <skill-directory>/scripts/wrap.py --open` |
| Another year | add `--year 2025` |
| Shareable, anonymized | add `--share` (= `--private --hide-projects`) |
| Hide only prompt text | add `--private` |
| Slide images | add `--png` (or `--png <dir>`) |
| Raw stats | add `--json` |
| Only one agent | add `--source claude`, `--source codex` or `--source agy` |
| Non-default data dirs | `--claude-dir` / `CLAUDE_CONFIG_DIR`, `--codex-dir` / `CODEX_HOME`, `--agy-dir` |

## Common Mistakes

- **Writing the deck into the user's project.** The default output is `~/ai-wrap/`;
  don't pass an `--out` inside a repo unless the user asks.
- **Counting automation as the user.** Cron pings, loops, headless runs (`claude -p`,
  `codex exec`) and Codex sessions driven by other apps (any originator that isn't
  Codex itself, e.g. an assistant harness) are excluded on purpose and shown on their
  own slide. Don't add them back into "your" totals.
- **Treating cost as a bill.** It's an API-list-price equivalent; subscription users
  paid far less. Codex records no costs, so GPT usage is priced from a rough rate table. Say so.
- **Sharing without `--share` by accident.** The default deck contains real project
  names and a verbatim prompt.
- **Trusting Antigravity numbers blindly.** The agy reader is built from community
  descriptions of an undocumented format. If agy data was included and its totals
  look implausible (e.g. prompts but zero tokens), say the agy figures may be
  incomplete instead of presenting them as fact.
- **PNG export failing.** `--png` needs Chrome, Chromium, Edge or Brave. If none is
  installed, deliver the HTML and say so.
