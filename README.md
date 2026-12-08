# skill-ai-wrap

A [Claude Code](https://docs.anthropic.com/en/docs/claude-code) skill that turns your Claude Code usage into a Spotify-Wrapped-style year in review: about 20 animated story slides, as one self-contained HTML file and optionally as 1080×1920 PNGs ready to share.

## What it does

It reads your local Claude Code data (session transcripts in `~/.claude/projects/` and typed prompts in `~/.claude/history.jsonl`), computes stats for one calendar year and renders them as tap-through story slides. Nothing leaves your machine.

### Slides

| # | Slide | # | Slide |
|---|-------|---|-------|
| 1 | Intro | 12 | Most-repeated prompt ("commit", "go", …) |
| 2 | Prompts, sessions, projects, active days | 13 | Word cloud, words written, biggest paste |
| 3 | Hours together (+ Claude's parallel hours) | 14 | Manners: please / thanks / Esc / swears / "You're absolutely right!" |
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

Clone into your Claude Code skills directory:

```bash
git clone https://github.com/lmik/skill-ai-wrap.git ~/.claude/skills/ai-wrap
```

or clone anywhere and symlink it: `ln -s /path/to/skill-ai-wrap ~/.claude/skills/ai-wrap`.

## Usage

```
/ai-wrap [year] [share] [png]
```

| Arg | Meaning | Example |
|-----|---------|---------|
| `year` | calendar year to wrap (default: current) | `2025` |
| `share` | hide prompt excerpts and project names | `share` |
| `png` | also export every slide as an image | `png` |

Or just ask: *"make my AI wrap for this year as pictures"*.

### Direct script usage

```bash
python3 scripts/wrap.py --open                 # this year → ~/ai-wrap/ai-wrap-<year>.html
python3 scripts/wrap.py --year 2025            # another year
python3 scripts/wrap.py --share                # hides prompt text and project names, for sharing
python3 scripts/wrap.py --png                  # also export 1080x1920 PNGs (needs Chrome/Chromium/Edge/Brave)
python3 scripts/wrap.py --out /tmp/wrap.html --name Sam --json
```

In the deck, click or tap the right side (or press →/Space) to go forward and the left side (←) to go back. Press **P** for autoplay. Add `#5` to the URL to jump to a slide.

### How the data is read

- **Transcripts** (`~/.claude/projects/**/*.jsonl`, subagents included). Assistant messages are deduplicated by message id. Worktrees (`.claude/worktrees/…`, `…/worktrees/<repo>/…`) collapse into their repo's name.
- **History** (`~/.claude/history.jsonl`) backfills prompts for sessions whose transcripts Claude Code has already cleaned up (`cleanupPeriodDays`). Prompt stats then cover the whole year, but token/tool/model stats only cover the transcripts that remain.
- **Automation detection:** headless (`sdk-*`) sessions, plus one-prompt sessions whose identical prompt repeats 25+ times (cron pings, loops), get their own slide and are kept out of your personal stats.
- **Active time** sums the gaps between events and drops idle gaps over 10 minutes. "Hours together" is the union across parallel sessions, and Claude's hours are the sum.
- **Cost** uses the cost recorded per session where available, else list prices calibrated against those recordings.
- Set `CLAUDE_CONFIG_DIR` or `--claude-dir` if your config isn't at `~/.claude`.

## Requirements

Python 3.10+ (standard library only, no dependencies). PNG export needs a Chromium-family browser.

## License

MIT
