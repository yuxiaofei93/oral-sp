#!/bin/sh
set -eu

project_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$project_root"

if [ ! -f .env ]; then
    cp .env.example .env
fi
set -a
. ./.env
set +a

python=${LOCAL_TEST_PYTHON:-"$project_root/.venv/bin/python"}
node=${LOCAL_TEST_NODE:-node}
if [ ! -x "$python" ] || ! command -v "$node" >/dev/null ||
    [ ! -f apps/web/node_modules/vite/bin/vite.js ]; then
    echo '请先按 README 的本地开发说明安装 Python 和前端依赖。' >&2
    exit 1
fi

web_host=127.0.0.1
lan_ip=${LOCAL_TEST_LAN_IP:-}
if [ -n "$lan_ip" ]; then
    if ! "$python" - "$lan_ip" <<'PY'
import ipaddress
import socket
import sys

try:
    address = ipaddress.IPv4Address(sys.argv[1])
    if address.is_loopback or address.is_unspecified:
        raise ValueError
    with socket.socket() as listener:
        listener.bind((str(address), 0))
except (ValueError, OSError):
    sys.exit(1)
PY
    then
        echo 'LOCAL_TEST_LAN_IP 必须是本机网卡的局域网 IPv4 地址。' >&2
        exit 1
    fi
    web_host=0.0.0.0
    export DJANGO_ALLOWED_HOSTS="${DJANGO_ALLOWED_HOSTS:-localhost,127.0.0.1},$lan_ip"
fi

runtime_dir="$project_root/var/local-test"
mkdir -p "$runtime_dir"
if ! mkdir "$runtime_dir/redeploy.lock" 2>/dev/null; then
    echo "已有重部署正在执行，请检查 $runtime_dir/redeploy.lock。" >&2
    exit 1
fi

started_pids=
cleanup() {
    for pid in $started_pids; do
        kill "$pid" 2>/dev/null || true
    done
    rmdir "$runtime_dir/redeploy.lock"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

stop_service() {
    name=$1 port=$2
    pid_file="$runtime_dir/$name.pid"
    if [ ! -f "$pid_file" ]; then
        return
    fi
    read -r pid < "$pid_file"
    if lsof -nP -a -p "$pid" -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
        kill "$pid"
    fi
    rm -f "$pid_file"
}

stop_feedback_worker() {
    pid_file="$runtime_dir/ai-feedback.pid"
    if [ ! -f "$pid_file" ]; then
        return
    fi
    read -r pid < "$pid_file"
    command_line=$(ps -p "$pid" -o command= 2>/dev/null || true)
    case "$command_line" in
        *'apps/api/manage.py run_ai_feedback'*) kill "$pid" 2>/dev/null || true ;;
    esac
    rm -f "$pid_file"
}

wait_for_port_to_close() {
    port=$1
    attempts=0
    while lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; do
        if [ "$attempts" -ge 5 ]; then
            echo "端口 $port 仍被占用，请先停止监听该端口的服务。" >&2
            exit 1
        fi
        attempts=$((attempts + 1))
        sleep 1
    done
}

start_service() {
    name=$1
    shift
    pid=$("$python" - "$runtime_dir/$name.log" "$@" <<'PY'
import subprocess
import sys

with open(sys.argv[1], "w") as log:
    service = subprocess.Popen(
        sys.argv[2:],
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
print(service.pid)
PY
    )
    started_pids="$started_pids $pid"
    printf '%s\n' "$pid" > "$runtime_dir/$name.pid"
}

wait_for_http() {
    name=$1 url=$2
    read -r pid < "$runtime_dir/$name.pid"
    attempts=0
    until curl --noproxy '*' --fail --silent --max-time 2 --output /dev/null "$url"; do
        if ! kill -0 "$pid" 2>/dev/null || [ "$attempts" -ge 20 ]; then
            echo "$name 启动失败，请查看 $runtime_dir/$name.log。" >&2
            exit 1
        fi
        attempts=$((attempts + 1))
        sleep 1
    done
}

"$python" apps/api/manage.py migrate --noinput
if [ -n "${LOCAL_TEST_ADMIN_PASSWORD:-}" ]; then
    "$python" apps/api/manage.py seed_test_accounts --with-admin
else
    "$python" apps/api/manage.py seed_test_accounts
fi

stop_service student 5173
stop_service teacher 5174
stop_service api 8000
stop_feedback_worker
for port in 8000 5173 5174; do
    wait_for_port_to_close "$port"
done

start_service api "$python" apps/api/manage.py runserver 127.0.0.1:8000 --noreload
start_service ai-feedback "$python" apps/api/manage.py run_ai_feedback
start_service student "$node" apps/web/node_modules/vite/bin/vite.js apps/web --config apps/web/vite.config.ts --mode student --host "$web_host" --port 5173 --strictPort
start_service teacher "$node" apps/web/node_modules/vite/bin/vite.js apps/web --config apps/web/vite.config.ts --mode teacher --host "$web_host" --port 5174 --strictPort

wait_for_http api http://127.0.0.1:8000/api/health/ready/
wait_for_http student http://127.0.0.1:5173/oral-sp/student/
wait_for_http student http://127.0.0.1:5173/oral-sp/api/health/ready/
wait_for_http teacher http://127.0.0.1:5174/oral-sp/teacher/
wait_for_http teacher http://127.0.0.1:5174/oral-sp/api/health/ready/
if [ -n "$lan_ip" ]; then
    wait_for_http student "http://$lan_ip:5173/oral-sp/api/health/ready/"
    wait_for_http teacher "http://$lan_ip:5174/oral-sp/api/health/ready/"
fi

started_pids=
printf '\n本地测试环境已就绪。日志目录 %s\n\n' "$runtime_dir"
"$project_root/scripts/local-test-info.sh"
if [ -n "$lan_ip" ]; then
    printf '\n局域网学生端  http://%s:5173/oral-sp/student/\n' "$lan_ip"
    printf '局域网教师端  http://%s:5174/oral-sp/teacher/\n' "$lan_ip"
fi
