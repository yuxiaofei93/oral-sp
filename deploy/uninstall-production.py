#!/usr/bin/env python3
import argparse
import fcntl
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

UNITS = ("oral-sp-ai-feedback.service", "oral-sp-api.service")
OFFLINE_SNIPPET = """# OralSP is uninstalled. The bootstrap command replaces this snippet.
location = /oral-sp { return 410; }
location ^~ /oral-sp/ { return 410; }
"""


def run(*command, **options):
    return subprocess.run(command, check=True, **options)


def present(path):
    return path.exists() or path.is_symlink()


class ProductionUninstall:
    def __init__(self, filesystem=Path("/")):
        self.filesystem = filesystem
        self.app = filesystem / "opt/oral-sp"
        self.data = filesystem / "var/lib/oral-sp"
        self.config = filesystem / "etc/oral-sp/production.env"
        self.units = filesystem / "etc/systemd/system"
        self.snippet = filesystem / "etc/nginx/snippets/oral-sp-locations.conf"
        self.command = filesystem / "usr/local/sbin/oral-sp-release"
        self.backups = filesystem / "var/backups/oral-sp"

    @property
    def paths_to_archive(self):
        return (
            self.app / "current", self.app / "releases", self.app / ".current-next",
            self.data, self.config, self.command, *(self.units / unit for unit in UNITS),
        )

    def show_plan(self):
        print("Stop and disable the OralSP API and AI feedback services.")
        print(f"Set /oral-sp/ to HTTP 410 using {self.snippet}, validate Nginx and reload it.")
        print("Archive the following paths when present:")
        for path in self.paths_to_archive:
            print(f"  {path}")
        print(f"Archive location: {self.backups}, with adjacent private archives for separate filesystems.")

    def check_units(self):
        managed = []
        for unit in UNITS:
            if not present(self.units / unit):
                continue
            working_directory = run(
                "systemctl", "show", "--property=WorkingDirectory", "--value", unit,
                capture_output=True, text=True,
            ).stdout.strip()
            if working_directory != str(self.app / "current/apps/api"):
                raise RuntimeError(f"{unit} is outside the versioned OralSP installation")
            managed.append(unit)
        return managed

    def take_site_offline(self, archive):
        if not present(self.snippet):
            return
        if self.snippet.read_text() == OFFLINE_SNIPPET:
            run("nginx", "-t")
            run("systemctl", "reload", "nginx")
            return
        saved = archive / self.snippet.name
        shutil.copy2(self.snippet, saved, follow_symlinks=False)
        with tempfile.NamedTemporaryFile(mode="w", dir=self.snippet.parent, delete=False) as stream:
            staged = Path(stream.name)
            try:
                stream.write(OFFLINE_SNIPPET)
                stream.flush()
                staged.chmod(0o644)
                staged.replace(self.snippet)
            finally:
                staged.unlink(missing_ok=True)
        try:
            run("nginx", "-t")
            run("systemctl", "reload", "nginx")
        except BaseException:
            self.snippet.unlink(missing_ok=True)
            shutil.copy2(saved, self.snippet, follow_symlinks=False)
            raise

    def archive_path(self, path, archive):
        target = archive / path.relative_to(self.filesystem)
        if path.parent.stat().st_dev != archive.stat().st_dev:
            target = path.parent / f".oral-sp-{archive.name}" / path.name
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.rename(target)
        print(f"Archived {path} -> {target}", flush=True)

    def uninstall(self):
        self.app.mkdir(mode=0o755, parents=True, exist_ok=True)
        with (self.app / ".deploy.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RuntimeError("Another OralSP release operation is in progress") from error
            if present(self.app / "deployment-pending.json") or present(self.app / "migration-in-progress"):
                raise RuntimeError("An OralSP deployment is pending. Recover it before uninstalling.")
            units = self.check_units()
            paths = [path for path in self.paths_to_archive if present(path)]
            if not paths and (not present(self.snippet) or self.snippet.read_text() == OFFLINE_SNIPPET):
                run("systemctl", "daemon-reload")
                print("OralSP is already uninstalled.")
                return
            self.backups.mkdir(mode=0o700, parents=True, exist_ok=True)
            archive = Path(tempfile.mkdtemp(prefix="uninstall-", dir=self.backups))
            print(f"Uninstall archive: {archive}", flush=True)

            self.take_site_offline(archive)
            if units:
                run("systemctl", "stop", *units)
                run("systemctl", "disable", *units)
            for path in paths:
                self.archive_path(path, archive)
            run("systemctl", "daemon-reload")
            print("OralSP uninstalled. The fresh bootstrap can now run.")


def main():
    parser = argparse.ArgumentParser(description="Uninstall the versioned OralSP production installation.")
    parser.add_argument("--apply", action="store_true", help="Execute the displayed plan and take OralSP offline")
    args = parser.parse_args()
    uninstall = ProductionUninstall()
    uninstall.show_plan()
    if args.apply:
        if os.geteuid() != 0:
            parser.error("Run --apply with sudo on the production server")
        uninstall.uninstall()


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError, KeyboardInterrupt) as error:
        sys.exit(f"Uninstall failed: {error or type(error).__name__}")
