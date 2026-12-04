#!/usr/bin/env python3
"""Checks made by the signing workflow before and after you approve it.

    check_build.py protection   the signing environment really does require approval
    check_build.py build        the chosen build is one that may be signed
    check_build.py unpack ZIP DIRECTORY   unpack the approved build as plain files

This repository is public, so nothing here prints more than the source commit and branch.
Standard library only; GitHub is read through the gh command.
"""

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import release_manifest

SOURCE_REPOSITORY = "radlertech/nodara"
BUILD_WORKFLOW = ".github/workflows/worker-release-build.yml"
SIGNABLE_BRANCHES = ("uat", "main")
ENVIRONMENT = "release-signing"
SIGNING_BRANCH = "releases"
MAX_UNPACKED_BYTES = 8 * 1024**3


class Refused(Exception):
    pass


def check_inputs(platform, version, run_id):
    if platform not in release_manifest.PLATFORMS:
        raise Refused("unknown platform")
    try:
        if release_manifest.parse_version(version) < release_manifest.MINIMUM_VERSION:
            raise Refused("Nodara releases start at 0.3.0")
    except release_manifest.ReleaseError as error:
        raise Refused(str(error)) from error
    if not re.fullmatch(r"[0-9]{1,20}", run_id):
        raise Refused("the build run id must be a number")


def check_run(run):
    """Only a successful, manually started release build of an agreed branch may be signed."""
    expected = {
        "path": BUILD_WORKFLOW,
        "event": "workflow_dispatch",
        "status": "completed",
        "conclusion": "success",
    }
    for field, value in expected.items():
        if run.get(field) != value:
            raise Refused(f"this run cannot be signed: its {field} is not {value}")
    for field in ("repository", "head_repository"):
        if (run.get(field) or {}).get("full_name") != SOURCE_REPOSITORY:
            raise Refused(f"this run cannot be signed: wrong {field}")
    if run.get("head_branch") not in SIGNABLE_BRANCHES:
        raise Refused(f"only builds of {' or '.join(SIGNABLE_BRANCHES)} can be signed")
    commit = run.get("head_sha", "")
    if not release_manifest.COMMIT_RE.fullmatch(commit):
        raise Refused("the build has no usable source commit")
    return commit, run["head_branch"]


def choose_artifact(listing, platform, version):
    name = f"unsigned-{platform}-{version}"
    matches = [item for item in listing.get("artifacts", []) if item.get("name") == name]
    if len(matches) != 1 or matches[0].get("expired"):
        raise Refused(f"the run must have exactly one unexpired artifact named {name}")
    digest = matches[0].get("digest") or ""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise Refused("the artifact has no SHA-256 digest")
    return str(int(matches[0]["id"])), digest


def check_protection(environment, branch_policies):
    """GitHub creates a missing environment with no protection, so confirm it before signing."""
    rules = environment.get("protection_rules") or []
    if not any(r.get("type") == "required_reviewers" and r.get("reviewers") for r in rules):
        raise Refused(f"the {ENVIRONMENT} environment does not require a reviewer")
    policy = environment.get("deployment_branch_policy") or {}
    names = [item.get("name") for item in branch_policies.get("branch_policies", [])]
    if not policy.get("custom_branch_policies") or names != [SIGNING_BRANCH]:
        raise Refused(f"the {ENVIRONMENT} environment must allow only the {SIGNING_BRANCH} branch")


def unpack(archive, digest, directory):
    """Check the approved digest, then write only plain files with safe names."""
    hasher = hashlib.sha256()
    with archive.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            hasher.update(block)
    if f"sha256:{hasher.hexdigest()}" != digest:
        raise Refused("the downloaded build differs from the one checked before approval")
    directory.mkdir(parents=True)
    with zipfile.ZipFile(archive) as bundle:
        entries = bundle.infolist()
        if sum(entry.file_size for entry in entries) > MAX_UNPACKED_BYTES:
            raise Refused("the build is too large")
        names = [entry.filename for entry in entries]
        if len(set(names)) != len(names):
            raise Refused("the build repeats a file name")
        for entry in entries:
            kind = stat.S_IFMT(entry.external_attr >> 16)
            if not release_manifest.NAME_RE.fullmatch(entry.filename) or kind not in (
                0,
                stat.S_IFREG,
            ):
                raise Refused("the build contains something other than plain, safely named files")
            if entry.filename in (release_manifest.MANIFEST, release_manifest.SIGNATURE):
                raise Refused("the build must not bring its own release list or signature")
            with bundle.open(entry) as source, (directory / entry.filename).open("xb") as target:
                for block in iter(lambda: source.read(1 << 20), b""):
                    target.write(block)


def github(path, token_variable):
    environment = {**os.environ, "GH_TOKEN": os.environ.get(token_variable, "")}
    result = subprocess.run(
        ["gh", "api", path], env=environment, capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise Refused(f"GitHub request failed; check the {token_variable} secret and settings")
    return json.loads(result.stdout)


def append(variable, text):
    with open(os.environ[variable], "a", encoding="utf-8") as handle:
        handle.write(text)


def command_protection():
    base = f"repos/{os.environ['GITHUB_REPOSITORY']}/environments/{ENVIRONMENT}"
    check_protection(
        github(base, "REPOSITORY_TOKEN"),
        github(f"{base}/deployment-branch-policies", "REPOSITORY_TOKEN"),
    )
    print(f"{ENVIRONMENT} requires approval and allows only {SIGNING_BRANCH}")


def command_build():
    platform, version, run_id = (os.environ[name] for name in ("PLATFORM", "VERSION", "RUN_ID"))
    check_inputs(platform, version, run_id)
    base = f"repos/{SOURCE_REPOSITORY}/actions/runs/{run_id}"
    commit, branch = check_run(github(base, "BUILD_TOKEN"))
    artifact_id, digest = choose_artifact(
        github(f"{base}/artifacts?per_page=100", "BUILD_TOKEN"), platform, version
    )
    append("GITHUB_OUTPUT", f"commit={commit}\nartifact_id={artifact_id}\ndigest={digest}\n")
    append(
        "GITHUB_STEP_SUMMARY",
        f"## Review before approving\n\n{platform} {version}, built from `{branch}`.\n\n"
        f"Source commit: [`{commit}`](https://github.com/{SOURCE_REPOSITORY}/commit/{commit})\n\n"
        "Approve only if you have reviewed this commit. A signature shows that you approved this "
        "release, not that the code is safe.\n",
    )
    print(f"{platform} {version} from {branch} at {commit} may be signed after approval")


def main(arguments):
    try:
        if arguments == ["protection"]:
            command_protection()
        elif arguments == ["build"]:
            command_build()
        elif len(arguments) == 3 and arguments[0] == "unpack":
            unpack(Path(arguments[1]), os.environ["DIGEST"], Path(arguments[2]))
            print("unpacked the approved build")
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except (Refused, zipfile.BadZipFile) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
