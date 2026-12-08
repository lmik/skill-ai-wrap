"""Tests for the experimental Antigravity CLI (agy) reader, against a synthetic data dir.

The fixture mirrors the record shapes described by community parsers; there is no
official spec, so these tests pin our defensive behaviour rather than agy itself.
Run: python3 -m unittest discover -s tests
"""
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import wrap  # noqa: E402

CONV = "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b"
SUB = "1a2b3c4d-5e6f-7081-92a3-b4c5d6e7f809"


def step(**kw):
    return json.dumps(kw)


def build(root: Path):
    logs = root / "brain" / CONV / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    steps = [
        step(step_index=0, source="USER_EXPLICIT", type="USER_INPUT", created_at="2026-03-02T09:15:00.123456789Z",
             content="<USER_REQUEST>\nadd a health check endpoint please\n</USER_REQUEST>\n"
                     "<USER_SETTINGS_CHANGE>setting `Model Selection` from Gemini 3 Flash to Gemini 3.5 Pro (High).</USER_SETTINGS_CHANGE>"),
        step(step_index=0, source="USER_EXPLICIT", type="USER_INPUT", created_at="2026-03-02T09:15:01Z",
             content="<USER_REQUEST>\nadd a health check endpoint please\n</USER_REQUEST>"),  # re-sent duplicate
        step(step_index=1, source="MODEL", type="PLANNER_RESPONSE", created_at="2026-03-02T09:15:20Z",
             content="On it.", thinking="...", input_tokens=1200, output_tokens=300, cache_read_tokens=800,
             tool_calls=[
                 {"name": "run_command", "args": {"CommandLine": "\"git status && npm test\"", "Cwd": "\"/work/demo-api\""}},
                 {"name": "write_to_file", "args": json.dumps({"TargetFile": "/work/demo-api/src/health.ts",
                                                               "CodeContent": "a\nb\nc\n"})},
                 {"name": "replace_file_content", "args": {"TargetFile": "/work/demo-api/src/app.ts",
                                                           "ReplacementChunks": [{"TargetContent": "x", "ReplacementContent": "y\nz"}]}},
                 {"name": "view_file", "args": {"AbsolutePath": "/work/demo-api/README.md"}},
             ]),
        step(step_index=2, source="MODEL", type="RUN_COMMAND", created_at="2026-03-02T09:15:25Z", content="ok"),
        step(step_index=3, source="SYSTEM", type="CHECKPOINT", created_at="2026-03-02T10:00:00Z",
             content="# Resuming from a compaction\n..."),
        step(step_index=4, source="USER_EXPLICIT", type="USER_INPUT", created_at=1772446800000,  # epoch ms
             content="<USER_REQUEST>/review</USER_REQUEST>"),
        "{not json",
    ]
    (logs / "transcript_full.jsonl").write_text("\n".join(steps) + "\n")
    (logs / "transcript.jsonl").write_text(steps[0] + "\n")  # smaller rolling window: must not be chosen

    sub_logs = root / "brain" / SUB / ".system_generated" / "logs"
    sub_logs.mkdir(parents=True)
    (sub_logs / "transcript_full.jsonl").write_text(step(
        step_index=0, type="PLANNER_RESPONSE", created_at="2026-03-02T09:20:00Z", input_tokens=10, output_tokens=5) + "\n")

    con = sqlite3.connect(root / "conversation_summaries.db")
    con.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT, workspace_uris TEXT, "
                "parent_conversation_id TEXT, nesting_depth INTEGER)")
    con.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?)",
                (CONV, "t", json.dumps(["file:///work/demo-api"]), None, 0))
    con.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?)", (SUB, "s", "[]", CONV, 1))
    con.commit()
    con.close()
    (root / "history.jsonl").write_text(json.dumps(
        {"display": "add a health check endpoint please", "timestamp": 1772442900000,
         "workspace": "/work/demo-api", "conversationId": CONV}) + "\n")


class AgyReaderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        build(cls.root)
        cls.jobs = dict((ctx["id"], (f, ctx)) for f, ctx in wrap.agy_index(cls.root))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def scan(self, cid):
        f, ctx = self.jobs[cid]
        return wrap.scan_agy(f, 2026, ctx)

    def test_index_picks_larger_transcript_and_reads_db(self):
        f, ctx = self.jobs[CONV]
        self.assertTrue(f.endswith("transcript_full.jsonl"))
        self.assertEqual(ctx["workspace"], "/work/demo-api")
        self.assertTrue(self.jobs[SUB][1].get("sub"))

    def test_prompts_deduped_and_unwrapped(self):
        out = self.scan(CONV)
        self.assertEqual([p[3] for p in out["prompts"]], ["add a health check endpoint please"])
        self.assertEqual([c[2] for c in out["cmds"]], ["/review"])

    def test_tokens_model_and_tools(self):
        out = self.scan(CONV)
        (rec,) = out["asst"]
        self.assertEqual(rec[2], "Gemini 3.5 Pro (High)")
        self.assertEqual(rec[3:6], (1200, 300, 800))
        names = [t[1] for t in out["tools"]]
        self.assertEqual(names, ["Shell", "Edit", "Edit", "Read"])
        self.assertEqual(out["tools"][0][3]["progs"], ["git", "npm"])
        self.assertEqual(out["tools"][1][3], {"file": "/work/demo-api/src/health.ts", "add": 3, "rm": 0})
        self.assertEqual(out["tools"][2][3], {"file": "/work/demo-api/src/app.ts", "add": 2, "rm": 1})

    def test_session_project_and_compaction(self):
        out = self.scan(CONV)
        self.assertEqual(out["sessions"][CONV], {"project": "demo-api", "entry": "cli", "agent": "Antigravity"})
        self.assertEqual(len(out["compactions"]), 1)

    def test_subagent_counts_as_spawn_not_session(self):
        out = self.scan(SUB)
        self.assertEqual(out["sessions"], {})
        self.assertEqual([t[1] for t in out["tools"]], ["Agent"])
        self.assertEqual(len(out["asst"]), 1)

    def test_timestamp_formats(self):
        self.assertEqual(wrap.agy_ts("2026-03-02T09:15:00.123456789Z"), "2026-03-02T09:15:00.123456Z")
        self.assertEqual(wrap.agy_ts(1772442900000), wrap.agy_ts(1772442900))
        self.assertIsNone(wrap.agy_ts("yesterday"))

    def test_end_to_end_deck(self):
        out_html = self.root / "out" / "wrap.html"
        r = subprocess.run([sys.executable, str(SCRIPTS / "wrap.py"), "--source", "agy", "--year", "2026",
                            "--agy-dir", str(self.root), "--out", str(out_html), "--json", "--name", "Test"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        stats = json.loads(out_html.with_suffix(".json").read_text())
        self.assertEqual(stats["lineup"][0]["name"], "Antigravity")
        self.assertEqual(stats["totals"]["prompts"], 1)
        self.assertEqual(stats["top_projects"][0]["name"], "demo-api")
        self.assertEqual(stats["code"]["files"], 2)
        self.assertEqual(stats["agents"]["total"], 1)


if __name__ == "__main__":
    unittest.main()
