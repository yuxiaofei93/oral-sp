#!/bin/sh
set -eu

project_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if [ -f "$project_root/.env" ]; then
    . "$project_root/.env"
fi

cat <<'EOF'
学员端  http://127.0.0.1:5173/oral-sp/student/
  登录邮箱  student1@oral-sp.test、student2@oral-sp.test、student3@oral-sp.test
  初始密码  123456

教师与管理员端  http://127.0.0.1:5174/oral-sp/teacher/
  教师    下拉选择「测试教师1」（teacher1@oral-sp.test），初始密码 123456
  管理员  下拉选择「测试管理员1」（admin1@oral-sp.test）
EOF
printf '  管理员密码  %s\n' "${LOCAL_TEST_ADMIN_PASSWORD:-未配置（请在本地 .env 中填写 LOCAL_TEST_ADMIN_PASSWORD）}"

printf '\n两个入口共享登录会话。同时测试不同身份时，可用无痕窗口打开其中一个入口。\n'
