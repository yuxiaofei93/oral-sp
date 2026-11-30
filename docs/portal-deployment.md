# 同域名子目录部署与独立页面

- 教师端：https://wishine.top/oral-sp/teacher/
- 学生端：https://wishine.top/oral-sp/student/
- 对外 API：`/oral-sp/api/`，Nginx 转发到 Django 的 `/api/`。

保留 React 实现业务，各功能使用独立 URL，可以直接访问、收藏、刷新、前进和后退。

| 页面 | 路径 |
| --- | --- |
| 教师登录 / 找回密码 | `/oral-sp/teacher/login`、`forgot-password` |
| 病例库 / 编辑病例 | `/oral-sp/teacher/cases`、`cases/:caseId/edit` |
| 问诊任务 / 发布任务 | `/oral-sp/teacher/assignments`、`assignments/new` |
| 任务答卷 / 学生答卷 | `/oral-sp/teacher/assignments/:assignmentId/responses`、`responses/:sessionId` |
| 学生列表 / 学生详情（管理员） | `/oral-sp/teacher/students`、`students/:studentId` |
| 班级 / 系统设置 | `/oral-sp/teacher/classes`、`settings` |
| 学生登录 / 注册 / 找回密码 | `/oral-sp/student/login`、`register`、`forgot-password` |
| 学生任务 / 问诊和记录 | `/oral-sp/student/assignments`、`sessions/:sessionId` |

登录后会保留原先访问的业务地址。页面权限仍由 Django API 校验。

## 本地运行

```bash
npm --prefix apps/web ci
npm --prefix apps/web run dev:student
npm --prefix apps/web run dev:teacher
```

访问 `http://localhost:5173/oral-sp/student/` 和 `http://localhost:5174/oral-sp/teacher/`。
两个开发服务把 `/oral-sp/api/` 代理并重写为 `http://localhost:8000/api/`。
Cookie 不区分端口，学生与教师同时测试请使用不同浏览器或无痕窗口。

## 构建

```bash
./deploy/build-frontends.sh
```

产物仍为 `apps/web/dist/student/` 和 `apps/web/dist/teacher/`。Vite 的 `base` 分别为 `/oral-sp/student/` 和 `/oral-sp/teacher/`，因此深层页面刷新时资源仍从正确目录加载。
`VITE_STUDENT_ORIGIN`、`VITE_TEACHER_ORIGIN` 兼容原有变量名，但现在填写包含子目录的完整入口 URL。脚本默认已设为上面的新地址。

## 从旧子域名迁移

1. 更新代码并构建两个前端。
2. 在 `.env.production` 设置：

```dotenv
DJANGO_ALLOWED_HOSTS=wishine.top,127.0.0.1
DJANGO_CSRF_TRUSTED_ORIGINS=https://wishine.top
DJANGO_SECURE_COOKIES=true
```

3. 将路径片段安装到 Nginx：

```bash
sudo install -d -m 755 /etc/nginx/snippets
sudo install -m 644 deploy/nginx/oral-sp-locations.conf /etc/nginx/snippets/oral-sp-locations.conf
```

4. 在**已有 `wishine.top` 的 HTTPS `server` 块中**加入：

```nginx
include /etc/nginx/snippets/oral-sp-locations.conf;
```

保留主站的证书、`root` 和 `location /`。不要为同一个 `wishine.top:443` 重复创建站点。片段仅接管 `/oral-sp`，不会占用主站 `/api/`。
仓库中的 `oral-sp.conf` 和 `oral-sp-http.conf` 是尚未配置主站时的独立示例；已有主站时只安装路径片段。

5. 重启 API，检查并重载 Nginx：

```bash
sudo systemctl restart oral-sp-api
sudo nginx -t
sudo systemctl reload nginx
curl --fail https://wishine.top/oral-sp/api/health/ready/
curl --head https://wishine.top/oral-sp/teacher/cases
curl --head https://wishine.top/oral-sp/student/assignments
```

6. 浏览器分别登录两端，检查刷新、前进后退、病例编辑、任务发布、问诊记录和附件查看。未知静态资源应返回 404，不应返回 HTML。

本次更改使用专属 Cookie 名 `oral_sp_sessionid`、`oral_sp_csrftoken`，作用路径限定为 `/oral-sp/`，避免与主站其他 Django 应用冲突。迁移后需要重新登录，两端共享同一登录会话。
现有 API 返回的私有媒体链接继续使用其原有相对 API 地址，前端会在展示时转换为新 API 前缀。

旧域名可在原有 HTTPS server 中保留证书并分别加入固定跳转：

```nginx
# 原 manage.wishine.top server：
return 301 https://wishine.top/oral-sp/teacher/;
# 原 wenzhen.wishine.top server：
return 301 https://wishine.top/oral-sp/student/;
```

旧版所有页面均为根 URL，因此迁移跳转回各端入口。旧域名 API 不必继续开放。
自动更新脚本不会安装 Nginx 配置，本次迁移必须完成上述一次性配置；后续再使用 `./deploy/update-production.sh`。
