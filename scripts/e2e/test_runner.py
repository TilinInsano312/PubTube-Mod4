"""Safety checks for the opt-in E2E write modes."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("run_e2e.py")


class WriteModeSafetyTests(unittest.TestCase):
    def run_script(self, values):
        with tempfile.TemporaryDirectory(prefix="pubtube-e2e-gate-") as report_dir:
            env = {key: value for key, value in os.environ.items() if not key.startswith("E2E_")}
            env.update(values)
            env["E2E_REPORT_DIR"] = report_dir
            result = subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True, check=False)
            return result, list(Path(report_dir).iterdir())

    def test_workflow_write_requires_explicit_account_and_content_confirmation(self):
        result, files = self.run_script({"E2E_MODE": "workflow-write"})
        self.assertEqual(result.returncode, 2)
        self.assertIn("E2E_TARGET_ENV=dev", result.stderr)
        self.assertEqual(files, [])

    def test_workflow_write_requires_explicit_content_confirmation(self):
        result, files = self.run_script({
            "E2E_MODE": "workflow-write",
            "E2E_TARGET_ENV": "dev",
            "E2E_BASE_URL": "http://127.0.0.1:8000",
            "E2E_CONFIRM_BASE_URL": "http://127.0.0.1:8000",
            "E2E_TEST_ACCOUNT_CONFIRMED": "yes",
        })
        self.assertEqual(result.returncode, 2)
        self.assertIn("E2E_CONTENT_WORKFLOW_CONFIRMED=yes", result.stderr)
        self.assertEqual(files, [])


if __name__ == "__main__":
    unittest.main()
