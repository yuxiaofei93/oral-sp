# OralSP 生产发布

发布机负责构建双端静态文件。服务器使用 Nginx、Gunicorn、systemd 和 SQLite3，每个 Git 提交有独立的应用目录与 Python 虚拟环境。

| 路径 | 用途 |
| --- | --- |
| `/opt/oral-sp/releases/<commit>` | 已安装的应用版本和依赖 |
| `/opt/oral-sp/current` | Nginx 和 systemd 使用的活动版本 |
| `/etc/oral-sp/production.env` | 生产配置和凭据 |
| `/var/lib/oral-sp` | SQLite、私有附件和教材 |
| `/var/backups/oral-sp` | SQLite 和私有附件快照，由 root 管理 |

## 构建发布包

在有 Python 3.12–3.14、Git、Node.js 和 npm 的开发机或 CI 上构建。参数可以是 Git 标签、提交哈希或分支，默认使用 `HEAD`。发布版本请优先使用已推送的标签或提交哈希，便于追溯。同一个提交和目标站点的包构建一次，在发布和重试时复用。

```sh
python3 deploy/build-release.py HEAD --host wishine.top
```

将 `dist/oral-sp-<commit>.tar.gz` 和同名 `.sha256` 一起上传到服务器。SHA-256 用于校验文件完整性。运维工具以 root 安装依赖和管理 systemd，请通过可信来源传输发布包及校验文件。

## 通过 SSH 上传

在本机的 `~/.ssh/config` 配置服务器别名 `oral-sp`，`HostName` 和 `User` 填实际的 SSH 地址和登录用户。

```sshconfig
Host oral-sp
    HostName SERVER_SSH_ADDRESS
    User DEPLOY_USER
```

从仓库根目录运行下面的命令。`ref` 填构建时使用的同一个提交或标签。服务器以完整提交号归档上传，每次传输使用独立目录，重传也有自己的目录。两个文件到齐并通过校验后，终端输出服务器上的包路径。

```sh
(
    set -eu
    ref=HEAD
    revision=$(git rev-parse --verify "${ref}^{commit}")
    package="oral-sp-$revision.tar.gz"
    test -f "dist/$package"
    test -f "dist/$package.sha256"

    inbox="incoming/oral-sp/$revision"
    upload_dir=$(ssh oral-sp "umask 077; mkdir -p '$inbox' && mktemp -d '$inbox/upload.XXXXXXXX'")
    scp "dist/$package" "dist/$package.sha256" "oral-sp:$upload_dir/"
    ssh oral-sp "cd '$upload_dir' && sha256sum -c '$package.sha256' && printf '%s\n' '$upload_dir/$package'"
)
```

把最后一行的路径留到发布窗口。首次安装按[首次配置服务器](#首次配置服务器)操作。已完成首次安装时，在本机执行以下命令，将路径替换为上传输出。

```sh
package_path='PASTE_UPLOADED_PACKAGE_PATH'
ssh -t oral-sp "sudo oral-sp-release deploy '$package_path'"
```

## 首次配置服务器

以 Debian 为例，准备 Python 3.12–3.14、`python3-venv`、`curl`、Nginx、systemd 和 `www-data` 用户。服务器安装 Python 依赖时需要访问配置的 pip 软件源。

在目标域名的 HTTPS `server` 块加入 `include /etc/nginx/snippets/oral-sp-locations.conf;`。服务器需要在本机 `127.0.0.1:443` 接收该域名的请求。引导脚本会安装片段并验证 Nginx 配置，再重载服务。

登录服务器，进入上一步输出的包所在目录，填写发布包的实际文件名，验证并解出引导脚本。

```sh
package='oral-sp-<commit>.tar.gz'
bootstrap=$(mktemp -d)
sha256sum -c "$package.sha256" && tar -xzf "$package" -C "$bootstrap" deploy
```

首次空库部署可以直接在终端逐项填写配置。

```sh
sudo python3 "$bootstrap/deploy/install-release.py" bootstrap "$package"
```

脚本从发布包读取域名和版本，依次询问 SMTP 地址、加密方式、端口、账号、密码、发件地址和患者模型。选择真实模型时会继续询问 API 地址、模型名称和 API Key。SMTP 密码和 API Key 都是普通输入，会在终端回显。确认页显示目标站点和将执行的操作，输入 `y` 后开始安装。

也可以通过 `--env ./site.env` 指定已有配置文件，适用于非交互式发布。源文件中的引号和多行值会保留。

引导命令会校验发布包并准备 Python 依赖，创建共享目录，写入权限为 `600` 的 `/etc/oral-sp/production.env`，安装 Nginx 片段和 systemd 单元，再初始化空 SQLite 库，启动 API 并检查三个入口。新配置末尾的生成段负责新的 `DJANGO_SECRET_KEY`、生产模式、数据目录和默认关闭 AI 评语。日后调整这些值时请编辑生成段。

此命令要求当前没有活动版本，且目标 SQLite 和私有附件目录为空。处理首次安装失败后，可以省略 `--env` 重试并复用已生成的生产配置。首次安装成功后使用 `oral-sp-release deploy` 更新。

## 发布与验收

```sh
sudo oral-sp-release deploy "$package"
```

脚本先验包、安装该版本的依赖并检查 Django 配置。进入维护窗口后，Nginx 对学生端、教师端和 API 返回 `503`。脚本停 API 和评语进程，对 SQLite 做一致性备份并校验，同步保存私有附件，然后执行迁移、切换活动版本和启动服务。API 就绪检查通过后恢复访问。正常重复提交同一个活动版本会直接返回。

首次空库部署完成后创建管理员。

```sh
sudo oral-sp-release manage createsuperuser
```

在公网核对就绪接口，分别登录学生和教师入口，抽查任务发布、一次练习提交和附件查看。

```sh
curl --fail https://wishine.top/oral-sp/api/health/ready/
```

## 卸载后重新安装

将 [卸载脚本](uninstall-production.py) 单独传到生产服务器，在自己的终端先查看计划，再手动执行。

```sh
python3 uninstall-production.py
sudo python3 uninstall-production.py --apply
```

脚本会停用 OralSP 的两个 systemd 服务，让 `/oral-sp/` 返回 `410`，然后把旧版本、SQLite、私有附件、教材和生产配置移入私有归档，终端会显示归档位置。已有的 Nginx 主站、证书和站点配置可继续使用。

执行成功后，使用包含交互式安装功能的新版发布包，按[首次配置服务器](#首次配置服务器)再次执行 `bootstrap`。活动版本、数据目录和环境文件的原路径已腾出，省略 `--env` 即可逐项填写并初始化空库。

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
