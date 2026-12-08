# skill-ai-wrap

A skill for [Claude Code](https://docs.anthropic.com/en/docs/claude-code) and [Codex](https://github.com/openai/codex) (with experimental Antigravity CLI / `agy` data support) that turns your AI coding agent usage into a Spotify-Wrapped-style year in review: about 20 animated story slides, as one self-contained HTML file and optionally as 1080×1920 PNGs ready to share.

## What it does

It reads your local session history from Claude Code (`~/.claude/projects/`, `~/.claude/history.jsonl`) Codex (`~/.codex/sessions/`, `~/.codex/history.jsonl`) and Antigravity CLI (`~/.gemini/antigravity-cli/`, experimental), whichever you have, computes stats for one calendar year and renders them as tap-through story slides. If you use both, a lineup slide compares them, and the wording adapts ("You and Claude", "You and Codex", "You and your agents"). Nothing leaves your machine.

### Slides

| # | Slide | # | Slide |
|---|-------|---|-------|
| 1 | Intro | 12 | Most-repeated prompt ("commit", "go", …) |
| 2 | Prompts, sessions, projects, active days | 13 | Word cloud, words written, biggest paste |
| 3 | Hours together (+ parallel agent hours), then your AI lineup if you use both agents | 14 | Manners: please / thanks / Esc / swears / "You're absolutely right!" |
| 4 | Your first prompt of the year | 15 | Tokens written, context read, thinking time, compactions |
| 5 | Top 5 projects | 16 | Lines added/removed, most-edited file, languages |
| 6 | Top tools + favorite shell command | 17 | Subagents, skills, slash commands |
| 7 | Model of the year + model journey | 18 | Automations (cron/headless, excluded from your stats) |
| 8 | Golden hour (24h clock) | 19 | API-equivalent cost |
| 9 | Biggest month, busiest day, favorite weekday | 20 | Your AI personality |
| 10 | Longest streak + year heatmap | 21 | Shareable summary card |
| 11 | Marathon session + peak parallel Claudes | | |

Slides with no data for a given user are skipped.

### Example output

```
~/ai-wrap/
├── ai-wrap-2026.html          # the deck: open in any browser
├── ai-wrap-2026.json          # raw stats (--json)
└── ai-wrap-2026-slides/       # --png
    ├── ai-wrap-2026-01.png    # 1080×1920
    └── …
```

## Installation

Clone it once, then link it into each agent's skills directory:

```bash
git clone https://github.com/lmik/skill-ai-wrap.git ~/Projects/skill-ai-wrap
ln -s ~/Projects/skill-ai-wrap ~/.claude/skills/ai-wrap    # Claude Code
ln -s ~/Projects/skill-ai-wrap ~/.agents/skills/ai-wrap    # Codex
```

Both agents read the same `SKILL.md`. `agents/openai.yaml` adds Codex's display name.

## Usage

```
/ai-wrap [year] [claude|codex] [share] [png]      # Claude Code
$ai-wrap [year] [claude|codex] [share] [png]      # Codex
```

| Arg | Meaning | Example |
|-----|---------|---------|
| `year` | calendar year to wrap (default: current) | `2025` |
| `claude` / `codex` / `agy` | wrap only one agent (default: every one found) | `codex` |
| `share` | hide prompt excerpts and project names | `share` |
| `png` | also export every slide as an image | `png` |

Or just ask: *"make my AI wrap for this year as pictures"*.

### Direct script usage

```bash
python3 scripts/wrap.py --open                 # this year → ~/ai-wrap/ai-wrap-<year>.html
python3 scripts/wrap.py --year 2025            # another year
python3 scripts/wrap.py --source codex         # only Codex (or --source claude / --source agy)
python3 scripts/wrap.py --share                # hides prompt text and project names, for sharing
python3 scripts/wrap.py --png                  # also export 1080x1920 PNGs (needs Chrome/Chromium/Edge/Brave)
python3 scripts/wrap.py --out /tmp/wrap.html --name Sam --json
```

In the deck, click or tap the right side (or press →/Space) to go forward and the left side (←) to go back. Press **P** for autoplay. Add `#5` to the URL to jump to a slide.

### How the data is read

- **Transcripts** (`~/.claude/projects/**/*.jsonl`, subagents included). Assistant messages are deduplicated by message id. Worktrees (`.claude/worktrees/…`, `…/worktrees/<repo>/…`) collapse into their repo's name.
- **Codex rollouts** (`~/.codex/sessions/**/rollout-*.jsonl` and `archived_sessions/`). Tokens come from `token_usage_record` (or `token_count` in older versions), and tools from function calls, including the tools nested inside JS `exec` cells. Shell commands show up as **Shell** and `apply_patch` as **Patch**, with line counts parsed from the patch.
- **Antigravity CLI (experimental).** Google publishes no spec for agy's files, so this reader follows how community parsers describe them and has only been tested against synthetic data (`tests/test_agy.py`). It reads `brain/<id>/.system_generated/logs/transcript_full.jsonl` or `transcript.jsonl`, whichever is larger, since neither is reliably complete. Prompts come from `<USER_REQUEST>` blocks, and tokens (`input_tokens`, `output_tokens`, `cache_read_tokens`) and `tool_calls` from `PLANNER_RESPONSE` steps. The model is taken from "Model Selection" settings changes, and the workspace from `history.jsonl`, `conversation_summaries.db` or `cache/conversation_metadata.json`. Anything unrecognised is skipped. If your numbers look off, please open an issue with a redacted transcript line.
- **History** (`~/.claude/history.jsonl`, `~/.codex/history.jsonl`, `~/.gemini/antigravity-cli/history.jsonl`) backfills prompts for sessions whose transcripts Claude Code has already cleaned up (`cleanupPeriodDays`). Prompt stats then cover the whole year, but token/tool/model stats only cover the transcripts that remain.
- **Automation detection:** headless sessions (`claude -p`, `codex exec`), Codex sessions driven by another app (any `originator` that isn't Codex itself), plus one-prompt sessions whose identical prompt repeats 25+ times (cron pings, loops), get their own slide and are kept out of your personal stats.
- **Active time** sums the gaps between events and drops idle gaps over 10 minutes. "Hours together" is the union across parallel sessions, and Claude's hours are the sum.
- **Cost** uses the cost recorded per session where available, else list prices calibrated against those recordings. Codex records no cost, so GPT models use a rough rate table.
- Set `CLAUDE_CONFIG_DIR` / `--claude-dir`, `CODEX_HOME` / `--codex-dir` or `--agy-dir` if your data isn't in the default location.

## Tests

```bash
python3 -m unittest discover -s tests
```

## Requirements

Python 3.10+ (standard library only, no dependencies). PNG export needs a Chromium-family browser.

## License

MIT
