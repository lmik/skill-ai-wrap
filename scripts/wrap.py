#!/usr/bin/env python3
"""AI Wrap — a year-in-review of your AI coding agent usage, presented as story slides.

Reads the local transcripts of Claude Code (~/.claude/projects/**/*.jsonl), Codex
(~/.codex/sessions/**/rollout-*.jsonl) and, experimentally, Antigravity CLI / agy
(~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript*.jsonl), computes
stats for one calendar year and writes a single self-contained HTML file.

Usage:
    python3 scripts/wrap.py                       # current year -> ~/ai-wrap/ai-wrap-<year>.html
    python3 scripts/wrap.py --year 2025 --name Sam --share --png --open

Standard library only. Nothing leaves your machine.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import re
import subprocess
import sys
import webbrowser
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "template.html"

# --------------------------------------------------------------------------- helpers

TS_CACHE: dict[str, dt.datetime] = {}


def parse_ts(s):
    """ISO timestamp (UTC, with Z) or epoch ms -> local naive datetime."""
    if s is None:
        return None
    try:
        if isinstance(s, (int, float)):
            return dt.datetime.fromtimestamp(s / 1000)
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
    except Exception:
        return None


def project_name(cwd: str | None, fallback: str) -> str:
    """Collapse worktrees and sub-dirs into a readable project name."""
    if not cwd:
        # directory names look like -Users-me-Projects-foo; take the tail
        return fallback.strip("-").split("-")[-1] or "unknown"
    p = cwd.rstrip("/")
    if "/.claude/worktrees/" in p:
        p = p.split("/.claude/worktrees/")[0]
    elif "/worktrees/" in p:
        tail = p.split("/worktrees/", 1)[1]
        return tail.split("/")[0] or "unknown"
    home_like = re.fullmatch(r"/(Users|home)/[^/]+", p) or p == str(Path.home())
    if home_like:
        return "~ (home)"
    return os.path.basename(p) or p


SKIP_PREFIXES = (
    "<command-", "<local-command", "<task-notification", "<bash-", "<system-reminder",
    "[Request interrupted", "Caveat:", "This session is being continued", "<user-prompt-submit-hook",
    "Base directory for this skill", "<hc ", "Another Claude session",
)

LANG_BY_EXT = {
    "py": "Python", "ts": "TypeScript", "tsx": "TypeScript", "js": "JavaScript", "jsx": "JavaScript",
    "mjs": "JavaScript", "cjs": "JavaScript", "cs": "C#", "razor": "C#", "cshtml": "C#", "go": "Go",
    "rs": "Rust", "java": "Java", "kt": "Kotlin", "swift": "Swift", "rb": "Ruby", "php": "PHP",
    "c": "C", "h": "C", "cpp": "C++", "cc": "C++", "hpp": "C++", "md": "Markdown", "mdx": "Markdown",
    "html": "HTML", "css": "CSS", "scss": "CSS", "vue": "Vue", "svelte": "Svelte", "sql": "SQL",
    "sh": "Shell", "zsh": "Shell", "bash": "Shell", "ps1": "PowerShell", "json": "JSON",
    "yml": "YAML", "yaml": "YAML", "toml": "TOML", "xml": "XML", "csproj": "XML", "xaml": "XAML",
    "dart": "Dart", "lua": "Lua", "ex": "Elixir", "exs": "Elixir", "scala": "Scala", "r": "R",
    "ipynb": "Jupyter", "tf": "Terraform", "dockerfile": "Docker", "graphql": "GraphQL", "proto": "Protobuf",
}

STOPWORDS = set("""
a an the and or but if then else of to in on at by for with from as is are was were be been being it its
this that these those i you he she we they me my your our their them us do does did done have has had not no
yes so just can could would should will shall may might must also than too very there here what which who whom
how when where why all any some each every more most other such only own same into over under again further
once about above below up down out off between through during before after while because until both few nor
let lets let's please pls thanks thank make sure use using now need want get got like one two new see still
im i'm it's don't dont doesn't isn't can't cant ok okay yeah via etc
der die das und oder aber wenn dann sonst von zu im in am an auf für mit aus als ist sind war waren sein es
dies diese dieser dieses ich du er sie wir ihr mich mir dich dir uns euch nicht kein keine ja nein so auch
noch nur schon sehr hier da was wer wie wo warum alle jede jeder mehr bitte danke mal den dem des ein eine
einen einem einer eines bei nach vor um durch über unter zum zur wird werden wurde kann können soll sollte
muss müssen hat haben habe gibt jetzt dass
""".split())

POLITE = re.compile(r"\b(please|pls|plz|bitte)\b", re.I)
THANKS = re.compile(r"\b(thanks|thank you|thx|ty|danke|merci)\b", re.I)
SWEAR = re.compile(r"\b(fuck\w*|shit\w*|damn\w*|wtf|crap|scheiße\w*|scheisse\w*|verdammt\w*|kacke|mist)\b", re.I)
ABS_RIGHT = re.compile(r"you'?re absolutely right|du hast völlig recht|du hast absolut recht", re.I)
WORD = re.compile(r"[a-zA-ZäöüÄÖÜß][a-zA-ZäöüÄÖÜß\-']{2,}")
BASH_SPLIT = re.compile(r"&&|\|\||;|\|")
NOISE = re.compile(r"```.*?```|`[^`]*`|https?://\S+|\S*[/\\]\S*|\S+\.\w{1,5}\b|<[^>]+>", re.S)


def prompt_text(content):
    if isinstance(content, str):
        return content, 0
    if isinstance(content, list):
        texts, imgs = [], 0
        for c in content:
            if not isinstance(c, dict):
                continue
            t = c.get("type")
            if t == "tool_result":
                return None, 0
            if t == "text":
                texts.append(c.get("text", ""))
            elif t == "image":
                imgs += 1
        return "\n".join(texts), imgs
    return None, 0


# --------------------------------------------------------------------------- per-file scan


def new_out():
    return {
        "asst": [],       # (msgid, ts_iso, model, in, out, cache_read, cache_create, session, think_ms)
        "tools": [],      # (tool_id, name, ts_iso, detail)
        "prompts": [],    # (uuid, ts_iso, session, text, images, entry)
        "cmds": [],       # (uuid, ts_iso, slash-command)
        "interrupts": [],  # uuid
        "compactions": [],  # uuid
        "abs_right": [],  # msg ids
        "cost": {},       # session -> cost-state
        "sessions": {},   # session -> {project, sub, entry, first, last}
        "events": [],     # (session, ts_iso)  any timestamped activity, for active time
    }


def scan_file(args):
    """Return a compact list of events from one transcript file (runs in a worker)."""
    path, year, kind, *ctx = args
    try:
        if kind == "agy":
            return scan_agy(path, year, ctx[0] if ctx else {})
        return scan_codex(path, year) if kind == "codex" else scan_claude(path, year)
    except Exception as e:  # one corrupt file must not sink the whole wrap
        print(f"  skipped {path}: {e}", file=sys.stderr)
        return new_out()


def scan_claude(path, year):
    ystr = str(year)
    is_sub = "/subagents/" in path
    dirname = Path(path).parent.name if not is_sub else Path(path).parent.parent.parent.name
    out = new_out()
    cwd = None
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return out
    with fh:
        for line in fh:
            # cheap pre-filter: skip giant request blobs and bookkeeping records
            head = line[:160]
            if '"api-request' in head or '"file-history' in head or '"queue-operation' in head:
                continue
            if ystr not in line and '"cost-state"' not in head:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            t = d.get("type")
            if t == "cost-state":
                out["cost"][d.get("sessionId")] = {
                    "total": d.get("totalCostUSD") or 0,
                    "models": {m: (u.get("costUSD") or 0) for m, u in (d.get("modelUsage") or {}).items()},
                    "start": d.get("startTime"),
                }
                continue
            if t not in ("user", "assistant"):
                continue
            ts = d.get("timestamp")
            if not ts or not ts.startswith(ystr[:3]):
                continue
            sess = d.get("sessionId") or d.get("session_id") or Path(path).stem
            if d.get("cwd") and not cwd:
                cwd = d["cwd"]
            if not is_sub:  # subagent files share the parent's sessionId
                s = out["sessions"].setdefault(sess, {"cwd": None, "entry": None, "agent": "Claude Code"})
                if d.get("cwd") and not s["cwd"]:
                    s["cwd"] = d["cwd"]
                if d.get("entrypoint") and not s["entry"]:
                    s["entry"] = d["entrypoint"]
            msg = d.get("message") or {}
            if t == "assistant":
                model = msg.get("model") or "?"
                if model == "<synthetic>":
                    continue
                if not is_sub:
                    out["events"].append((sess, ts))
                u = msg.get("usage") or {}
                mid = msg.get("id") or d.get("uuid")
                out["asst"].append((
                    mid, ts, model, u.get("input_tokens") or 0, u.get("output_tokens") or 0,
                    u.get("cache_read_input_tokens") or 0, u.get("cache_creation_input_tokens") or 0,
                    sess, d.get("thinkingDurationMs") or 0, is_sub,
                ))
                for c in msg.get("content") or []:
                    if not isinstance(c, dict):
                        continue
                    if c.get("type") == "tool_use":
                        out["tools"].append((c.get("id") or mid, c.get("name") or "?", ts, tool_detail(c), sess))
                    elif c.get("type") == "text" and not is_sub:
                        if ABS_RIGHT.search(c.get("text") or ""):
                            out["abs_right"].append(mid)
                continue
            # user record
            if d.get("isSidechain") or is_sub:
                continue
            text, imgs = prompt_text(msg.get("content"))
            if text is None:
                continue
            out["events"].append((sess, ts))
            uid = d.get("uuid") or f"{sess}:{ts}"
            stripped = text.lstrip()
            if stripped.startswith("[Request interrupted"):
                out["interrupts"].append(uid)
                continue
            if stripped.startswith("This session is being continued") or d.get("isCompactSummary"):
                out["compactions"].append(uid)
                continue
            m = re.search(r"<command-name>(/[^<\s]+)</command-name>", text[:400])
            if m:
                out["cmds"].append((uid, ts, m.group(1)))
                continue
            if d.get("isMeta"):
                continue
            origin = d.get("origin") or {}
            if isinstance(origin, dict) and origin.get("kind") not in (None, "human"):
                continue
            if d.get("promptSource") in ("system", "sdk"):
                continue
            if stripped.startswith(SKIP_PREFIXES) or not stripped and not imgs:
                continue
            out["prompts"].append((uid, ts, sess, text[:4000], imgs, len(text)))
    for sess, s in out["sessions"].items():
        s["project"] = project_name(s["cwd"] or cwd, dirname)
        del s["cwd"]
    return out


CODEX_FIRST_PARTY = re.compile(r"^(codex|Codex)")
CODEX_SHELL = {"exec_command", "shell", "local_shell", "shell_command", "container.exec"}
JS_CMD = re.compile(r'\bcmd\s*:\s*"((?:[^"\\]|\\.)*)"')
JS_TOOL = re.compile(r"\btools\.(\w+)\(")
CODEX_SKIP = ("<environment_context>", "<user_instructions>", "<permissions instructions>", "# AGENTS.md",
              "<turn_aborted>", "<subagent_notification>", "<user_shell_command>")


def codex_tool_name(name):
    if name in CODEX_SHELL:
        return "Shell"
    if name == "apply_patch":
        return "Patch"
    return name


def shell_progs(cmd):
    progs = []
    for seg in BASH_SPLIT.split((cmd or "")[:2000]):
        words = seg.strip().split()
        while words and ("=" in words[0] or words[0] in ("sudo", "time", "env", "nohup", "exec", "(", "{")):
            words = words[1:]
        if words:
            w = os.path.basename(words[0].strip("()'\"`"))
            if w and re.fullmatch(r"[\w.+-]{1,30}", w):
                progs.append(w)
    return progs[:6]


def patch_files(text):
    """Parse an apply_patch envelope into [(file, added, removed)]."""
    if "\\n" in text and text.count("\n") < 3:  # patch embedded in a JS string literal
        text = text.replace("\\n", "\n").replace('\\"', '"')
    files, cur = [], None
    for line in text.splitlines():
        m = re.match(r"\*\*\* (Add|Update|Delete) File: (.+)", line)
        if m:
            cur = [m.group(2).strip(), 0, 0]
            files.append(cur)
        elif cur and line.startswith("+") and not line.startswith("+++"):
            cur[1] += 1
        elif cur and line.startswith("-") and not line.startswith("---"):
            cur[2] += 1
    return [tuple(f) for f in files]


def scan_codex(path, year):
    """Codex CLI rollout files: one session per file, typed records under `payload`."""
    ystr = str(year)
    out = new_out()
    sess = Path(path).stem
    model = "?"
    meta = {"cwd": None, "entry": None, "agent": "Codex"}
    is_sub = harness = False
    saw_user_items = False
    fallback_prompts = []
    usage_records = 0
    token_counts = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                d = json.loads(line)
            except Exception:
                continue
            t, p, ts = d.get("type"), d.get("payload"), d.get("timestamp") or ""
            if not isinstance(p, dict):
                continue
            if t == "session_meta":
                sess = p.get("id") or sess
                meta["cwd"] = p.get("cwd")
                orig, src = p.get("originator") or "", p.get("source")
                if isinstance(src, dict) and "subagent" in src:
                    is_sub = True
                    sub = src["subagent"]
                    kind = sub.get("other") if isinstance(sub, dict) and sub.get("other") else "subagent"
                    out["tools"].append((f"sub:{sess}", "Agent", ts, {"type": str(kind), "model": None}, sess))
                elif orig and not CODEX_FIRST_PARTY.match(orig):
                    harness = True  # driven by another app (e.g. a chat assistant), not typed by you
                    meta["entry"] = f"harness:{orig}"
                elif src == "exec":
                    meta["entry"] = "sdk-codex-exec"
                else:
                    meta["entry"] = "cli"
                continue
            if not ts.startswith(ystr[:3]):
                continue
            if t == "turn_context":
                model = p.get("model") or model
                meta["cwd"] = meta["cwd"] or p.get("cwd")
                continue
            if harness:
                continue
            pt = p.get("type")
            if t == "token_usage_record" or (t == "event_msg" and pt == "token_count"):
                if t == "token_usage_record":
                    u = p.get("usage") or {}
                    usage_records += 1
                    rid = p.get("response_id") or f"{sess}:{ts}"
                else:
                    u = ((p.get("info") or {}).get("last_token_usage")) or {}
                    rid = f"{sess}:tc:{ts}"
                inp, cached = u.get("input_tokens") or 0, u.get("cached_input_tokens") or 0
                rec = (rid, ts, model, max(inp - cached, 0), u.get("output_tokens") or 0, cached,
                       u.get("cache_write_input_tokens") or 0, sess, 0, is_sub)
                (out["asst"] if t == "token_usage_record" else token_counts).append(rec)
                if not is_sub:
                    out["events"].append((sess, ts))
                continue
            if t == "response_item" and pt in ("function_call", "custom_tool_call"):
                name = p.get("name") or "?"
                cid = p.get("call_id") or p.get("id") or f"{sess}:{ts}"
                raw = p.get("input") if pt == "custom_tool_call" else p.get("arguments")
                raw = raw if isinstance(raw, str) else json.dumps(raw or "")
                calls = []
                if name == "exec" and pt == "custom_tool_call":  # JS orchestration cell: count nested tools
                    nested = JS_TOOL.findall(raw) or ["exec"]
                    cmds = [bytes(c, "utf-8").decode("unicode_escape", "ignore") for c in JS_CMD.findall(raw)]
                    for i, n in enumerate(nested):
                        det = None
                        if n in CODEX_SHELL:
                            det = {"progs": shell_progs(cmds.pop(0) if cmds else "")}
                        elif n == "apply_patch":
                            det = {"files": patch_files(raw)}
                        calls.append((f"{cid}:{i}", codex_tool_name(n), det))
                else:
                    det = None
                    if name in CODEX_SHELL:
                        try:
                            a = json.loads(raw)
                            cmd = a.get("cmd") or a.get("command")
                            cmd = cmd[-1] if isinstance(cmd, list) and cmd else cmd
                        except Exception:
                            cmd = ""
                        det = {"progs": shell_progs(cmd if isinstance(cmd, str) else "")}
                    elif name == "apply_patch":
                        det = {"files": patch_files(raw)}
                    calls.append((cid, codex_tool_name(name), det))
                for tid, n, det in calls:
                    out["tools"].append((tid, n, ts, det, sess))
                continue
            if is_sub:
                continue
            if t == "compacted":
                out["compactions"].append(f"{sess}:{ts}")
                continue
            if t == "event_msg" and pt == "turn_aborted" and p.get("reason") == "interrupted":
                out["interrupts"].append(f"{sess}:{p.get('turn_id') or ts}")
                continue
            texts = None
            if t == "event_msg" and pt == "item_completed" and (p.get("item") or {}).get("type") == "UserMessage":
                item = p["item"]
                saw_user_items = True
                texts = (item.get("id") or f"{sess}:{ts}", item.get("content") or [])
            elif t == "event_msg" and pt == "user_message" and isinstance(p.get("message"), str):
                fallback_prompts.append((f"{sess}:{ts}", ts, p["message"], len(p.get("images") or [])))
                continue
            if texts:
                uid, content = texts
                text = "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
                imgs = sum(1 for c in content if isinstance(c, dict) and "image" in (c.get("type") or ""))
                out["events"].append((sess, ts))
                stripped = text.strip()
                if stripped.startswith("/"):
                    out["cmds"].append((uid, ts, stripped.split()[0]))
                elif (stripped or imgs) and not stripped.startswith(CODEX_SKIP):
                    out["prompts"].append((uid, ts, sess, text[:4000], imgs, len(text)))
    if not usage_records:
        out["asst"].extend(token_counts)
    if not saw_user_items and not is_sub and not harness:  # older Codex versions
        for uid, ts, text, imgs in fallback_prompts:
            stripped = text.strip()
            if stripped and not stripped.startswith(CODEX_SKIP):
                out["events"].append((sess, ts))
                out["prompts"].append((uid, ts, sess, text[:4000], imgs, len(text)))
    if not is_sub:
        meta["project"] = project_name(meta.pop("cwd"), "codex")
        out["sessions"][sess] = meta
    return out


# ---- Antigravity CLI (agy) — EXPERIMENTAL --------------------------------------------
# Built from community descriptions of the on-disk format (no official docs), so every
# field is read defensively and anything unrecognised is skipped rather than guessed.

AGY_SHELL = {"run_command", "run_terminal_command", "execute_command"}
AGY_EDIT = {"write_to_file", "replace_file_content", "multi_replace_file_content", "edit_file",
            "str_replace_placeholder", "apply_patch", "create_file"}
AGY_NAMES = {"view_file": "Read", "read_file": "Read", "grep_search": "Grep", "list_dir": "LS",
             "find_by_name": "Glob", "search_web": "WebSearch", "read_url_content": "WebFetch"}
AGY_REQ = re.compile(r"<USER_REQUEST>\n?([\s\S]*?)\n?</USER_REQUEST>")
AGY_META = re.compile(r"<(ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>[\s\S]*?</\1>")
AGY_MODEL = re.compile(r"setting `Model Selection` from .*? to (.+?)\.(?=\s|<|$)")  # versions contain dots


def agy_ts(v):
    """created_at in unknown format (ISO string, epoch s/ms/µs, numeric string) -> UTC ISO 'Z'."""
    if v is None or v == "":
        return None
    try:
        if isinstance(v, (int, float)) or (isinstance(v, str) and re.fullmatch(r"\d+(\.\d+)?", v.strip())):
            x = float(v)
            x = x / 1e6 if x > 1e14 else x / 1e3 if x > 1e11 else x
            t = dt.datetime.fromtimestamp(x, dt.timezone.utc)
        elif isinstance(v, str):
            s = re.sub(r"(\.\d{6})\d+", r"\1", v.strip()).replace("Z", "+00:00")
            t = dt.datetime.fromisoformat(s)
            if t.tzinfo is None:
                t = t.astimezone()
        else:
            return None
        return t.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    except Exception:
        return None


def agy_args(args):
    """Tool args may be a JSON string, and values may themselves be JSON-encoded strings."""
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except Exception:
            return {}
    if not isinstance(args, dict):
        return {}
    out = {}
    for k, v in args.items():
        if isinstance(v, str):
            try:
                dv = json.loads(v)
                v = dv if isinstance(dv, (str, list, dict)) else v
            except Exception:
                pass
        out[k] = v
    return out


def first_str(d, keys):
    for k in keys:
        v = d.get(k)
        if isinstance(v, str) and v:
            return v
    return None


def agy_tool(name, args):
    """Map an agy tool call to (display name, aggregation detail)."""
    a = agy_args(args)
    if name in AGY_SHELL:
        return "Shell", {"progs": shell_progs(first_str(a, ("CommandLine", "commandLine", "Command", "command", "cmd")) or "")}
    if name in AGY_EDIT:
        if name == "apply_patch":
            return "Patch", {"files": patch_files(first_str(a, ("patch", "input", "Patch")) or "")}
        f = first_str(a, ("TargetFile", "AbsolutePath", "FilePath", "file_path", "Path", "path"))
        add = count_lines(first_str(a, ("CodeContent", "ReplacementContent", "NewContent", "Content", "content",
                                        "new_string", "CodeEdit")))
        rm = count_lines(first_str(a, ("TargetContent", "old_string")))
        for chunk in a.get("ReplacementChunks") or []:
            if isinstance(chunk, dict):
                add += count_lines(chunk.get("ReplacementContent"))
                rm += count_lines(chunk.get("TargetContent"))
        return "Edit", ({"file": f, "add": add, "rm": rm} if f else None)
    if name in AGY_NAMES:
        disp = AGY_NAMES[name]
        f = first_str(a, ("AbsolutePath", "TargetFile", "file_path", "Path", "path"))
        return disp, ({"file": f} if disp == "Read" and f else None)
    return name, None


def scan_agy(path, year, ctx):
    """One agy conversation: <root>/brain/<uuid>/.system_generated/logs/transcript*.jsonl."""
    ystr = str(year)
    out = new_out()
    sess = ctx.get("id") or Path(path).parents[2].name
    is_sub = bool(ctx.get("sub"))
    model = ctx.get("model") or "gemini"
    cwd = ctx.get("workspace")
    last_ts = ctx.get("ts")
    if not last_ts:
        try:
            last_ts = dt.datetime.fromtimestamp(os.path.getmtime(path), dt.timezone.utc).isoformat().replace("+00:00", "Z")
        except OSError:
            last_ts = None
    seen = set()
    with open(path, encoding="utf-8", errors="replace") as fh:
        for i, line in enumerate(fh):
            try:
                st = json.loads(line)
            except Exception:
                continue
            if not isinstance(st, dict):
                continue
            ts = agy_ts(st.get("created_at")) or last_ts
            if not ts:
                continue
            last_ts = ts
            if not ts.startswith(ystr[:3]):
                continue
            typ = st.get("type") or ""
            idx = st.get("step_index", i)
            content = st.get("content") if isinstance(st.get("content"), str) else ""
            if typ in ("USER_INPUT", "USER_MESSAGE"):
                m = AGY_MODEL.search(content)
                if m:
                    model = m.group(1).strip()
                if is_sub:
                    continue
                reqs = AGY_REQ.findall(content)
                text = "\n".join(reqs) if reqs else AGY_META.sub("", content)
                text = text.strip()
                key = (idx, text)
                if key in seen:  # re-sent requests are logged again with the same step_index
                    continue
                seen.add(key)
                imgs = len(st.get("media") or []) if isinstance(st.get("media"), list) else 0
                out["events"].append((sess, ts))
                uid = f"agy:{sess}:{idx}:{hash(text) & 0xffffffff}"
                if text.startswith("/"):
                    out["cmds"].append((uid, ts, text.split()[0]))
                elif text or imgs:
                    out["prompts"].append((uid, ts, sess, text[:4000], imgs, len(text)))
            elif typ in ("PLANNER_RESPONSE", "ASSISTANT_STEP"):
                if not is_sub:
                    out["events"].append((sess, ts))
                num = lambda k: st.get(k) if isinstance(st.get(k), (int, float)) else 0
                out["asst"].append((f"agy:{sess}:{idx}", ts, model, num("input_tokens"), num("output_tokens"),
                                    num("cache_read_tokens"), 0, sess, 0, is_sub))
                for j, tc in enumerate(st.get("tool_calls") or []):
                    if not isinstance(tc, dict):
                        continue
                    disp, det = agy_tool(tc.get("name") or "?", tc.get("args"))
                    if not cwd:
                        cwd = first_str(agy_args(tc.get("args")), ("Cwd", "cwd"))
                    out["tools"].append((f"agy:{sess}:{idx}:{j}", disp, ts, det, sess))
            elif typ == "CHECKPOINT" and content.lstrip().startswith("# Resuming from a compaction") and not is_sub:
                out["compactions"].append(f"agy:{sess}:{idx}")
    if is_sub:
        out["tools"].append((f"agy-sub:{sess}", "Agent", last_ts or "", {"type": "subagent", "model": None}, sess))
    else:
        out["sessions"][sess] = {"project": project_name(cwd, "antigravity"), "entry": "cli", "agent": "Antigravity"}
    return out


def file_uri_path(u):
    from urllib.parse import unquote, urlparse
    if not isinstance(u, str):
        return None
    if u.startswith("file://"):
        return unquote(urlparse(u).path)
    return u if u.startswith("/") else None


def agy_index(root: Path):
    """Per-conversation context for agy: workspace, sub-agent flag, model, a fallback timestamp."""
    idx = collections.defaultdict(dict)
    hist = root / "history.jsonl"
    if hist.is_file():
        with open(hist, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                cid = d.get("conversationId")
                if cid and d.get("workspace"):
                    idx[cid]["workspace"] = d["workspace"]
                if cid and d.get("timestamp"):
                    idx[cid]["ts"] = agy_ts(d["timestamp"])
    db = root / "conversation_summaries.db"
    if db.is_file():
        try:
            import sqlite3
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
            cols = {r[1] for r in con.execute("PRAGMA table_info(conversation_summaries)")}
            want = [c for c in ("conversation_id", "workspace_uris", "parent_conversation_id", "nesting_depth") if c in cols]
            if "conversation_id" in want:
                for row in con.execute(f"SELECT {', '.join(want)} FROM conversation_summaries"):
                    r = dict(zip(want, row))
                    e = idx[r["conversation_id"]]
                    try:
                        uris = json.loads(r.get("workspace_uris") or "[]")
                    except Exception:
                        uris = []
                    ws = next((p for p in map(file_uri_path, uris if isinstance(uris, list) else []) if p), None)
                    if ws and not e.get("workspace"):
                        e["workspace"] = ws
                    if r.get("parent_conversation_id") or (r.get("nesting_depth") or 0) > 0:
                        e["sub"] = True
            con.close()
        except Exception as ex:
            print(f"  agy: could not read {db.name}: {ex}", file=sys.stderr)
    meta = root / "cache" / "conversation_metadata.json"
    if meta.is_file():
        try:
            for cid, m in (json.loads(meta.read_text()).get("conversations") or {}).items():
                ws = next((p for p in map(file_uri_path, m.get("WorkspaceURIs") or []) if p), None)
                if ws and not idx[cid].get("workspace"):
                    idx[cid]["workspace"] = ws
        except Exception:
            pass
    root_model = None
    try:
        root_model = json.loads((root / "settings.json").read_text()).get("model")
    except Exception:
        pass
    jobs = []
    brain = root / "brain"
    if brain.is_dir():
        for conv in brain.iterdir():
            logs = conv / ".system_generated" / "logs"
            cands = [f for f in (logs / "transcript_full.jsonl", logs / "transcript.jsonl") if f.is_file()]
            if not cands:
                continue
            best = max(cands, key=lambda f: f.stat().st_size)  # neither file is reliably complete
            e = dict(idx.get(conv.name, {}))
            e["id"] = conv.name
            try:
                e["model"] = json.loads((conv / "settings.json").read_text()).get("model") or root_model
            except Exception:
                e["model"] = root_model
            jobs.append((str(best), e))
    return jobs


def tool_detail(c):
    """Small, tool-specific payload for later aggregation."""
    name = c.get("name") or ""
    inp = c.get("input") or {}
    if not isinstance(inp, dict):
        return None
    if name in ("Edit", "MultiEdit", "Write", "NotebookEdit"):
        added = removed = 0
        if name == "Edit":
            added = count_lines(inp.get("new_string"))
            removed = count_lines(inp.get("old_string"))
        elif name == "MultiEdit":
            for e in inp.get("edits") or []:
                added += count_lines(e.get("new_string"))
                removed += count_lines(e.get("old_string"))
        elif name == "Write":
            added = count_lines(inp.get("content"))
        return {"file": inp.get("file_path") or inp.get("notebook_path"), "add": added, "rm": removed}
    if name == "Bash":
        return {"progs": shell_progs(inp.get("command") or "")}
    if name in ("Agent", "Task"):
        return {"type": inp.get("subagent_type") or "general-purpose", "model": inp.get("model")}
    if name == "Skill":
        return {"skill": inp.get("skill") or inp.get("command")}
    if name == "Read":
        return {"file": inp.get("file_path")}
    return None


def count_lines(s):
    if not s:
        return 0
    return s.count("\n") + (0 if s.endswith("\n") else 1)


# --------------------------------------------------------------------------- aggregation

# Rough public list prices in $ per million tokens (input, output). Used only when a
# session has no recorded cost; calibrated against recorded costs when available.
PRICES = {
    "opus": (5.0, 25.0), "sonnet": (3.0, 15.0), "haiku": (1.0, 5.0), "fable": (15.0, 75.0),
    "flash": (0.3, 2.5), "gemini": (1.25, 10.0),  # before "mini": "gemini" contains "mini"
    "mini": (0.25, 2.0), "gpt": (1.25, 10.0), "codex": (1.25, 10.0), "o3": (2.0, 8.0), "o4": (1.1, 4.4),
}
LEGACY_OPUS = (15.0, 75.0)  # Opus 4.0 / 4.1


def price_for(model: str):
    m = model.lower()
    if "opus-4-1" in m or "opus-4-2025" in m or "opus-4-0" in m or "claude-3-opus" in m:
        return LEGACY_OPUS
    for k, v in PRICES.items():
        if k in m:
            return v
    return PRICES["sonnet"]


def est_cost(model, i, o, cr, cc):
    pin, pout = price_for(model)
    return (i * pin + o * pout + cr * pin * 0.1 + cc * pin * 1.25) / 1e6


def pretty_model(m: str) -> str:
    if m.lower().startswith("gpt-"):  # gpt-5.6-sol -> GPT-5.6 Sol, gpt-5-codex -> GPT-5 Codex
        parts = m.split("-")
        return f"GPT-{parts[1]} " + " ".join(x.title() for x in parts[2:]) if len(parts) > 1 else m.upper()
    if " " in m or "(" in m:  # already a display name, e.g. agy's "Gemini 3.5 Pro (High)"
        return m
    if not m.startswith("claude"):
        return " ".join(x.title() if x.isalpha() else x for x in m.split("-"))
    m = re.sub(r"-\d{8}$", "", m.replace("claude-", ""))
    parts = m.split("-")
    fam = None
    nums = []
    for p in parts:
        if p.isdigit():
            nums.append(p)
        elif fam is None:
            fam = p
    if fam is None:
        return m
    if fam[0].isdigit():  # claude-3-5-sonnet style
        return m.title()
    return f"{fam.title()} {'.'.join(nums)}".strip()


def model_family(m: str) -> str:
    for k in ("opus", "sonnet", "haiku", "fable"):
        if k in m.lower():
            return k.title()
    if m.lower().startswith(("gpt", "o1", "o3", "o4", "codex")):
        return "GPT"
    if "gemini" in m.lower():
        return "Gemini"
    return "Other"


def streak(days: set[dt.date]):
    best = cur = 0
    best_end = None
    prev = None
    for d in sorted(days):
        cur = cur + 1 if prev and (d - prev).days == 1 else 1
        if cur > best:
            best, best_end = cur, d
        prev = d
    start = best_end - dt.timedelta(days=best - 1) if best_end else None
    return best, start, best_end


def load_history(path: Path, year: int, agent="Claude Code"):
    """history.jsonl keeps every prompt typed locally, even after transcripts are cleaned up.

    Claude Code: {display, timestamp(ms), project, sessionId}; Codex: {text, ts(s), session_id}.
    """
    out = []
    if not path.is_file():
        return out
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                d = json.loads(line)
                if "ts" in d:
                    t = dt.datetime.fromtimestamp(d["ts"])
                    text, sid, proj = d.get("text"), d.get("session_id"), None
                else:
                    ms = float(d["timestamp"])
                    t = dt.datetime.fromtimestamp(ms / 1000 if ms > 1e11 else ms)
                    text = d.get("display")
                    sid = d.get("sessionId") or d.get("conversationId")  # agy uses conversationId
                    proj = d.get("project") or d.get("workspace")
            except Exception:
                continue
            if t.year == year and isinstance(text, str):
                out.append((t, sid, proj, text, agent))
    return out


def aggregate(results, year, private, hide_projects=False, history=()):
    seen_msg, seen_tool, seen_prompt = set(), set(), set()
    sessions = {}
    model_tokens = collections.defaultdict(lambda: [0, 0, 0, 0, 0])  # in,out,cr,cc,msgs
    model_first = {}
    month_tokens = collections.Counter()
    tool_counts = collections.Counter()
    bash_progs = collections.Counter()
    langs = collections.Counter()
    file_edits = collections.Counter()
    files_touched = set()
    files_read = set()
    lines_add = lines_rm = 0
    agents = collections.Counter()
    agent_models = collections.Counter()
    skills = collections.Counter()
    slash = collections.Counter()
    think_ms = 0
    interrupts = set()
    compactions = set()
    abs_right = set()
    prompts = []
    cost_states = {}
    est_by_session = collections.defaultdict(float)
    sess_events = collections.defaultdict(list)
    agent_out = collections.Counter()

    for r in results:
        for sid, s in r["sessions"].items():
            cur = sessions.setdefault(sid, dict(s))
            if not cur.get("entry") and s.get("entry"):
                cur["entry"] = s["entry"]
        cost_states.update(r["cost"])
        for sess, ts in r["events"]:
            sess_events[sess].append(ts)
        for (mid, ts, model, i, o, cr, cc, sess, tms, sub) in r["asst"]:
            if mid in seen_msg:
                continue
            seen_msg.add(mid)
            t = parse_ts(ts)
            if not t or t.year != year:
                continue
            mt = model_tokens[model]
            mt[0] += i; mt[1] += o; mt[2] += cr; mt[3] += cc; mt[4] += 1
            if model not in model_first or t < model_first[model]:
                model_first[model] = t
            month_tokens[t.month] += o
            agent_out[sessions.get(sess, {}).get("agent")
                      or {"GPT": "Codex", "Gemini": "Antigravity"}.get(model_family(model), "Claude Code")] += o
            think_ms += tms
            est_by_session[sess] += est_cost(model, i, o, cr, cc)
        for (tid, name, ts, det, sess) in r["tools"]:
            if tid in seen_tool:
                continue
            seen_tool.add(tid)
            t = parse_ts(ts)
            if not t or t.year != year:
                continue
            tool_counts[name] += 1
            if not det:
                continue
            if name == "Bash":
                bash_progs.update(det["progs"])
            elif name in ("Agent", "Task"):
                agents[det["type"]] += 1
                if det.get("model"):
                    agent_models[det["model"]] += 1
            elif name == "Skill" and det.get("skill"):
                skills[det["skill"]] += 1
            elif name == "Read" and det.get("file"):
                files_read.add(det["file"])
            elif det.get("progs") is not None:
                bash_progs.update(det["progs"])
            elif det.get("file") or det.get("files"):
                for f, add, rm in det.get("files") or [(det["file"], det["add"], det["rm"])]:
                    files_touched.add(f)
                    file_edits[f] += 1
                    lines_add += add
                    lines_rm += rm
                    base = os.path.basename(f).lower()
                    ext = "dockerfile" if base.startswith("dockerfile") else base.rsplit(".", 1)[-1] if "." in base else ""
                    if ext in LANG_BY_EXT:
                        langs[LANG_BY_EXT[ext]] += 1
        for (uid, ts, cmd) in r["cmds"]:
            if uid in seen_prompt:
                continue
            seen_prompt.add(uid)
            t = parse_ts(ts)
            if t and t.year == year:
                slash[cmd] += 1
        for uid in r["interrupts"]:
            interrupts.add(uid)
        for uid in r["compactions"]:
            compactions.add(uid)
        for mid in r["abs_right"]:
            abs_right.add(mid)
        for p in r["prompts"]:
            if p[0] in seen_prompt:
                continue
            seen_prompt.add(p[0])
            t = parse_ts(p[1])
            if t and t.year == year:
                prompts.append((t, p[2], p[3], p[4], p[5]))

    # ---- merge history.jsonl for sessions whose transcripts are gone
    known_sessions = set(sessions)
    prompt_secs = {int(p[0].timestamp()) for p in prompts}
    from_history = 0
    for t, sid, proj, text, agent in history:
        if sid and sid in known_sessions:
            continue
        sec = int(t.timestamp())
        if not sid and any(s in prompt_secs for s in range(sec - 5, sec + 6)):
            continue
        sid = sid or f"hist:{proj}:{t.date()}"
        if sid not in sessions:
            sessions[sid] = {"project": project_name(proj, proj or agent.split()[0].lower()), "entry": "cli",
                             "agent": agent}
        sess_events[sid].append(t.isoformat())
        stripped = text.strip()
        if not stripped:
            continue
        if stripped.startswith("/"):
            slash[stripped.split()[0]] += 1
            continue
        prompts.append((t, sid, text, 0, len(text)))
        from_history += 1

    # ---- automated / scheduled prompts: the same one-prompt session repeated many times
    by_session = collections.defaultdict(list)
    for p in prompts:
        by_session[p[1]].append(p)
    solo_texts = collections.Counter()
    for sid, ps in by_session.items():
        if len(ps) == 1:
            solo_texts[ps[0][2].strip().lower()[:200]] += 1
    robot_texts = {txt for txt, n in solo_texts.items() if n >= 25}
    robot_sessions = {sid for sid, ps in by_session.items()
                      if len(ps) == 1 and ps[0][2].strip().lower()[:200] in robot_texts}
    sdk_sessions = {sid for sid, s in sessions.items() if (s.get("entry") or "").startswith(("sdk", "harness:"))}
    by_origin = collections.Counter()
    for sid in sdk_sessions:
        e = sessions[sid]["entry"]
        by_origin[e.split(":", 1)[1] if e.startswith("harness:") else "codex exec" if "codex" in e else "headless"] += 1
    robot_count = collections.Counter()
    for sid in robot_sessions:
        robot_count[by_session[sid][0][2].strip()[:60]] += 1
    excluded = robot_sessions | sdk_sessions
    human = sorted((p for p in prompts if p[1] not in excluded), key=lambda p: p[0])

    # ---- sessions: active time from event gaps (cap 10 min), concurrency by minute
    IDLE = 600
    sess_info = {}
    minute_load = collections.Counter()
    for sid, evs in sess_events.items():
        if sid in excluded:
            continue
        times = sorted(t for t in (parse_ts(e) for e in evs) if t and t.year == year)
        if not times:
            continue
        active = 0.0
        minutes = {int(times[0].timestamp() // 60)}
        for a, b in zip(times, times[1:]):
            gap = (b - a).total_seconds()
            if gap <= IDLE:
                active += gap
                m0, m1 = int(a.timestamp() // 60), int(b.timestamp() // 60)
                minutes.update(range(m0, m1 + 1))
            else:
                minutes.add(int(b.timestamp() // 60))
        for m in minutes:
            minute_load[m] += 1
        sess_info[sid] = {"start": times[0], "end": times[-1], "active": active,
                          "project": sessions.get(sid, {}).get("project", "?")}

    prompts_per_session = collections.Counter(p[1] for p in human)
    real_sessions = {sid for sid in sess_info if prompts_per_session[sid] > 0}

    # ---- which agents you used (only human-driven sessions count)
    agent_of = {sid: s.get("agent", "Claude Code") for sid, s in sessions.items()}
    lineup_p = collections.Counter(agent_of.get(p[1], "Claude Code") for p in human)
    lineup_s = collections.Counter(agent_of.get(sid, "Claude Code") for sid in real_sessions)
    lineup = [{"name": a, "prompts": n, "sessions": lineup_s[a],
               "output_tokens": agent_out.get(a, 0), "hours": round(sum(
                   sess_info[s]["active"] for s in real_sessions if agent_of.get(s) == a) / 3600)}
              for a, n in lineup_p.most_common()]

    # ---- time patterns
    hours = [0] * 24
    weekdays = [0] * 7
    months = [0] * 12
    day_prompts = collections.Counter()
    day_sessions = collections.defaultdict(set)
    for t, sid, *_ in human:
        hours[t.hour] += 1
        weekdays[t.weekday()] += 1
        months[t.month - 1] += 1
        day_prompts[t.date()] += 1
        day_sessions[t.date()].add(sid)
    active_days = set(day_prompts)
    best_streak, streak_start, streak_end = streak(active_days)
    busiest_day = max(day_prompts, key=day_prompts.get) if day_prompts else None

    # ---- projects
    proj_prompts = collections.Counter()
    proj_sessions = collections.defaultdict(set)
    proj_active = collections.Counter()
    for t, sid, *_ in human:
        proj = sessions.get(sid, {}).get("project", "?")
        proj_prompts[proj] += 1
        proj_sessions[proj].add(sid)
    for sid in real_sessions:
        proj_active[sess_info[sid]["project"]] += sess_info[sid]["active"]
    top_projects = [
        {"name": p, "prompts": n, "sessions": len(proj_sessions[p]), "hours": round(proj_active[p] / 3600, 1)}
        for p, n in proj_prompts.most_common(5)
    ]

    # ---- marathon + concurrency
    marathon = None
    if real_sessions:
        sid = max(real_sessions, key=lambda s: sess_info[s]["active"])
        si = sess_info[sid]
        marathon = {"hours": round(si["active"] / 3600, 1), "project": si["project"],
                    "date": si["start"].strftime("%b %-d"), "prompts": prompts_per_session[sid],
                    "span_hours": round((si["end"] - si["start"]).total_seconds() / 3600, 1)}
    peak_parallel = None
    if minute_load:
        m, n = max(minute_load.items(), key=lambda kv: (kv[1], -kv[0]))
        when = dt.datetime.fromtimestamp(m * 60)
        peak_parallel = {"count": n, "when": when.strftime("%b %-d, %H:%M")}
    focus_minutes = len(minute_load)  # union of active minutes across all sessions
    claude_hours = sum(sess_info[s]["active"] for s in sess_info) / 3600

    # ---- prompts & words
    words = collections.Counter()
    total_words = 0
    polite = thanks = swears = questions = images = 0
    repeated = collections.Counter()
    longest = 0
    lengths = []
    for t, sid, text, imgs, full_len in human:
        images += imgs
        ws = WORD.findall(text)
        if full_len <= len(text):  # skip huge pastes: count what you actually wrote
            total_words += len(ws)
        lengths.append(full_len)
        longest = max(longest, full_len)
        if full_len < 1500:  # long pastes are mostly logs / specs, keep word cloud personal
            for w in WORD.findall(NOISE.sub(" ", text)):
                lw = w.lower().strip("-'")
                if lw not in STOPWORDS and len(lw) > 2 and not lw.isdigit():
                    words[lw] += 1
        polite += len(POLITE.findall(text))
        thanks += len(THANKS.findall(text))
        swears += len(SWEAR.findall(text))
        if text.rstrip().endswith("?"):
            questions += 1
        short = " ".join(text.strip().lower().split())
        if 0 < len(short) <= 40:
            repeated[short] += 1
    lengths.sort()
    median_len = lengths[len(lengths) // 2] if lengths else 0

    # ---- models
    total_out = sum(v[1] for v in model_tokens.values())
    total_in = sum(v[0] + v[2] + v[3] for v in model_tokens.values())
    fam_msgs = collections.Counter()
    for m, v in model_tokens.items():
        fam_msgs[model_family(m)] += v[4]
    models = sorted(
        ({"id": m, "name": pretty_model(m), "family": model_family(m), "msgs": v[4], "out": v[1],
          "first": model_first[m].strftime("%b %-d")} for m, v in model_tokens.items() if v[4] >= 20),
        key=lambda x: -x["msgs"])
    journey = sorted(
        ({"name": pretty_model(m), "first": model_first[m]} for m, v in model_tokens.items() if v[4] >= 50),
        key=lambda x: x["first"])
    journey_out = []
    seen_names = set()
    for j in journey:
        if j["name"] in seen_names:
            continue
        seen_names.add(j["name"])
        journey_out.append({"name": j["name"], "first": j["first"].strftime("%b %-d")})

    # ---- cost: use recorded cost where the session has one, else calibrated estimate
    recorded = est_of_recorded = 0.0
    for sid, cs in cost_states.items():
        if sid in est_by_session and cs["total"]:
            recorded += cs["total"]
            est_of_recorded += est_by_session[sid]
    calib = recorded / est_of_recorded if est_of_recorded > 1 else 1.0
    calib = min(max(calib, 0.3), 3.0)
    cost = 0.0
    for sid, e in est_by_session.items():
        cs = cost_states.get(sid)
        cost += cs["total"] if cs and cs["total"] else e * calib

    # ---- archetype
    total_p = max(len(human), 1)
    night = sum(hours[h] for h in (22, 23, 0, 1, 2, 3, 4)) / total_p
    early = sum(hours[h] for h in (5, 6, 7, 8)) / total_p
    weekend = (weekdays[5] + weekdays[6]) / total_p
    n_sess = max(len(real_sessions), 1)
    subagents_total = sum(agents.values())
    archetypes = [
        ("The Conductor", "You don't code with one Claude. You run an orchestra.",
         (subagents_total / n_sess) / 1.5 + ((peak_parallel or {}).get("count", 0) / 6)),
        ("The Night Owl", "Your best ideas show up after the city goes quiet.", night / 0.18),
        ("The Early Bird", "Shipping before the coffee's even cooled.", early / 0.12),
        ("The Weekend Warrior", "Saturdays are for side projects.", weekend / 0.2),
        ("The Marathoner", "Long sessions, deep focus, no tab-switching.",
         (claude_hours / n_sess) / 1.2),
        ("The Diplomat", "Please and thank you, every single time.", ((polite + thanks) / total_p) / 0.12),
        ("The Polyglot", "Languages? You collect them.", len([l for l, n in langs.items() if n >= 20]) / 7),
        ("The Speedrunner", "Short prompts. Fast loops. Next.", (40 / max(median_len, 1)) if median_len else 0),
    ]
    archetypes.sort(key=lambda a: -a[2])
    archetype = {"name": archetypes[0][0], "tagline": archetypes[0][1],
                 "runners": [a[0] for a in archetypes[1:3]]}

    first_prompt = None
    if human:
        t, sid, text, *_ = human[0]
        first_prompt = {"when": t.strftime("%b %-d at %H:%M"),
                        "project": sessions.get(sid, {}).get("project", "?"),
                        "text": None if private else " ".join(text.split())[:180]}

    peak_hour = max(range(24), key=lambda h: hours[h]) if human else None
    peak_month = max(range(12), key=lambda m: months[m]) if human else None

    top_repeated = [{"text": t, "count": n} for t, n in repeated.most_common(5) if n >= 3]
    if private:
        top_repeated = [x for x in top_repeated if len(x["text"]) <= 20]

    jan1 = dt.date(year, 1, 1)
    ndays = (dt.date(year + 1, 1, 1) - jan1).days
    days = [day_prompts.get(jan1 + dt.timedelta(i), 0) for i in range(ndays)]

    if hide_projects:
        alias = {}
        for p in [x["name"] for x in top_projects] + list(proj_prompts):
            alias.setdefault(p, f"Project {chr(65 + len(alias))}" if len(alias) < 26 else f"Project {len(alias) + 1}")
        for x in top_projects:
            x["name"] = alias[x["name"]]
        if marathon:
            marathon["project"] = alias.get(marathon["project"], "a project")
        if first_prompt:
            first_prompt["project"] = alias.get(first_prompt["project"], "a project")
        words_hidden = {w.lower() for p in proj_prompts for w in re.split(r"[-_. ]", p)}
        words = collections.Counter({w: c for w, c in words.items() if w not in words_hidden})

    edited_top = [{"name": os.path.basename(f), "count": n} for f, n in file_edits.most_common(1)]

    return {
        "year": year,
        "generated": dt.datetime.now().strftime("%Y-%m-%d"),
        "from_history": from_history,
        "totals": {
            "prompts": len(human),
            "sessions": len(real_sessions),
            "projects": len(proj_prompts),
            "active_days": len(active_days),
            "focus_hours": round(focus_minutes / 60),
            "claude_hours": round(claude_hours),
            "output_tokens": total_out,
            "input_tokens": total_in,
            "assistant_msgs": sum(v[4] for v in model_tokens.values()),
            "tool_calls": sum(tool_counts.values()),
            "think_hours": round(think_ms / 3_600_000, 1),
            "cost": round(cost),
            "words_typed": total_words,
            "images": images,
        },
        "first_prompt": first_prompt,
        "top_projects": top_projects,
        "tools": [{"name": n, "count": c} for n, c in tool_counts.most_common(6)],
        "bash": [{"name": n, "count": c} for n, c in bash_progs.most_common(6)],
        "models": models[:6],
        "model_families": [{"name": n, "count": c} for n, c in fam_msgs.most_common()],
        "journey": journey_out,
        "days": days,
        "hours": hours,
        "weekdays": weekdays,
        "months": months,
        "month_tokens": [month_tokens.get(i + 1, 0) for i in range(12)],
        "peak_hour": peak_hour,
        "peak_month": peak_month,
        "busiest_day": busiest_day and {
            "date": busiest_day.strftime("%A, %B %-d"), "prompts": day_prompts[busiest_day],
            "sessions": len(day_sessions[busiest_day])},
        "streak": {"days": best_streak,
                   "from": streak_start and streak_start.strftime("%b %-d"),
                   "to": streak_end and streak_end.strftime("%b %-d")},
        "marathon": marathon,
        "peak_parallel": peak_parallel,
        "words": [{"word": w, "count": c} for w, c in words.most_common(24)],
        "repeated": top_repeated,
        "manners": {"please": polite, "thanks": thanks, "swears": swears, "questions": questions,
                    "interrupts": len(interrupts), "abs_right": len(abs_right)},
        "prompt_len": {"median": median_len, "longest": longest},
        "code": {"added": lines_add, "removed": lines_rm, "files": len(files_touched),
                 "files_read": len(files_read), "most_edited": edited_top[0] if edited_top else None},
        "languages": [{"name": n, "count": c} for n, c in langs.most_common(6)],
        "agents": {"total": subagents_total,
                   "types": [{"name": n, "count": c} for n, c in agents.most_common(5)],
                   "models": [{"name": n, "count": c} for n, c in agent_models.most_common(4)]},
        "skills": [{"name": n, "count": c} for n, c in skills.most_common(5)],
        "slash": [{"name": n, "count": c} for n, c in slash.most_common(6)],
        "compactions": len(compactions),
        "lineup": lineup,
        "robots": {"sessions": len(robot_sessions), "sdk_sessions": len(sdk_sessions),
                   "by_origin": [{"name": n, "count": c} for n, c in by_origin.most_common(3)],
                   "top": [{"text": t if not private or len(t) <= 20 else "…", "count": c}
                           for t, c in robot_count.most_common(2)]},
        "archetype": archetype,
        "traits": {"night": round(night * 100), "weekend": round(weekend * 100), "early": round(early * 100)},
    }


# --------------------------------------------------------------------------- main


def default_name():
    for cmd in (["id", "-F"], ["git", "config", "--global", "user.name"]):
        try:
            n = subprocess.run(cmd, capture_output=True, text=True, timeout=3).stdout.strip()
            if n:
                return n.split()[0]
        except Exception:
            pass
    return os.environ.get("USER", "friend")


BROWSERS = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "msedge",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]


def find_browser():
    import shutil
    for b in BROWSERS:
        p = b if os.path.isfile(b) else shutil.which(b)
        if p:
            return p
    return None


def export_pngs(html: Path, outdir: Path, year: int):
    """Render each slide to a 1080x1920 PNG with a headless Chromium-family browser."""
    browser = find_browser()
    if not browser:
        sys.exit("--png needs Chrome, Chromium, Edge or Brave installed.")
    outdir.mkdir(parents=True, exist_ok=True)
    base = [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-prefers-reduced-motion",
            "--force-device-scale-factor=2", "--window-size=540,1200", "--virtual-time-budget=4000"]
    url = html.resolve().as_uri() + "?export"
    dom = subprocess.run(base + ["--dump-dom", url], capture_output=True, text=True, timeout=120).stdout
    n = len(re.findall(r'<section class="slide (?!\$)', dom))  # skip the JS template literal
    if not n:
        sys.exit("Could not render the deck for PNG export.")

    def shot(i):
        raw = outdir / f".raw-{i:02d}.png"
        subprocess.run(base + [f"--screenshot={raw}", f"{url}#{i}"], capture_output=True, timeout=120)
        return raw

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as ex:
        raws = list(ex.map(shot, range(1, n + 1)))
    for i, raw in enumerate(raws, 1):
        dst = outdir / f"ai-wrap-{year}-{i:02d}.png"
        crop_png(raw, dst, 1080, 1920)
        raw.unlink(missing_ok=True)
    print(f"Wrote {n} slides to {outdir.resolve()}", file=sys.stderr)


def crop_png(src: Path, dst: Path, w: int, h: int):
    """Crop the top-left w x h of an 8-bit RGB/RGBA PNG (stdlib only)."""
    import struct
    import zlib
    data = src.read_bytes()
    pos, chunks = 8, []
    while pos < len(data):
        ln, typ = struct.unpack(">I4s", data[pos:pos + 8])
        chunks.append((typ, data[pos + 8:pos + 8 + ln]))
        pos += 12 + ln
    ihdr = next(c for t, c in chunks if t == b"IHDR")
    W, H, depth, ctype = struct.unpack(">IIBB", ihdr[:10])
    bpp = {2: 3, 6: 4}.get(ctype)
    if depth != 8 or not bpp or W < w or H < h:
        dst.write_bytes(data)
        return
    raw = zlib.decompress(b"".join(c for t, c in chunks if t == b"IDAT"))
    stride = W * bpp
    rows, prev = [], bytearray(stride)
    for y in range(h):
        f, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if f == 1: line[x] = (line[x] + a) & 255
            elif f == 2: line[x] = (line[x] + b) & 255
            elif f == 3: line[x] = (line[x] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c; pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(b"\0" + bytes(line[:w * bpp]))
        prev = line

    def chunk(t, c):
        return struct.pack(">I", len(c)) + t + c + struct.pack(">I", zlib.crc32(t + c) & 0xFFFFFFFF)
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, ctype, 0, 0, 0))
    out += chunk(b"IDAT", zlib.compress(b"".join(rows), 6)) + chunk(b"IEND", b"")
    dst.write_bytes(out)


def main():
    ap = argparse.ArgumentParser(description="Your year with Claude Code and Codex, wrapped.")
    ap.add_argument("--year", type=int, default=dt.date.today().year)
    ap.add_argument("--source", choices=("all", "claude", "codex", "agy"), default="all",
                    help="which agent's history to wrap (default: every one found)")
    ap.add_argument("--claude-dir", default=os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude")))
    ap.add_argument("--codex-dir", default=os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    ap.add_argument("--agy-dir", default=str(Path.home() / ".gemini" / "antigravity-cli"),
                    help="Antigravity CLI data dir (experimental reader)")
    ap.add_argument("--name", default=None, help="name shown on the slides (default: git user.name)")
    ap.add_argument("--out", default=None, help="output HTML path (default: ~/ai-wrap/ai-wrap-<year>.html)")
    ap.add_argument("--private", action="store_true", help="hide prompt excerpts (for sharing)")
    ap.add_argument("--hide-projects", action="store_true", help="replace project names with Project A, B, …")
    ap.add_argument("--share", action="store_true", help="shorthand for --private --hide-projects")
    ap.add_argument("--json", action="store_true", help="also write the raw stats as JSON")
    ap.add_argument("--png", nargs="?", const="", default=None, metavar="DIR",
                    help="also export every slide as a 1080x1920 PNG into DIR (default: next to the HTML; needs Chrome/Chromium/Edge)")
    ap.add_argument("--open", action="store_true", help="open the result in your browser")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    a = ap.parse_args()

    claude_dir, codex_dir = Path(a.claude_dir).expanduser(), Path(a.codex_dir).expanduser()
    jobs, history = [], []
    if a.source in ("all", "claude") and (claude_dir / "projects").is_dir():
        found = [(str(p), a.year, "claude") for p in (claude_dir / "projects").rglob("*.jsonl")]
        print(f"Claude Code: {len(found):,} transcripts in {claude_dir / 'projects'}", file=sys.stderr)
        jobs += found
        history += load_history(claude_dir / "history.jsonl", a.year, "Claude Code")
    if a.source in ("all", "codex") and codex_dir.is_dir():
        found = [(str(p), a.year, "codex") for sub in ("sessions", "archived_sessions") if (codex_dir / sub).is_dir()
                 for p in (codex_dir / sub).rglob("*.jsonl")]
        print(f"Codex:       {len(found):,} sessions in {codex_dir}", file=sys.stderr)
        jobs += found
        history += load_history(codex_dir / "history.jsonl", a.year, "Codex")
    agy_dir = Path(a.agy_dir).expanduser()
    if a.source in ("all", "agy") and agy_dir.is_dir():
        found = [(f, a.year, "agy", ctx) for f, ctx in agy_index(agy_dir)]
        print(f"Antigravity: {len(found):,} conversations in {agy_dir} (experimental)", file=sys.stderr)
        jobs += found
        history += load_history(agy_dir / "history.jsonl", a.year, "Antigravity")
    if not jobs and not history:
        sys.exit(f"No Claude Code ({claude_dir}), Codex ({codex_dir}) or Antigravity ({agy_dir}) history found.")
    files = jobs

    results = []
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        for i, r in enumerate(ex.map(scan_file, jobs, chunksize=32)):
            results.append(r)
            if i % 1000 == 0:
                print(f"  {i:,}/{len(files):,}", file=sys.stderr)

    stats = aggregate(results, a.year, a.private or a.share, a.hide_projects or a.share, history)
    stats["name"] = a.name or default_name()
    stats["private"] = a.private or a.share
    if stats["totals"]["prompts"] == 0:
        sys.exit(f"No prompts found for {a.year}. Try --year.")

    out = Path(a.out).expanduser() if a.out else Path.home() / "ai-wrap" / f"ai-wrap-{a.year}.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    if a.json:
        out.with_suffix(".json").write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8")
    html = TEMPLATE.read_text(encoding="utf-8")
    payload = json.dumps(stats, ensure_ascii=False).replace("</", "<\\/")
    out.write_text(html.replace("/*__WRAP_DATA__*/null", payload), encoding="utf-8")
    print(f"Wrote {out.resolve()}", file=sys.stderr)
    if a.png is not None:
        export_pngs(out, Path(a.png).expanduser() if a.png else out.parent / f"ai-wrap-{a.year}-slides", a.year)
    if a.open:
        webbrowser.open(out.resolve().as_uri())


if __name__ == "__main__":
    main()
