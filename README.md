# AI Wrap

A Spotify-Wrapped-style year in review for your **Claude Code** usage. It reads your local
transcripts and turns them into a story deck of about 20 animated slides in one self-contained HTML file.

```bash
python3 wrap.py --open             # this year → ai-wrap-<year>.html
python3 wrap.py --year 2025        # another year
python3 wrap.py --share            # hides prompt text and project names, for sharing
python3 wrap.py --png              # also export every slide as a 1080x1920 PNG (needs Chrome/Chromium/Edge)
```

Requires Python 3.10+ and nothing else (standard library only). Everything stays on your machine.

## Slides

| # | Slide | Source |
|---|-------|--------|
| 1 | Intro | |
| 2 | Prompts, sessions, projects, active days | typed prompts |
| 3 | Hours together (and Claude's parallel hours) | timestamps, idle gaps > 10 min dropped |
| 4 | Your first prompt of the year | |
| 5 | Top 5 projects | working directory, worktrees collapsed to repo |
| 6 | Top tools + favorite shell command | `tool_use` blocks |
| 7 | Model of the year + model journey | `message.model` |
| 8 | Golden hour (24h clock) | |
| 9 | Biggest month, busiest day, favorite weekday | |
| 10 | Longest streak + year heatmap | |
| 11 | Marathon session + peak parallel Claudes | |
| 12 | Most-repeated prompt ("commit", "go", …) | |
| 13 | Word cloud, words written, biggest paste | |
| 14 | Manners: please / thanks / Esc / swears / "You're absolutely right!" | |
| 15 | Tokens written, context read, thinking time, compactions | `usage` |
| 16 | Lines added/removed, most-edited file, languages | Edit/Write inputs |
| 17 | Subagents, skills, slash commands | |
| 18 | Automations (cron/headless sessions, excluded from your stats) | |
| 19 | API-equivalent cost | recorded `cost-state` or list prices |
| 20 | Your AI personality | heuristic archetype |
| 21 | Shareable summary card | |

Slides with no data for a given user are skipped.

## Controls

Click or tap the right side (or press →/Space) to go forward, the left side (or ←) to go back.
Press **P** for autoplay. Add `#5` to the URL to jump straight to a slide.

## How the data is read

- `~/.claude/projects/**/*.jsonl`: session transcripts, including subagents. Assistant messages are deduplicated by message id.
- `~/.claude/history.jsonl`: every prompt you typed. It fills in sessions whose transcripts Claude Code has already cleaned up (see `cleanupPeriodDays`).
- **Automation detection:** headless (`sdk-*`) sessions, plus one-prompt sessions whose identical prompt repeats 25+ times (cron pings, loops), are counted separately and kept out of your personal stats.
- Set `CLAUDE_CONFIG_DIR` or `--claude-dir` if your config isn't at `~/.claude`.

Generated `ai-wrap-*.html` files contain your personal data and are git-ignored.

## License

MIT, see [LICENSE](LICENSE).
