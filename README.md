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

### 让同一局域网的设备访问

将下列地址换成运行服务的电脑的局域网 IPv4 地址，再执行启动脚本。

```sh
LOCAL_TEST_LAN_IP=192.168.1.10 ./scripts/redeploy-local-test.sh
```

另一台设备可打开脚本显示的学生端和教师端地址，用现有测试账号登录。各设备独立登录，同一账号的练习记录保存在同一份本地数据库里。体验结束后，运行 `./scripts/redeploy-local-test.sh` 即可恢复仅本机访问。

## 本地配置与日志

- SQLite 数据库默认在 `apps/api/var/db.sqlite3`，私有附件默认在 `apps/api/var/private-media/`。
- 默认使用 Mock 患者模型。邮箱验证码写入 API 日志，日志目录为 `var/local-test/`。
- 修改 `.env` 后，重新运行 `./scripts/redeploy-local-test.sh` 使配置生效。

## 运行检查

```sh
make test         # 后端、前端、双端构建和发布测试
make api-lint     # 后端静态检查
make deploy-test  # 单独运行发布测试
```

## 生产发布

生产环境使用单机 SQLite3。从本机运行 `make deploy-init`、`make deploy-update` 或 `make deploy-reinit` 完成打包、上传和部署。Make 会直接使用项目的 `.venv` 并读取项目根目录已有的 `site.env`。首次配置、日常发布和回滚见 [生产发布手册](deploy/README.md)。

## AI 带教评语

学员提交病例后，提交位置会显示评语生成进度，完成后自动跳转到评语与引用，也可稍后从练习记录查看。后台遇到可恢复的生成错误会自动重试一次。如果重试后仍有校验错误，但已有合格的评语，页面会显示通过校验的条目。如果最终失败，页面会显示练习已提交和评语状态，后台日志会记录失败原因。教师可在练习记录中查看同一份评语。任务的成绩和标准答案沿用统一发布流程。

### 复用教材数据

将教材数据包解压到仓库的 `var/textbook/`。其他应用也可以直接使用其中的 UTF-8 JSONL 文件。

- `manifest.json` 记录书目信息、PDF 校验值、章节书签和文件校验值。
- `pages.jsonl` 保留全部 PDF 页，包含印刷页码、PDF 原文字层、OCR 行及定位框、按页整理的正文。
- `passages.jsonl` 包含用于检索的文本片段，每条有编号、章节、页码和正文行范围。
- `validation.json` 记录页码覆盖、文件校验和检索样例。

文本和表格来自 PDF 文字层和 OCR。引用的重要知识点和表格可通过双页码回到原件核对。日常运行和后续换检索方式均可直接使用这份数据。

使用以下命令重新校验数据包。加上 `--source-pdf /path/to/book.pdf` 还可以校验原始 PDF。

```sh
PYTHONPATH=apps/api .venv/bin/python scripts/validate-textbook.py var/textbook
```

需要重新生成时，提取脚本使用 `pypdf`，macOS 的第二套文字识别使用系统 Vision。

```sh
swiftc -O scripts/textbook-ocr.swift -o /tmp/oralsp-textbook-ocr
/tmp/oralsp-textbook-ocr "/path/to/book.pdf" 1 227 > /tmp/oralsp-textbook-ocr.jsonl
python3 scripts/prepare-textbook.py "/path/to/book.pdf" var/textbook --ocr /tmp/oralsp-textbook-ocr.jsonl
```

### 运行评语服务

本地重部署脚本会在迁移后启动评语进程。设置 `AI_FEEDBACK_ENABLED=true` 启用生成。评语复用 `LLM_*` 模型配置，每次请求包含学员可见的模拟问诊和检查、提交病历、训练维度和检索到的少量教材正文。可以用 `AI_TEXTBOOK_DIR` 指向另一份兼容数据。

生产环境把教材解压到 `/var/lib/oral-sp/textbook`，在 `/etc/oral-sp/production.env` 设置 `AI_FEEDBACK_ENABLED=true`。按 [生产发布手册](deploy/README.md#ai-带教评语) 启用评语进程。
