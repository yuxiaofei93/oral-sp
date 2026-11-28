# 邮箱认证与本地验证码测试

## 本地开发

默认邮件后端是 `django.core.mail.backends.console.EmailBackend`。保持 `.env` 中以下配置即可：

```dotenv
EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend
DEFAULT_FROM_EMAIL=口腔问诊训练系统 <no-reply@example.com>
```

启动后端后，在学生注册页或找回密码页点击“获取验证码”。API 终端会打印邮件主题、收件人和正文，正文中的六位数字就是验证码；本地模式不会真的连接收件邮箱。

## 部署 SMTP

拿到邮件服务信息后，在服务器 `.env` 中填写：

```dotenv
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.example.com
EMAIL_PORT=587
EMAIL_HOST_USER=你的SMTP账号
EMAIL_HOST_PASSWORD=你的SMTP密码或授权码
EMAIL_USE_TLS=true
EMAIL_USE_SSL=false
EMAIL_TIMEOUT_SECONDS=10
DEFAULT_FROM_EMAIL=口腔问诊训练系统 <no-reply@你的域名>
```

端口 587 通常使用 TLS，端口 465 通常使用 SSL；`EMAIL_USE_TLS` 和 `EMAIL_USE_SSL` 不能同时设为 `true`。配置后重启 API 服务。已部署的环境若仍使用旧系统名称，请同步把 `.env.production` 中 `DEFAULT_FROM_EMAIL` 的显示名改为“口腔问诊训练系统”，保留原发件邮箱地址。

## 接口与安全边界

- `POST /api/auth/verification-codes/registration/`：发送注册验证码。
- `POST /api/auth/register/`：校验验证码并创建学生账号、角色及班级关系。
- `POST /api/auth/verification-codes/password-reset/`：发送重置密码验证码；无论账号是否存在都返回统一文案。
- `POST /api/auth/password-reset/`：校验验证码并设置新密码。

所有写接口需要 CSRF Token。验证码有效期为 10 分钟，同一邮箱 60 秒内不能重复获取，最多允许 5 次错误尝试。验证码明文只通过邮件后端发送，数据库仅保存不可直接还原的摘要。


## 教师端账号下拉选择

教师登录页使用“登录账号”下拉框和密码；学生端继续使用邮箱和密码。
下拉框只展示已启用且拥有教师或管理员角色的账号，以及已启用的超级管理员，公开信息仅包含姓名和账号 ID，不返回邮箱或其他个人资料。
这里的名单就是现有账号的角色授权名单，不需要另行维护前端配置；学生自助注册不会获得教师角色。

- `GET /oral-sp/api/auth/teacher-accounts/`：获取可选择的教师端账号。
- `POST /oral-sp/api/auth/teacher-login/`：提交 `account_id` 和 `password`，需要 CSRF Token。
- 服务端重新检查账号是否启用、是否仍有教师端角色，再验证密码；修改页面或伪造 ID 不能绕过校验。
- 停用账号或撤销其所有教师端角色后，账号会从列表消失；已有会话也无法继续访问教师接口。
- 管理员通过已有 Django 用户/角色管理维护名单；普通 `is_staff` 标记不会自动获得本系统教师端权限。
- 账号列表加载失败时可重新加载；名单为空时禁止提交并提示联系管理员。

现有统一邮箱登录接口保留兼容，但不会赋予任何教师权限；教师接口始终检查角色。找回密码仍通过手动填写邮箱和邮件验证码完成。

固定测试账号初始化后，下拉框显示“测试教师1”，初始密码为 `123456`；已有的管理员也会出现在名单中。无需数据库迁移或重新创建已有账号，更新前后端并重启 API 即可生效。
