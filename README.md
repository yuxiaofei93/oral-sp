# 口腔问诊训练系统

## 本地安装与启动

需要 Python 3.12–3.14（终端中的 `python3`）、Node.js 20.19+（20.x）或 22.12+、npm、make、curl 和 lsof。在仓库根目录执行：

```sh
make api-install
make web-install
./scripts/redeploy-local-test.sh
```

脚本首次运行时从 `.env.example` 创建 `.env`，应用数据库迁移，初始化测试班级和账号，然后启动 API 和两个前端。重复运行会复用本地数据并重启脚本管理的服务。若端口 8000、5173 或 5174 已被手动启动的服务占用，先停止对应服务。

- [学生端](http://127.0.0.1:5173/oral-sp/student/)使用 `student1@oral-sp.test` 登录。
- [教师端](http://127.0.0.1:5174/oral-sp/teacher/)选择「测试教师1」。
- 两个账号的初始密码都是 `123456`。同时测试两种身份时，可用无痕窗口打开其中一个入口。

需要测试管理员时，在 `.env` 中设置 `LOCAL_TEST_ADMIN_PASSWORD` 后重新运行启动脚本。运行 `./scripts/local-test-info.sh` 可查看入口和测试账号。

## 本地配置与日志

- SQLite 数据库默认在 `apps/api/var/db.sqlite3`，私有附件默认在 `apps/api/var/private-media/`。
- 默认使用 Mock 患者模型。邮箱验证码写入 API 日志，日志目录为 `var/local-test/`。
- 修改 `.env` 后，重新运行 `./scripts/redeploy-local-test.sh` 使配置生效。

## 运行检查

```sh
make test      # 后端测试、前端测试及双端构建
make api-lint  # 后端静态检查
```
