#!/bin/sh
set -eu

project_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
web_root="$project_root/apps/web"

export VITE_STUDENT_PORTAL_URL=${VITE_STUDENT_PORTAL_URL:-https://wishine.top/oral-sp/student}
export VITE_TEACHER_PORTAL_URL=${VITE_TEACHER_PORTAL_URL:-https://wishine.top/oral-sp/teacher}

npm --prefix "$web_root" ci --no-audit --no-fund
npm --prefix "$web_root" run build:student
npm --prefix "$web_root" run build:teacher
