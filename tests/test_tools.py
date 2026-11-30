"""python3 -m unittest discover -s tests"""

import hashlib
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import check_build  # noqa: E402

COMMIT = "0123456789abcdef0123456789abcdef01234567"


def good_run(**changes):
    source = {"full_name": "radlertech/nodara"}
    run = {
        "path": ".github/workflows/worker-release-build.yml",
        "event": "workflow_dispatch",
        "status": "completed",
        "conclusion": "success",
        "repository": source,
        "head_repository": source,
        "head_branch": "uat",
        "head_sha": COMMIT,
    }
    return {**run, **changes}


class BuildChecks(unittest.TestCase):
    def test_a_successful_release_build_of_uat_may_be_signed(self):
        self.assertEqual(check_build.check_run(good_run()), (COMMIT, "uat"))

    def test_other_runs_are_refused(self):
        for changes in (
            {"path": ".github/workflows/other.yml"},
            {"event": "push"},
            {"event": "pull_request"},
            {"status": "in_progress"},
            {"conclusion": "failure"},
            {"head_branch": "feature/something"},
            {"head_repository": {"full_name": "someone/nodara"}},
            {"repository": None},
            {"head_sha": "abc"},
        ):
            with self.subTest(changes), self.assertRaises(check_build.Refused):
                check_build.check_run(good_run(**changes))

    def test_inputs_are_limited(self):
        check_build.check_inputs("macos", "0.3.0", "123")
        for inputs in (
            ("solaris", "0.3.0", "1"),
            ("macos", "0.2.93", "1"),
            ("macos", "0.3.0; echo", "1"),
            ("macos", "0.3.0", "1/../2"),
        ):
            with self.subTest(inputs), self.assertRaises(check_build.Refused):
                check_build.check_inputs(*inputs)

    def test_exactly_one_matching_artifact_with_a_digest_is_needed(self):
        item = {"id": 7, "name": "unsigned-macos-0.3.0", "digest": "sha256:" + "a" * 64}
        self.assertEqual(
            check_build.choose_artifact({"artifacts": [item]}, "macos", "0.3.0"),
            ("7", item["digest"]),
        )
        for artifacts in ([], [item, item], [{**item, "expired": True}], [{**item, "digest": None}]):
            with self.subTest(len(artifacts)), self.assertRaises(check_build.Refused):
                check_build.choose_artifact({"artifacts": artifacts}, "macos", "0.3.0")


class ProtectionChecks(unittest.TestCase):
    protected = {
        "protection_rules": [{"type": "required_reviewers", "reviewers": [{"type": "User"}]}],
        "deployment_branch_policy": {"protected_branches": False, "custom_branch_policies": True},
    }
    only_releases = {"branch_policies": [{"name": "releases"}]}

    def test_a_protected_environment_passes(self):
        check_build.check_protection(self.protected, self.only_releases)

    def test_missing_approval_or_branch_limit_is_refused(self):
        for environment, policies in (
            ({"protection_rules": [], "deployment_branch_policy": None}, self.only_releases),
            ({**self.protected, "protection_rules": []}, self.only_releases),
            ({**self.protected, "deployment_branch_policy": None}, self.only_releases),
            (self.protected, {"branch_policies": []}),
            (self.protected, {"branch_policies": [{"name": "releases"}, {"name": "*"}]}),
        ):
            with self.assertRaises(check_build.Refused):
                check_build.check_protection(environment, policies)


class Unpacking(unittest.TestCase):
    def archive(self, folder, entries, mode=None):
        path = Path(folder) / "build.zip"
        with zipfile.ZipFile(path, "w") as bundle:
            for name in entries:
                info = zipfile.ZipInfo(name)
                if mode:
                    info.external_attr = mode << 16
                bundle.writestr(info, b"data")
        return path, "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()

    def test_plain_files_are_unpacked(self):
        with tempfile.TemporaryDirectory() as folder:
            path, digest = self.archive(folder, ["nodara-aarch64-apple-darwin"])
            check_build.unpack(path, digest, Path(folder) / "out")
            self.assertTrue((Path(folder) / "out" / "nodara-aarch64-apple-darwin").is_file())

    def test_a_changed_download_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path, _ = self.archive(folder, ["nodara"])
            with self.assertRaises(check_build.Refused):
                check_build.unpack(path, "sha256:" + "0" * 64, Path(folder) / "out")

    def test_unsafe_entries_are_refused(self):
        for entries, mode in (
            (["../escape"], None),
            (["folder/nodara"], None),
            (["/absolute"], None),
            ([".hidden"], None),
            (["release-manifest.txt"], None),
            (["release-manifest.txt.sig"], None),
            (["nodara"], stat.S_IFLNK | 0o777),
        ):
            with self.subTest(entries), tempfile.TemporaryDirectory() as folder:
                path, digest = self.archive(folder, entries, mode)
                with self.assertRaises(check_build.Refused):
                    check_build.unpack(path, digest, Path(folder) / "out")
                self.assertFalse((Path(folder) / "escape").exists())


if __name__ == "__main__":
    unittest.main()
