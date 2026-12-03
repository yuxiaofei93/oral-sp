#!/usr/bin/env python3
import argparse
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def normalize(member):
    if not (member.isfile() or member.isdir()):
        raise ValueError(f"Unsupported release file: {member.name}")
    member.uid = member.gid = 0
    member.uname = member.gname = ""
    member.mtime = 0
    member.mode = 0o755 if member.isdir() or member.mode & 0o111 else 0o644
    member.pax_headers.clear()
    return member


def build(ref, host, output):
    revision = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"],
        cwd=ROOT, text=True,
    ).strip()
    output.mkdir(parents=True, exist_ok=True)
    filename = f"oral-sp-{revision}.tar.gz"
    with tempfile.TemporaryDirectory(prefix=".oral-sp-build-", dir=output) as temp:
        workspace = Path(temp) / "source"
        workspace.mkdir()
        source = Path(temp) / "source.tar"
        with source.open("wb") as stream:
            subprocess.run(
                ["git", "archive", revision, "apps/api", "apps/web", "deploy"],
                cwd=ROOT, stdout=stream, check=True,
            )
        with tarfile.open(source) as archive:
            archive.extractall(workspace, filter="data")
        if not (workspace / "deploy/install-release.py").is_file():
            raise ValueError("The selected Git commit predates the versioned release workflow")

        web = workspace / "apps/web"
        env = {
            **os.environ,
            "VITE_STUDENT_PORTAL_URL": f"https://{host}/oral-sp/student",
            "VITE_TEACHER_PORTAL_URL": f"https://{host}/oral-sp/teacher",
        }
        subprocess.run(["npm", "ci", "--no-audit", "--no-fund"], cwd=web, check=True)
        for portal in ("student", "teacher"):
            subprocess.run(["npm", "run", f"build:{portal}"], cwd=web, env=env, check=True)

        manifest = workspace / "RELEASE.json"
        manifest.write_text(json.dumps({"format": 1, "revision": revision, "host": host}) + "\n")
        package = Path(temp) / filename
        with (
            package.open("wb") as raw,
            gzip.GzipFile(fileobj=raw, filename="", mode="wb", mtime=0) as zipped,
            tarfile.open(fileobj=zipped, mode="w") as archive,
        ):
            for path in ("RELEASE.json", "apps/api", "apps/web/dist", "deploy"):
                archive.add(workspace / path, arcname=path, filter=normalize)
        with package.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        checksum = Path(temp) / f"{filename}.sha256"
        checksum.write_text(f"{digest}  {filename}\n")
        package.replace(output / filename)
        checksum.replace(output / checksum.name)
    print(output / filename)
    print(output / checksum.name)


def main():
    parser = argparse.ArgumentParser(description="Build a release from a committed Git revision.")
    parser.add_argument("ref", nargs="?", default="HEAD")
    parser.add_argument("--host", default="wishine.top", help="Public DNS name without scheme or path.")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", args.host):
        parser.error("--host must be a DNS name")
    build(args.ref, args.host.lower(), args.output.resolve())


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Build failed: {error}")
