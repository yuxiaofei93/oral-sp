# OralSP 生产发布

发布机负责构建双端静态文件。服务器使用 Nginx、Gunicorn、systemd 和 SQLite3，每个 Git 提交有独立的应用目录与 Python 虚拟环境。

| 路径 | 用途 |
| --- | --- |
| `/opt/oral-sp/releases/<commit>` | 已安装的应用版本和依赖 |
| `/opt/oral-sp/current` | Nginx 和 systemd 使用的活动版本 |
| `/etc/oral-sp/production.env` | 生产配置和凭据 |
| `/var/lib/oral-sp` | SQLite、私有附件和教材 |
| `/var/backups/oral-sp` | SQLite 和私有附件快照，由 root 管理 |

## 1. 配置一次本机和服务器

本机准备 Python 3.12–3.14、Git、Node.js 和 npm。服务器准备 Python 3.12–3.14、`python3-venv`、`curl`、Nginx、systemd 和 `www-data` 用户，安装后端依赖时需要能访问 pip 软件源。

在本机的 `~/.ssh/config` 配置 `oral-sp`，替换 SSH 地址和用户名。下面使用密码登录。

```sshconfig
Host oral-sp
    HostName SERVER_SSH_ADDRESS
    User DEPLOY_USER
    PubkeyAuthentication no
```

在本机运行 `ssh oral-sp` 确认能登录，输入 `exit` 返回本机终端。服务器的 HTTPS 站点需要能在 `127.0.0.1:443` 接收对应域名的请求。在该站点的 `server` 块加入下面一行。首次安装会创建或替换该片段，并在校验 Nginx 配置后重载。

```nginx
include /etc/nginx/snippets/oral-sp-locations.conf;
```

已部署过 OralSP 的服务器通常已经有这个片段。默认站点域名是 `wishine.top`，其他域名在发布命令末尾加 `--host 你的域名`。也可以加 `--server 用户名@服务器地址`，直接指定 SSH 目标。

### 本地配置文件

想复用 SMTP 和模型配置时，在项目根目录准备一份 `site.env`。已有文件直接编辑，首次创建可以从 [生产配置模板](production.env.example) 复制。

```sh
test -e site.env || install -m 600 deploy/production.env.example site.env
```

填写 SMTP 账号、密码或授权码、发件地址和模型 API Key。可以在文件顶部用 `# ORALSP_SERVER=用户@地址` 和 `# ORALSP_HOST=站点域名` 保存服务器和站点设置。改域名时也更新 `DJANGO_ALLOWED_HOSTS` 和 `DJANGO_CSRF_TRUSTED_ORIGINS`。命令行上的 `--server` 和 `--host` 优先于文件设置。

`site.env` 由 Git 忽略。发布时它通过 SSH 单独传输，确认执行后才上传。安装和重装完成或退出后，脚本会清理服务器上的临时副本。SSH 和 `sudo` 密码仍在终端输入。

## 2. 在本机执行一条发布命令

把要发布的改动提交到 Git，然后在项目根目录按当前情况选择一条命令。若本机使用项目虚拟环境，可以把 `python3` 换成 `.venv/bin/python`。

```sh
python3 deploy/release.py install    # 服务器为空，或已卸载
python3 deploy/release.py update     # 站点正在运行，保留数据库和配置
python3 deploy/release.py reinstall  # 停站并归档旧数据，重新安装空库
```

使用已经填写的本地配置来安装或重装时，加上 `--env ./site.env`。

```sh
python3 deploy/release.py install --env ./site.env
python3 deploy/release.py reinstall --env ./site.env
```

脚本从当前 Git 提交打包，新包放在 `dist/<域名>/`。同一域名和版本已有通过校验的本地包时会直接复用。登录后先检查服务器的活动版本。选错安装或更新模式时，会在上传和请求 `sudo` 前退出。通过检查后，脚本上传到服务器的 `~/incoming/oral-sp/` 下，验包并显示将执行的 `sudo` 命令。你输入 `y` 后，脚本才会执行该命令，服务器的密码提示会出现在同一个终端里。

- `install` 和 `reinstall` 会初始化空 SQLite 库并检查三个入口。传入 `--env` 时直接使用文件中的配置。省略时按终端提示填写 SMTP 和模型配置，或复用已写入服务器的配置。
- `update` 会进入维护窗口，备份 SQLite 和附件，再切换版本。传入 `--env` 时只读取文件顶部的目标服务器和域名，应用使用服务器上的现有配置。
- `reinstall` 会先停站并把旧版本、配置和数据移入私有归档，终端会显示路径。站点在填写配置和安装期间都处于下线状态。

如果重装已完成卸载，但随后安装中断，下一次用 `install` 接着安装。已写入服务器的生产配置会直接复用。

## 3. 验证站点

首次空库部署完成后，在本机运行下面这条命令创建管理员。

```sh
ssh -t oral-sp 'sudo oral-sp-release manage createsuperuser'
```

在公网核对就绪接口，分别登录学生和教师入口，抽查任务发布、一次练习提交和附件查看。

```sh
curl --fail https://wishine.top/oral-sp/api/health/ready/
```

## 单独卸载或打包

将 [卸载脚本](uninstall-production.py) 单独传到生产服务器，在自己的终端先查看计划，再手动执行。

```sh
python3 uninstall-production.py
sudo python3 uninstall-production.py --apply
```

脚本会停用 OralSP 的两个 systemd 服务，让 `/oral-sp/` 返回 `410`，然后把旧版本、SQLite、私有附件、教材和生产配置移入私有归档，终端会显示归档位置。已有的 Nginx 主站、证书和站点配置可继续使用。

执行成功后，在本机用 `python3 deploy/release.py install` 重新安装。只需生成发布包时，使用 `python3 deploy/build-release.py HEAD --host wishine.top`。

## 备份与恢复

独立备份使用同样的短维护窗口，以便数据库和附件来自同一时点。选择没有授课的时段执行，并把快照复制到受控的异机存储。生产配置和教材单独保存，恢复整台机器时会用到。按课期清理确认不再需要的版本和快照，保留近期可用的版本与配套快照。

```sh
sudo oral-sp-release backup
```

迁移或启动失败时，工具会在维护窗口内尝试恢复快照和前一个版本。如果操作被强制中断，或自动恢复中断，维护状态会保留。修复报出的原因后运行：

```sh
sudo oral-sp-release recover
```

已开放访问的版本需要回滚时，使用发布时打印的对应快照。该操作会恢复快照时点的 SQLite 和附件，并启用快照关联的应用版本。快照之后产生的业务数据会从活动库移出，工具会先备份当前数据，便于后续找回。

```sh
sudo oral-sp-release rollback '/var/backups/oral-sp/<snapshot>'
```

## 从旧站迁移

安排一次维护窗口。先停止旧 API 和评语进程，保存旧 systemd 单元、Nginx 片段和环境文件副本。根据旧环境文件确认实际 SQLite、私有附件与教材位置，用 `sqlite3` 的 `.backup` 复制原库到 `/var/lib/oral-sp/production.sqlite3`，校验备份，再复制附件和教材。数据库与附件要允许 `www-data` 读写，原始文件留在旧位置作为首次切换的恢复来源。

已有数据的迁移使用 `oral-sp-release deploy`。先在 `/etc/oral-sp/production.env` 配置原站的密钥、SMTP、模型和新的数据路径，再手动安装包里的 `install-release.py` 到 `/usr/local/sbin/oral-sp-release`，两个 `.service` 文件到 `/etc/systemd/system/`，`nginx/oral-sp-locations.conf` 到 `/etc/nginx/snippets/`。执行 `sudo systemctl daemon-reload`、`sudo systemctl enable oral-sp-api.service`、`sudo nginx -t` 和 `sudo systemctl reload nginx` 后运行发布命令。首次采用新方案时还没有已安装的前一版本。如果切换失败且需要立即恢复旧站，恢复刚保存的旧单元和 Nginx 片段，重载 systemd 和 Nginx 后启动旧服务。

## AI 带教评语

将教材放到 `/var/lib/oral-sp/textbook`，设置 `AI_FEEDBACK_ENABLED=true` 后执行 `sudo systemctl enable oral-sp-ai-feedback.service`。首次发布完成后会自动启动已启用的进程。运行中更改配置时，重启 API 和评语服务使配置生效。

## 接入 GitHub Actions

接入时可以沿用两条独立工作流。构建工作流由版本标签触发，调用 `build-release.py`，把发布包和校验文件附到对应的 GitHub Release。生产发布工作流由人工选择标签触发，下载该标签的两个文件，再走同样的 SSH 上传、校验和 `oral-sp-release deploy` 流程。GitHub Actions 记录发起人和执行日志，服务器工具继续负责维护、备份、迁移和恢复。接入时为工作流配置专用 SSH 身份和已核验的主机密钥，并授权该身份调用指定的发布命令。
