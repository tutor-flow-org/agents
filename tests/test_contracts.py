import base64
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import contracts


class ContractsTest(unittest.TestCase):
    def test_explicit_references(self):
        self.assertEqual(
            contracts.issue_refs(
                "Issue #12; Closes tutor-flow-org/docs#8\n<!-- Issue #99 -->",
                "tutor-flow-org/backend",
            ),
            {("tutor-flow-org/backend", 12), ("tutor-flow-org/docs", 8)},
        )

    def test_snapshot_only_reads_bounded_markdown_from_exact_commit(self):
        sha = "a" * 40
        content = "# UC-001 — Example"
        entry = {"path": "use-cases/uc-001.md", "type": "blob", "mode": "100644",
                 "size": len(content.encode()), "sha": "b" * 40}
        with patch.object(contracts, "github_json", side_effect=[
            {"tree": {"sha": "c" * 40}},
            {"tree": [entry, {"path": "scripts/specification.py", "mode": "100644"}]},
            {"encoding": "base64", "content": base64.b64encode(content.encode()).decode()},
        ]) as api:
            with contracts.github_requirements("tutor-flow-org/docs", sha) as root:
                self.assertEqual((root / entry["path"]).read_text(), content)
                self.assertFalse((root / "scripts").exists())
            self.assertTrue(api.call_args_list[0].args[0].endswith(sha))
            self.assertEqual(api.call_count, 3)

    def test_snapshot_rejects_symlink_before_fetching_blob(self):
        with patch.object(contracts, "github_json", side_effect=[
            {"tree": {"sha": "c" * 40}},
            {"tree": [{"path": "use-cases/uc-001.md", "type": "blob", "mode": "120000"}]},
        ]) as api:
            with self.assertRaisesRegex(ValueError, "ссылкой"):
                with contracts.github_requirements("tutor-flow-org/docs", "a" * 40):
                    pass
            self.assertEqual(api.call_count, 2)

    def test_changed_head_never_gets_success(self):
        pull = {"number": 7, "head": {"sha": "a" * 40}}
        with patch.object(contracts, "check_pr"), \
             patch.object(contracts, "github_json", return_value={"head": {"sha": "b" * 40}}), \
             patch.object(contracts, "publish_contract_status") as status:
            with self.assertRaisesRegex(ValueError, "Head PR изменился"):
                contracts.audit("tutor-flow-org/backend", pull, True)
            status.assert_called_once_with("tutor-flow-org/backend", "a" * 40, "pending")

    def test_dependabot_requires_real_bot_and_same_repo(self):
        repo = "tutor-flow-org/frontend"
        pull = {"user": {"login": "dependabot[bot]", "id": 49699333, "type": "Bot"},
                "head": {"repo": {"full_name": repo}, "ref": "dependabot/npm/example"}}
        self.assertTrue(contracts.dependabot_pr(pull, repo))
        pull["user"]["id"] = 1
        self.assertFalse(contracts.dependabot_pr(pull, repo))


if __name__ == "__main__":
    unittest.main()
