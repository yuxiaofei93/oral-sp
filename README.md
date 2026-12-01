# 口腔问诊训练系统

面向口腔医学教学的 AI 标准化患者（AI-SP）MVP。系统以结构化病例、单阶段问诊、受控资料释放和可追溯评分为核心，不用于真实患者诊疗。

## 角色与职责

- **学生**（也称学员）通过学生端参加问诊训练、提交答卷和查看反馈。界面与文档统一使用“学生”。
- **教师**（也称老师）按授权范围管理病例、班级和问诊任务，并复核学生答卷。
- **管理员**负责账号授权和全局管理，可以访问学生管理等管理员专属功能。

教师与管理员共用教师端登录入口，系统按账号角色授予权限。

## 当前功能

- React + TypeScript 前端。
- Django + Django REST Framework 后端。
- SQLite 本地开发和内测数据库，并保留 PostgreSQL 适配能力。
- 本地私有媒体存储，不依赖 S3 或 MinIO。
- 适配 1 核 1 GB 主机的单 worker 和低内存数据库配置。
- API 存活及数据库就绪检查。
- JSON 应用日志、请求问题编号、邮件投递事件和生产配置检查。
- 邮箱验证码注册、邮箱加密码登录、忘记密码和当前用户接口。
- 学生、教师、管理员三类角色及班级基础数据模型。
- 教师病例列表和七步式结构化病例编辑器。
- 患者病情资料、文字检查结果、诊断和评分规则编辑。
- 乐观锁草稿保存、内容哈希、幂等发布和不可变版本快照。
- 教师任务发布、班级名单快照、结束任务和反馈发布 API。
- 学生任务列表、一次作答限制、服务端整场计时和单次最终交卷。
- 不可修改/删除的问诊消息、客户端幂等消息编号和模型调用审计。
- Mock、DeepSeek 与通用 OpenAI-compatible 患者模型网关；诊断泄露时回退规则回答。
- 学生问诊工作台、版本化病例草稿自动保存、单份病例交卷和延迟反馈查看。
- 交卷前始终可用的口腔体格检查申请、患者同意、私有图片/附件释放和可追溯评分。
- 体格检查后患者可按配置主动询问诊断、治疗和后续检查；医生仍可继续问诊，患者会优先回答医生的新问题，并跳过会话中已经说明的追问主题。
- 学生准备结束问诊时，患者会主动确认本次诊疗是否结束；只有学生明确确认后才结束对话并允许最终提交病例。
- 教师查看班级名单，学生注册时自助选班，管理员负责调班。
- 教师问诊任务页面，包括病例版本选择、名单快照、作答进度、结束任务和反馈发布。
- 标准诊断、检查选择、体格检查申请和病例字段关键词的确定性规则评分。
- 每个评分项保存消息或病例记录证据，教师可以查看单个学生完整答卷。
- 学生在反馈发布后查看自动得分、待评价分值、遗漏项、错误项和标准答案。
- 教师可逐项复核自动分或待评价项，并填写必需的改分理由和总体评语。
- 每次复核生成不可覆盖的审计版本；反馈发布后成绩和评语冻结。
- 教师答卷页按问诊任务展示学生的作答状态、用时和当前得分，支持查看单份答卷。
- 教师可导出带 UTF-8 BOM 的 CSV 名单与成绩明细，导出内容采用表格公式注入防护。
- 会话从交卷或超时结束时保留 180 天，并提供默认只预览、显式确认才删除的清理命令。

尚未实现跨任务统计筛选。规则无法可靠判定的评分项会明确标记为“待评价”，由教师复核赋分；患者模型不会生成学生分数。

产品需求见 [oral-clinic-ai-product-design.md](./oral-clinic-ai-product-design.md)。

## 目录

```text
apps/
  api/       Django API 和领域模块
  web/       React 学生端和教师端
docs/
  decisions/ 已确认的架构和产品决策
deploy/      Gunicorn、Nginx、前端构建和 SQLite 备份脚本
```

## 本地开发

首次准备环境：

```bash
test -f .env || cp .env.example .env
make api-install
make web-install
```

启动后端前先加载本地环境变量并初始化 SQLite：

```bash
set -a
source .env
set +a

.venv/bin/python apps/api/manage.py migrate
.venv/bin/python apps/api/manage.py runserver 0.0.0.0:8000
```

在另外两个终端分别启动学生端和教师端：

```bash
npm --prefix apps/web run dev:student
npm --prefix apps/web run dev:teacher
```

启动后访问：

- 学生登录与注册：`http://localhost:5173/oral-sp/student/`
- 教师与管理员登录：`http://localhost:5174/oral-sp/teacher/`
- API 存活检查：`http://localhost:5173/oral-sp/api/health/live/`
- API 就绪检查：`http://localhost:5173/oral-sp/api/health/ready/`
- 获取 CSRF Token：`http://localhost:5173/oral-sp/api/auth/csrf/`

学生端与教师端分别使用 `/oral-sp/student/` 和 `/oral-sp/teacher/` 子目录入口。教师和管理员在教师入口的下拉框选择已授权账号、输入密码后，可进入病例库、班级管理、问诊任务三个工作区。自助注册仅在学生入口开放，学生必须选择一个当前有效的班级，注册成功后会自动加入该班；教师和管理员由 Django Admin 授权。入口隔离只负责交互引导，后端 API 仍会独立校验每个账号的角色权限。

运行全部测试和本地构建：

```bash
make api-test
make api-lint
make web-test
make web-build
```

生产环境由 `./deploy/build-frontends.sh` 生成两个前端，分别部署到 `https://wishine.top/oral-sp/student/` 与 `https://wishine.top/oral-sp/teacher/`。各功能使用独立 URL，支持刷新和浏览器前进后退。对外接口统一为 `/oral-sp/api/`，反向代理至 Django `/api/`；两端共享登录会话，使用本项目专属 Cookie。首次安装需配置 Nginx 路径片段和后端允许域名，详见 [部署与页面路径](docs/portal-deployment.md)。

开发测试阶段可使用手动初始化的固定教师、学生账号，账号清单及命令见 [固定测试账号](docs/test-accounts.md)。

运行 `./scripts/redeploy-local-test.sh` 会在数据库迁移后初始化测试教师、学生和班级。若在本地 `.env` 中配置了 `LOCAL_TEST_ADMIN_PASSWORD`，也会初始化测试管理员。重复部署会保留已有账号的密码和停用状态。运行 `./scripts/local-test-info.sh` 可查看本地入口和账号。

安装依赖后，运行 `./scripts/redeploy-local-test.sh` 可应用数据库迁移，重启脚本管理的 API 和两个前端，并在就绪后打印登录信息。脚本复用数据库和现有账号，日志位于 `var/local-test/`。如果这些端口已由手动启动的服务占用，首次运行前请先停止那些服务。可在本地 `.env` 中通过 `LOCAL_TEST_PYTHON` 和 `LOCAL_TEST_NODE` 指定运行时。

### 病例导入与导出

用项目的 Django 管理命令把病例从旧库迁移到新库。导出包包含病例、草稿和已发布版本、
患者资料、体检、检查、诊断与评分规则，以及体检附件。包中可能包含敏感资料，请保存在受控目录。

先在原数据库和原附件目录的配置下导出。省略 `--code` 会导出全部病例，重复指定可导出多个病例。

```sh
.venv/bin/python apps/api/manage.py export_cases /path/to/cases.json --code CASE-000001
```

将数据库配置指向新库，执行 `migrate` 并创建目标账号后导入。导入会把病例、版本和附件的
创建者关联到指定账号。遇到重复编号或记录冲突，整批导入会撤销。

```sh
.venv/bin/python apps/api/manage.py import_cases /path/to/cases.json --owner teacher1@oral-sp.test
```

账号、班级、训练记录和系统级患者模板需要单独处理。确认新库中的病例和附件可用后，再处理旧库。

## 最小教学流程

1. 管理员在 Django Admin 中创建教师账号或添加教师角色；MVP 暂不开放教师自助注册。
2. 管理员在“班级管理”创建班级并选择负责教师。
3. 学生使用邮箱验证码自助注册并选择班级，系统自动把学生加入该班。
4. 教师可在“我的班级”查看归属自己的班级和成员名单。管理员可在“班级管理”查看所有班级并删除或恢复班级。删除后保留学生关系、历史任务和答卷。
5. 教师在“病例库”完成结构化病例编辑并发布不可变版本。
6. 教师在“问诊任务”中选择病例版本和班级，设置开放时间、最晚截止时间和整场限时。
7. 学生开始后仅有一次作答机会；问诊与病例编辑在交卷前同时开放，病例草稿自动保存，最终只提交一次。教师可查看未开始、作答中、已交卷和已超时人数。
8. 教师在答卷详情中检查规则评分，必要时逐项复核教师评价项或调整规则分。
9. 教师结束任务后再发布反馈，学生随后才能看到成绩、评语、标准诊断和标准检查。

任务发布时复制班级名单快照，之后调整班级只影响未来任务。

## 本地邮箱验证码

默认 `EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend`，不会向真实邮箱发信。点击“获取验证码”后，六位验证码会完整输出在正在运行 Django API 的终端中。部署测试服务时再把 `EMAIL_BACKEND` 切换为 SMTP，并填写 `.env.example` 中的邮件服务变量；前端和业务接口无需再次修改。

## DeepSeek 模型配置

本地开发默认使用 `mock` 网关，可演练查体与结束确认流程。根据病情资料生成问诊回答需要配置外部模型。接入 DeepSeek 时，在服务端 `.env` 中设置：

```dotenv
LLM_PROVIDER=deepseek
LLM_BASE_URL=https://api.deepseek.com
LLM_API_KEY=sk-替换为你自己的密钥
LLM_MODEL=deepseek-v4-flash
LLM_TIMEOUT_SECONDS=30
```

不要把真实密钥提交到仓库或粘贴到聊天中。本地启动前加载项目根目录的 `.env`；修改后需重新加载环境变量并重启 API 服务。

病例编辑页用一个文本框录入完整的患者病情资料。普通问诊每轮把整份资料、当前问题、对话历史和患者表达风格一次交给模型。模型按当前提问范围作答，资料不足时由患者表达不确定。文本段落不参与计分。查体结果、标准诊断、评分答案和用户身份由服务端管理，查体后的主动追问和问诊结束确认由各自的流程处理。

接口行为、数据边界和故障处理见 [DeepSeek 接入说明](./docs/deepseek-integration.md)。

## 低配部署说明

1 核 1 GB 主机只运行一个 API worker。MVP 不在同一台机器运行 MinIO、Redis、Celery 或本地大模型。建议配置 1–2 GB swap，并在真实课堂前用预期人数进行一次并发测试。

当前阿里云内测机采用 SQLite、Gunicorn、Nginx 和 Certbot，不需要 Docker 或 PostgreSQL。同域名子目录、HTTPS、systemd、SQLite 备份和更新回滚流程见 [阿里云 Debian 13 原生部署文档](./docs/deployment-aliyun-debian.md)。服务器使用本地 `.env.production`。

页面出现服务端错误时会显示问题编号。提供问题编号、发生时间、域名和操作步骤后，可按 [生产问题定位手册](./docs/production-troubleshooting.md) 从 systemd journal 关联请求日志和业务异常。

外部模型密钥只能通过服务端环境变量提供，不能提交到 Git、返回给浏览器或记录到日志。

## 数据保留清理

先预览超过半年保留期的数据范围：

```bash
.venv/bin/python apps/api/manage.py purge_expired_simulation_data
```

确认预览范围并完成数据库备份后，显式执行：

```bash
.venv/bin/python apps/api/manage.py purge_expired_simulation_data --execute
```

详细边界和定时运行建议见 [数据保留与清理说明](./docs/data-retention.md)。
