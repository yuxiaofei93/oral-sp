#!/usr/bin/env python3
import argparse
import hashlib
import json
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CURRENT_RELEASE = "/opt/oral-sp/current"
CHECK_CURRENT = (
    f"if [ -L {CURRENT_RELEASE} ]; then readlink {CURRENT_RELEASE}; "
    f"elif [ -e {CURRENT_RELEASE} ]; then printf '%s\\n' {CURRENT_RELEASE}; fi"
)
CREATE_ADMIN = "sudo oral-sp-release manage createsuperuser"
ADMIN_SETUP_FAILED = 42
OPERATIONS = {
    "install": "全新安装并创建空 SQLite 库。",
    "update": "更新现有站点，按发布流程备份 SQLite 和附件后切换版本。",
    "reinstall": "停止现有站点并归档版本、配置和数据，再安装空 SQLite 库。",
}


def run(*command, **options):
    return subprocess.run(command, check=True, **options)


def package_matches(package, revision, host):
    try:
        checksum = package.with_suffix(".gz.sha256").read_text().split()
        with package.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if checksum != [digest, package.name]:
                return False
            stream.seek(0)
            with tarfile.open(fileobj=stream, mode="r:gz") as archive:
                member = archive.getmember("RELEASE.json")
                if not member.isfile():
                    return False
                with archive.extractfile(member) as manifest:
                    return json.load(manifest) == {"format": 1, "revision": revision, "host": host}
    except (KeyError, OSError, ValueError, tarfile.TarError, EOFError):
        return False


def package_for(revision, host):
    output = ROOT / "dist" / host
    filename = f"oral-sp-{revision}.tar.gz"
    for directory in (output, ROOT / "dist"):
        package = directory / filename
        if package_matches(package, revision, host):
            print(f"使用已校验的发布包 {package}", flush=True)
            return package
    run(sys.executable, ROOT / "deploy/build-release.py", revision, "--host", host, "--output", output)
    return output / filename


def read_site_settings(source, operation):
    content = source.read_text(encoding="utf-8-sig")
    options = {}
    for line in content.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            break
        match = re.fullmatch(r"#\s*ORALSP_(SERVER|HOST)=(\S+)", line)
        if match:
            options[match[1].lower()] = match[2]
    if operation == "update":
        return options, None
    required = re.findall(
        r"(?m)^[ \t]*(EMAIL_HOST|EMAIL_HOST_USER|EMAIL_HOST_PASSWORD|DEFAULT_FROM_EMAIL|LLM_API_KEY)="
        r"[^\r\n]*(?:__FILL_[A-Z_]+__|replace-with-[a-z-]+)",
        content,
    )
    if required:
        raise ValueError(f"请填写 {source} 中的配置项：{', '.join(required)}")
    return options, content


def release_on_server(operation, server, package, revision, *, environment=None):
    with tempfile.TemporaryDirectory(prefix="oralsp-ssh-", dir="/tmp") as directory:
        socket = str(Path(directory) / "control")
        scp = ("scp", "-o", f"ControlPath={socket}", "-o", "ControlMaster=no", "-o", "BatchMode=yes", "--")
        run("ssh", "-M", "-S", socket, "-o", "ControlPersist=5m", "-o", "ServerAliveInterval=30",
            "-fN", "--", server)
        ssh = ("ssh", "-S", socket, "-o", "ControlMaster=no", "-o", "BatchMode=yes")
        remote_env = None
        try:
            current = run(*ssh, "--", server, CHECK_CURRENT, capture_output=True, text=True).stdout.strip()
            if operation == "install" and current:
                revision_name = Path(current).name
                raise RuntimeError(
                    f"服务器已有安装 {revision_name}。保留现有数据请选择 update，空库重装请选择 reinstall。"
                )
            if operation == "update" and not current:
                raise RuntimeError("服务器没有活动版本。全新安装请选择 install。")

            upload = run(*ssh, "--", server, (
                "umask 077; mkdir -p incoming/oral-sp && mktemp -d incoming/oral-sp/upload.XXXXXXXX"
            ), capture_output=True, text=True).stdout.strip()
            if not re.fullmatch(r"incoming/oral-sp/upload\.[a-zA-Z0-9]+", upload):
                raise RuntimeError("服务器未返回有效的上传目录。")
            checksum = package.with_suffix(".gz.sha256")
            run(*scp, package, checksum, f"{server}:{upload}/")
            cd = f"cd {shlex.quote(upload)}"
            steps = [cd, shlex.join(("sha256sum", "-c", checksum.name))]
            installer = "deploy/install-release.py"
            uninstaller = "deploy/uninstall-production.py"
            if operation == "update":
                action = shlex.join(("sudo", "oral-sp-release", "deploy", package.name))
            else:
                files = (installer, uninstaller) if operation == "reinstall" else (installer,)
                steps.append(shlex.join(("tar", "-xzf", package.name, *files)))
                steps.append(f"python3 {installer} bootstrap --help >/dev/null")
                arguments = ("--env", "site.env") if environment is not None else ()
                action = shlex.join(("sudo", "python3", installer, "bootstrap", package.name, *arguments))
                if operation == "reinstall":
                    action = f"sudo python3 {uninstaller} --apply && {action}"
            run(*ssh, "--", server, " && ".join(steps))

            print(f"\n{OPERATIONS[operation]}")
            print(f"服务器 {server} 将执行\n  {cd} && {action}")
            if operation != "update":
                print(f"确认上线后创建管理员\n  {CREATE_ADMIN}")
            if input("开始执行？[y/N] ").strip().lower() not in {"y", "yes"}:
                print(f"已取消。发布包保留在 {server}:{upload}/")
                return
            if environment is not None and operation != "update":
                local_env = Path(directory) / "site.env"
                local_env.touch(mode=0o600, exist_ok=False)
                local_env.write_text(environment, encoding="utf-8")
                remote_env = f"{upload}/{local_env.name}"
                run(*scp, local_env, f"{server}:{remote_env}")
                run(*ssh, "--", server, shlex.join(("chmod", "600", "--", remote_env)))
            active = f'test "$(readlink {CURRENT_RELEASE})" = /opt/oral-sp/releases/{revision}'
            command = f"{cd} && {action} && {active}"
            if operation != "update":
                notice = shlex.join(("printf", "%s\\n", "新站已上线。请填写管理员邮箱、显示名称和密码。"))
                command += f" && {{ {notice}; {CREATE_ADMIN} || exit {ADMIN_SETUP_FAILED}; }}"
            try:
                run(*ssh, "-tt", "--", server, command)
            except subprocess.CalledProcessError as error:
                if operation != "update" and error.returncode == ADMIN_SETUP_FAILED:
                    sys.exit(f"新站已上线，管理员创建未完成。可登录服务器后单独执行 {CREATE_ADMIN}。")
                raise
            print(f"发布完成，活动版本 {revision}。")
        finally:
            try:
                if remote_env is not None:
                    cleanup = subprocess.run(
                        (*ssh, "--", server, shlex.join(("rm", "-f", "--", remote_env))),
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                    )
                    if cleanup.returncode != 0:
                        print(f"临时配置未清理，请删除服务器上的 {remote_env}。", file=sys.stderr)
            finally:
                subprocess.run(("ssh", "-S", socket, "-O", "exit", "--", server),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def main():
    parser = argparse.ArgumentParser(description="从本机打包、上传和部署 OralSP。")
    parser.add_argument("operation", choices=OPERATIONS, help="install 首装，update 更新，reinstall 空库重装")
    parser.add_argument("--server", help="SSH 别名或 user@host（默认 oral-sp）")
    parser.add_argument("--host", help="站点 HTTPS 域名（默认 wishine.top）")
    parser.add_argument("--env", type=Path, help="本机生产配置文件，供 install 和 reinstall 使用")
    args = parser.parse_args()
    options, environment = read_site_settings(args.env, args.operation) if args.env is not None else ({}, None)
    server = args.server or options.get("server", "oral-sp")
    host = (args.host or options.get("host", "wishine.top")).lower()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", host):
        parser.error("--host 需要填写域名，格式如 wishine.top")
    if not sys.stdin.isatty():
        parser.error("请在交互式终端执行，以便确认发布命令和输入密码")
    revision = run("git", "rev-parse", "--verify", "HEAD^{commit}", cwd=ROOT, capture_output=True, text=True).stdout.strip()
    print(f"发布已提交的 Git 版本 {revision} 到 https://{host}。", flush=True)
    package = package_for(revision, host)
    release_on_server(args.operation, server, package, revision, environment=environment)


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        sys.exit("已中断发布。")
    except subprocess.CalledProcessError as error:
        sys.exit(f"发布失败，命令退出状态为 {error.returncode}。请查看上方输出。")
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(f"发布失败：{error}")
