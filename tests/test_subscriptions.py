import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from airivers import subscriptions
from airivers.hub import Hub
from airivers.subscriptions import SubscriptionError, SubscriptionRunner, transcript

from helpers import MemoryStorage

# Stands in for both programs. It records how it was started and prints real event shapes.
FAKE = '''#!{python}
import json, os, sys, time
args = sys.argv[1:]
here = os.path.dirname(os.path.abspath(__file__))
mode = open(os.path.join(here, "mode")).read()
if args[-1] == "status":
    if "claude" in sys.argv[0]:
        print(json.dumps({{"loggedIn": mode != "out", "authMethod": "console_api_key" if mode == "key" else "claude.ai"}}))
    else:
        print({{"out": "Not logged in", "key": "Logged in using an API key"}}.get(mode, "Logged in using ChatGPT"), file=sys.stderr)
    sys.exit()
if args[0] == "debug":
    print(json.dumps({{"models": [{{"slug": "gpt-a", "visibility": "list"}}, {{"slug": "gpt-b", "visibility": "hide"}}]}}))
    sys.exit()
if args[-1] == "login":
    open(os.path.join(here, "mode"), "w").write("in")
    sys.exit()
json.dump({{"args": args, "prompt": sys.stdin.read(), "env": sorted(os.environ), "cwd": os.listdir(".")}},
          open(os.path.join(here, "call"), "w"))
if mode == "crash":
    sys.exit("Error: usage limit reached")
def say(value):
    print(json.dumps(value), flush=True)
print("WARNING: not json")
if "claude" in sys.argv[0]:
    for text in ("Hel", "lo"):
        say({{"type": "stream_event", "parent_tool_use_id": None, "event": {{"type": "content_block_delta", "delta": {{"type": "text_delta", "text": text}}}}}})
    if mode == "slow":
        time.sleep(60)
    say({{"type": "result", "is_error": mode == "error", "result": "limit"}})
else:
    if mode == "error":
        say({{"type": "turn.failed", "error": {{"message": "limit"}}}})
    say({{"type": "item.completed", "item": {{"id": "1", "type": "reasoning", "text": "no"}}}})
    say({{"type": "item.completed", "item": {{"id": "2", "type": "agent_message", "text": "Hello"}}}})
'''


@unittest.skipIf(os.name == "nt", "The stand-in program needs a Unix shebang")
class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in ("claude", "codex"):
            path = self.bin / name
            path.write_text(FAKE.format(python=sys.executable))
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        self.mode("in")
        patch = mock.patch.dict(os.environ, {
            "PATH": str(self.bin), "HOME": str(self.root), "ANTHROPIC_API_KEY": "x", "OPENAI_API_KEY": "x",
        })
        patch.start()
        self.addCleanup(patch.stop)
        self.runner = SubscriptionRunner(self.root / "workspace")

    def mode(self, value):
        (self.bin / "mode").write_text(value)

    def ask(self, provider, model="plan-default"):
        return "".join(self.runner.stream_chat(provider, [{"role": "user", "content": "hé"}], model))

    def call(self):
        return json.loads((self.bin / "call").read_text())

    def test_replies_are_read_and_run_is_locked_down(self):
        for provider in ("anthropic", "openai"):
            with self.subTest(provider=provider):
                self.assertEqual(self.ask(provider), "Hello")
                call = self.call()
                self.assertEqual(call["prompt"], "hé")
                self.assertEqual(call["cwd"], [])
                self.assertNotIn("ANTHROPIC_API_KEY", call["env"])
                self.assertNotIn("OPENAI_API_KEY", call["env"])
                self.assertNotIn("--model", call["args"])
                if provider == "anthropic":
                    self.assertEqual(call["args"][call["args"].index("--tools") + 1], "")
                else:
                    self.assertIn("read-only", call["args"])
                    self.assertIn("shell_tool", call["args"])

    def test_model_is_passed_and_checked(self):
        self.ask("anthropic", "opus")
        self.assertEqual(self.call()["args"][-2:], ["--model", "opus"])
        for bad in ("--dangerous", "a b", "a&calc", ""):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.ask("openai", bad)

    def test_errors_are_reported(self):
        for mode, message in (("error", "limit"), ("crash", "usage limit reached")):
            for provider in ("anthropic", "openai"):
                self.mode(mode)
                with self.subTest(mode=mode, provider=provider), self.assertRaisesRegex(SubscriptionError, message):
                    self.ask(provider)

    def test_stopping_ends_the_program(self):
        self.mode("slow")
        reply = self.runner.stream_chat("anthropic", [{"role": "user", "content": "x"}], "opus")
        self.assertEqual(next(reply), "Hel")
        with mock.patch.object(subscriptions, "stop", wraps=subscriptions.stop) as stop:
            reply.close()
        self.assertIsNotNone(stop.call_args.args[0].returncode)

    def test_only_plan_logins_count(self):
        for mode, expected in (("in", True), ("out", False), ("key", False)):
            self.mode(mode)
            for provider in ("anthropic", "openai"):
                with self.subTest(mode=mode, provider=provider):
                    self.assertEqual(self.runner.signed_in(provider), expected)

    def test_connecting_from_the_hub(self):
        hub = Hub(MemoryStorage(), self.root)
        self.mode("out")
        self.assertEqual(hub.connect_plan("openai", start=False)["status"], "waiting")
        self.assertEqual(hub.providers.list_accounts(), [])
        self.mode("in")
        for _ in range(2):
            self.assertEqual(hub.connect_plan("openai", start=False)["status"], "connected")
        self.assertEqual(len(hub.providers.list_accounts()), 1)
        self.assertEqual(hub.client.list_models("codex-plan"), ["plan-default", "gpt-a"])
        self.assertEqual(hub.client.chat("codex-plan", "x"), "Hello")
        (self.bin / "claude").unlink()
        self.assertEqual(hub.connect_plan("anthropic", start=True)["status"], "missing")
        with self.assertRaises(ValueError):
            hub.connect_plan("mistral", start=True)

    def test_transcript_keeps_earlier_turns(self):
        text = transcript([
            {"role": "user", "content": "one"}, {"role": "assistant", "content": "two"},
            {"role": "user", "content": "three"},
        ])
        self.assertLess(text.index("one"), text.index("two"))
        self.assertTrue(text.endswith("three"))


if __name__ == "__main__":
    unittest.main()
