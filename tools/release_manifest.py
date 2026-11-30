#!/usr/bin/env python3
"""Create, sign and verify the list of files in a Nodara worker release.

The signed list, release-manifest.txt, is plain text so that the shell, PowerShell and Rust
verifiers can all read it strictly:

    nodara-release 1
    version 0.3.0
    platform macos
    commit <40 hex characters>
    file <sha256> <name>

release-manifest.txt.sig is an RSA (PKCS#1 v1.5, SHA-256) signature of those exact bytes.

The signing workflow in radlertech/nodara-releases runs its own copy of this file. Release
files are only ever read here, never executed. Standard library and openssl only.
"""

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

MANIFEST = "release-manifest.txt"
SIGNATURE = "release-manifest.txt.sig"
HEADER = "nodara-release 1"
MINIMUM_VERSION = (0, 3, 0)

VERSION_RE = re.compile(r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
SHA256_RE = re.compile(r"[0-9a-f]{64}")
COMMIT_RE = re.compile(r"[0-9a-f]{40}")

PROGRAMS = ("nodara", "nodara-node-agent", "nodara-connect", "nodara-agent-server")
PLATFORMS = {
    "macos": {
        "targets": ("aarch64-apple-darwin", "x86_64-apple-darwin"),
        "programs": PROGRAMS,
        "suffix": "",
        "optional": (),
    },
    "linux": {
        "targets": ("x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu"),
        "programs": PROGRAMS,
        "suffix": "",
        "optional": ("llama-runtime-x86_64-unknown-linux-gnu-vulkan.tar.gz",),
    },
    "windows": {
        "targets": ("x86_64-pc-windows-msvc",),
        "programs": PROGRAMS + ("nodara-tray",),
        "suffix": ".exe",
        "optional": (
            "nodara.ico",
            "llama-runtime-x86_64-pc-windows-msvc-cuda.zip",
            "llama-runtime-x86_64-pc-windows-msvc-vulkan.zip",
            "Nodara-Setup.exe",
            "Nodara-Update.exe",
        ),
    },
}


class ReleaseError(Exception):
    pass


def parse_version(value):
    match = VERSION_RE.fullmatch(value)
    if not match:
        raise ReleaseError(f"version must look like 0.3.0, not {value!r}")
    return tuple(int(part) for part in match.groups())


def check_file_set(platform, names):
    """Only known release files may be signed, and each target present must be complete."""
    if platform not in PLATFORMS:
        raise ReleaseError(f"unknown platform {platform!r}")
    spec = PLATFORMS[platform]
    per_target = {
        target: {f"{program}-{target}{spec['suffix']}" for program in spec["programs"]}
        for target in spec["targets"]
    }
    known = set(spec["optional"]).union(*per_target.values())
    unknown = sorted(set(names) - known)
    if unknown:
        raise ReleaseError(f"unexpected files for a {platform} release: {', '.join(unknown)}")
    present = [target for target, required in per_target.items() if required & set(names)]
    if not present:
        raise ReleaseError(f"no {platform} programs found")
    for target in present:
        missing = sorted(per_target[target] - set(names))
        if missing:
            raise ReleaseError(f"{target} is incomplete; missing: {', '.join(missing)}")
    return present


def release_files(directory):
    files = []
    for path in sorted(directory.iterdir()):
        if path.name in (MANIFEST, SIGNATURE):
            continue
        if path.is_symlink() or not path.is_file():
            raise ReleaseError(f"{path.name} is not a regular file")
        if not NAME_RE.fullmatch(path.name):
            raise ReleaseError(f"unsupported file name: {path.name!r}")
        files.append(path)
    return files


def sha256_of(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def build_manifest(version, platform, commit, entries):
    lines = [HEADER, f"version {version}", f"platform {platform}", f"commit {commit}"]
    lines += [f"file {digest} {name}" for name, digest in sorted(entries.items())]
    return ("\n".join(lines) + "\n").encode("ascii")


def parse_manifest(data):
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError as error:
        raise ReleaseError("manifest is not plain ASCII") from error
    if not text.endswith("\n") or "\r" in text or "\0" in text:
        raise ReleaseError("manifest has unsupported line endings or characters")
    lines = text[:-1].split("\n")
    if lines[0] != HEADER:
        raise ReleaseError("unsupported manifest format")
    fields, files = {}, {}
    for line in lines[1:]:
        parts = line.split(" ")
        if len(parts) == 2 and parts[0] in ("version", "platform", "commit"):
            if parts[0] in fields:
                raise ReleaseError(f"manifest repeats {parts[0]}")
            fields[parts[0]] = parts[1]
        elif (
            len(parts) == 3
            and parts[0] == "file"
            and SHA256_RE.fullmatch(parts[1])
            and NAME_RE.fullmatch(parts[2])
            and parts[2] not in files
        ):
            files[parts[2]] = parts[1]
        else:
            raise ReleaseError("manifest has an invalid line")
    if set(fields) != {"version", "platform", "commit"} or not files:
        raise ReleaseError("manifest is incomplete")
    parse_version(fields["version"])
    if fields["platform"] not in PLATFORMS or not COMMIT_RE.fullmatch(fields["commit"]):
        raise ReleaseError("manifest has an invalid platform or commit")
    return {**fields, "files": files}


def create(directory, version, platform, commit):
    if parse_version(version) < MINIMUM_VERSION:
        raise ReleaseError("Nodara releases start at 0.3.0")
    if not COMMIT_RE.fullmatch(commit):
        raise ReleaseError("commit must be a full 40-character SHA")
    if (directory / SIGNATURE).exists():
        raise ReleaseError(f"{SIGNATURE} already exists; start from unsigned files")
    files = release_files(directory)
    targets = check_file_set(platform, [path.name for path in files])
    entries = {path.name: sha256_of(path) for path in files}
    (directory / MANIFEST).write_bytes(build_manifest(version, platform, commit, entries))
    return targets


def run_openssl(arguments):
    return subprocess.run(["openssl", *arguments], capture_output=True, check=False)


def sign(directory, key, passphrase_env=None):
    arguments = ["dgst", "-sha256", "-sign", str(key)]
    if passphrase_env:
        # The passphrase stays in the environment and never appears in the process list.
        arguments += ["-passin", f"env:{passphrase_env}"]
    arguments += ["-out", str(directory / SIGNATURE), str(directory / MANIFEST)]
    if run_openssl(arguments).returncode != 0:
        (directory / SIGNATURE).unlink(missing_ok=True)
        # openssl's own message is not repeated: it can describe the key.
        raise ReleaseError("signing failed; check the key and passphrase")


def verify(directory, public_keys):
    """Check the signature first, then the platform's file set and every file's checksum."""
    manifest_path, signature_path = directory / MANIFEST, directory / SIGNATURE
    if not manifest_path.is_file() or not signature_path.is_file():
        raise ReleaseError("release manifest or signature is missing")
    if not any(
        run_openssl(
            ["dgst", "-sha256", "-verify", str(key), "-signature", str(signature_path),
             str(manifest_path)]
        ).returncode == 0
        for key in public_keys
    ):
        raise ReleaseError("release signature verification failed")
    manifest = parse_manifest(manifest_path.read_bytes())
    actual = {path.name: path for path in release_files(directory)}
    if set(actual) != set(manifest["files"]):
        raise ReleaseError("files in the folder differ from the signed list")
    check_file_set(manifest["platform"], list(actual))
    for name, digest in manifest["files"].items():
        if sha256_of(actual[name]) != digest:
            raise ReleaseError(f"{name} does not match the signed checksum")
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("create", help="write the unsigned file list")
    make.add_argument("directory", type=Path)
    make.add_argument("--version", required=True)
    make.add_argument("--platform", required=True, choices=sorted(PLATFORMS))
    make.add_argument("--commit", required=True)
    signing = commands.add_parser("sign", help="sign the file list")
    signing.add_argument("directory", type=Path)
    signing.add_argument("--key", required=True, type=Path)
    signing.add_argument("--passphrase-env")
    checking = commands.add_parser("verify", help="check the signature and every file")
    checking.add_argument("directory", type=Path)
    checking.add_argument("--public-key", required=True, type=Path, action="append")
    options = parser.parse_args(argv)
    try:
        if options.command == "create":
            targets = create(options.directory, options.version, options.platform, options.commit)
            print(f"listed {options.platform} release for: {', '.join(targets)}")
        elif options.command == "sign":
            sign(options.directory, options.key, options.passphrase_env)
            print("signed")
        else:
            manifest = verify(options.directory, options.public_key)
            print(
                f"verified {manifest['platform']} {manifest['version']} "
                f"({len(manifest['files'])} files) from commit {manifest['commit']}"
            )
    except ReleaseError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
