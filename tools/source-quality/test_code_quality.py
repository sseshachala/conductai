import subprocess
import tempfile
import unittest
from pathlib import Path

import check_code_quality as cq

FIXTURES = Path(__file__).parent / "fixtures"
API_PATH = "apps/api/app/core/example.py"


def read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class RuleTests(unittest.TestCase):
    def test_log_redaction_fail_fixture(self):
        found = cq.analyze("apps/api/app/x.py", read("log_redaction_fail.py"), None)
        self.assertEqual([f["line"] for f in found], [7, 8, 9])
        self.assertTrue(all(f["rule"] == "log-redaction" for f in found))

    def test_log_redaction_pass_fixture(self):
        self.assertEqual(cq.analyze("packages/conduct-cli/src/x.py", read("log_redaction_pass.py"), None), [])

    def test_env_read_fail_fixture(self):
        found = cq.analyze(API_PATH, read("env_read_fail.py"), None)
        self.assertEqual([f["line"] for f in found], [3, 4, 5])

    def test_env_read_pass_fixture(self):
        self.assertEqual(cq.analyze(API_PATH, read("env_read_pass.py"), None), [])

    def test_config_and_constants_modules_are_allowed(self):
        source = read("env_read_fail.py")
        for path in ("apps/api/app/core/config.py", "apps/api/app/core/guard_constants.py",
                     "apps/api/app/config/loader.py", "apps/api/app/modules/x/settings.py"):
            self.assertEqual(cq.analyze(path, source, None), [], path)

    def test_out_of_scope_paths_are_ignored(self):
        self.assertEqual(cq.analyze("scripts/x.py", read("log_redaction_fail.py"), None), [])
        self.assertEqual(cq.analyze("apps/api/tests/test_x.py", read("log_redaction_fail.py"), None), [])
        self.assertEqual(cq.analyze("apps/api/tests/env.py", read("env_read_fail.py"), None), [])

    def test_only_added_lines_are_flagged(self):
        found = cq.analyze(API_PATH, read("env_read_fail.py"), {4})
        self.assertEqual([f["line"] for f in found], [4])

    def test_added_lines_parser(self):
        diff = b"@@ -1,2 +3,2 @@\n+a\n+b\n@@ -9 +20 @@\n+c\n@@ -5,1 +6,0 @@\n"
        self.assertEqual(cq.added_lines(diff), {3, 4, 20})

    def test_findings_do_not_echo_values(self):
        canary = "s3" + "cr3t-canary"
        source = f'import structlog\nlog = structlog.get_logger()\ntoken = "{canary}"\nlog.info("x", token=token)\n'
        found = cq.analyze("apps/api/app/x.py", source, None)
        self.assertEqual(len(found), 1)
        self.assertNotIn(canary, repr(found))


class GitIntegrationTests(unittest.TestCase):
    def test_only_changed_lines_in_diff_are_reported(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            run = lambda *a: subprocess.run(
                ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", raw, *a],
                check=True, capture_output=True)
            run("init", "-q")
            target = repo / API_PATH
            target.parent.mkdir(parents=True)
            target.write_text('import os\nOLD = os.getenv("OLD_ONE")\n')
            run("add", "."); run("commit", "-q", "-m", "base")
            target.write_text('import os\nOLD = os.getenv("OLD_ONE")\nNEW = os.getenv("NEW_ONE")\n')
            run("commit", "-q", "-a", "-m", "head")
            report = cq.evaluate(repo, "HEAD~1", "HEAD")
            self.assertEqual([(f["path"], f["line"]) for f in report["findings"]], [(API_PATH, 3)])
            full = cq.evaluate(repo, None, "HEAD")
            self.assertEqual(full["finding_count"], 2)


if __name__ == "__main__":
    unittest.main()
