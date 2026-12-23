import sys
import tempfile
import time
import unittest
from pathlib import Path

from airivers.tasks import TaskManager, TaskTemplate


class TaskTests(unittest.TestCase):
    def test_allowlisted_command_runs_and_stops(self):
        manager = TaskManager([TaskTemplate(
            id="echo",
            name="Echo",
            command=[sys.executable, "-c", "print('hello')"],
        )])
        record = manager.start("echo")
        deadline = time.time() + 5
        while time.time() < deadline:
            current = manager.get_record(record["id"])
            if current["status"] != "running":
                break
            time.sleep(0.02)
        self.assertEqual(current["status"], "succeeded")
        self.assertIn("hello", current["output"])

    def test_unknown_task_is_rejected(self):
        manager = TaskManager([])
        with self.assertRaises(KeyError):
            manager.start("missing")

    def test_provider_task_requires_account(self):
        manager = TaskManager([TaskTemplate(id="ai", name="AI", type="provider")])
        with self.assertRaises(ValueError):
            manager.start("ai")


if __name__ == "__main__":
    unittest.main()
