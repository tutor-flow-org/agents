import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import workspace


class WorkspaceTest(unittest.TestCase):
    def test_two_workspaces_have_disjoint_ports_and_private_keys(self):
        with tempfile.TemporaryDirectory() as root:
            instances = []
            for name in ("first", "second"):
                item = workspace.Workspace(Path(root), name)
                item.path.mkdir(parents=True)
                item.data = {"project": f"tutorflow-{name}-12345678",
                             "repos": dict.fromkeys(workspace.DEV_REPOS)}
                with patch.object(item, "docker", return_value=""):
                    item.prepare_dev()
                item.dev_environment()
                self.assertEqual((item.path / ".dev.env").stat().st_mode & 0o077, 0)
                instances.append(item)
            a, b = instances
            self.assertTrue(set(a.data["ports"].values()).isdisjoint(b.data["ports"].values()))
            self.assertNotEqual(a.dev_environment()["IDENTITY_SECRET"],
                                b.dev_environment()["IDENTITY_SECRET"])

    def test_missing_keys_with_existing_volume_are_not_regenerated(self):
        with tempfile.TemporaryDirectory() as root:
            item = workspace.Workspace(Path(root), "test")
            item.path.mkdir(parents=True)
            item.data = {"project": "tutorflow-test-12345678",
                         "repos": dict.fromkeys(workspace.DEV_REPOS), "ports": {}}
            with patch.object(item, "docker", return_value="existing-volume"):
                with self.assertRaisesRegex(RuntimeError, "нет ключей"):
                    item.prepare_dev()
            self.assertFalse((item.path / ".dev.env").exists())


if __name__ == "__main__":
    unittest.main()
