# 固定测试账号

开发测试阶段可手动创建 1 个教师、3 个学生和 1 个测试班级。教师在教师端下拉框选择“测试教师1”并输入密码；学生使用邮箱和密码登录，均不需要收取验证码，不具备管理员权限。`oral-sp.test` 仅作为测试登录标识，不是真实收信邮箱。

## 服务器初始化

更新服务器代码、安装现有迁移后，在项目根目录执行：

```bash
cd /home/nick/oral-sp
sudo -u www-data ./deploy/manage-production.sh seed_test_accounts
```

此命令直接写入 `.env.production` 指向的数据库，不需要重启 API 或修改前端。不会自动创建或发布病例、问诊任务；教师需先创建病例并发布任务，学生才会看到任务。

| 角色 | 登录邮箱 | 初始密码 | 测试班级 |
| --- | --- | --- | --- |
| 教师 | `teacher1@oral-sp.test` | `123456` | 口腔问诊测试班1 |
| 学生 | `student1@oral-sp.test` | `123456` | 口腔问诊测试班1 |
| 学生 | `student2@oral-sp.test` | `123456` | 口腔问诊测试班1 |
| 学生 | `student3@oral-sp.test` | `123456` | 口腔问诊测试班1 |

教师入口：https://wishine.top/oral-sp/teacher/

学生入口：https://wishine.top/oral-sp/student/

教师管理该测试班级；学生只具有学生权限。两端共享登录会话，同时测试不同身份请使用不同浏览器或无痕窗口。

## 重复执行与维护

重复执行会补齐缺少的账号、测试班级及班级成员关系，保留已有密码、账号停用状态和班级冻结状态，不删除原有数据。如果同名测试账号的权限或同编码测试班级的所属教师不符，会报错并回滚本次全部修改。

将测试账号密码恢复为上表初始值：

```bash
sudo -u www-data ./deploy/manage-production.sh seed_test_accounts --reset-passwords
```

该选项不会重新启用已停用账号；单个账号也可以通过 Django 的 `changepassword 邮箱` 命令修改密码。

正式开放前，停用固定测试账号并保留其班级、作答等记录：

```bash
sudo -u www-data ./deploy/manage-production.sh seed_test_accounts --disable
```

停用后无法继续登录，已有登录会话也不能继续通过身份校验。停用命令不会创建缺失的账号或班级，也不会修改其他账号。

## 本地开发

加载本地环境变量并完成 `migrate` 后执行：

```bash
.venv/bin/python apps/api/manage.py seed_test_accounts
```

账号初始化不包含在数据库迁移、服务启动或部署更新脚本里，只有手动执行上述命令才会创建。
