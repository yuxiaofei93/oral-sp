import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from modules.accounts.models import Role, RoleCode, UserRole
from modules.teaching.models import ClassGroup, ClassMembership

TEACHER_PASSWORD = "123456"
STUDENT_PASSWORD = "123456"
TEACHER_COUNT = 1
STUDENTS_PER_CLASS = 3


def account_specs():
    for index in range(1, TEACHER_COUNT + 1):
        yield f"teacher{index}@oral-sp.test", f"测试教师{index}", RoleCode.TEACHER
    for index in range(1, TEACHER_COUNT * STUDENTS_PER_CLASS + 1):
        yield f"student{index}@oral-sp.test", f"测试学生{index}", RoleCode.STUDENT


class Command(BaseCommand):
    help = "手动创建固定教师、学生测试账号及测试班级；重复执行保留已有密码和停用状态。"

    def add_arguments(self, parser):
        parser.add_argument(
            "--with-admin",
            action="store_true",
            help="同时处理测试管理员，初始密码读取 LOCAL_TEST_ADMIN_PASSWORD。",
        )
        actions = parser.add_mutually_exclusive_group()
        actions.add_argument(
            "--reset-passwords",
            action="store_true",
            help="将已有测试账号的密码重置为固定测试密码，不重新启用停用账号。",
        )
        actions.add_argument(
            "--disable",
            action="store_true",
            help="停用已有测试账号，不删除账号、班级或作答记录，也不创建新数据。",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        user_model = get_user_model()
        accounts = {}
        created_count = 0
        changed_count = 0
        specs = list(account_specs())
        passwords = {RoleCode.TEACHER: TEACHER_PASSWORD, RoleCode.STUDENT: STUDENT_PASSWORD}
        if options["with_admin"]:
            specs.append(("admin1@oral-sp.test", "测试管理员1", RoleCode.ADMINISTRATOR))
            passwords[RoleCode.ADMINISTRATOR] = os.getenv("LOCAL_TEST_ADMIN_PASSWORD")
        for email, display_name, role_code in specs:
            user = user_model.objects.filter(email=email).first()
            if user is not None:
                # Reserved addresses must never be used to elevate or reset another role.
                roles = set(user.roles.values_list("code", flat=True))
                if user.is_staff or user.is_superuser or roles != {role_code}:
                    raise CommandError(f"{email} 已存在，但权限与测试账号不符；未修改任何数据。")
            if options["disable"]:
                if user is not None and user.is_active:
                    user.is_active = False
                    user.save(update_fields=["is_active"])
                    changed_count += 1
                continue

            password = passwords[role_code]
            if (user is None or options["reset_passwords"]) and not password:
                raise CommandError("请设置 LOCAL_TEST_ADMIN_PASSWORD。")
            if user is None:
                user = user_model.objects.create_user(
                    email=email,
                    password=password,
                    display_name=display_name,
                    email_verified_at=timezone.now(),
                )
                role, _ = Role.objects.get_or_create(
                    code=role_code, defaults={"name": role_code.label}
                )
                UserRole.objects.create(user=user, role=role)
                created_count += 1
            elif options["reset_passwords"]:
                user.set_password(password)
                user.save(update_fields=["password"])
                changed_count += 1
            accounts[email] = user

        if options["disable"]:
            self.stdout.write(self.style.SUCCESS(f"已停用 {changed_count} 个测试账号；数据保留。"))
            return

        for index in range(1, TEACHER_COUNT + 1):
            teacher = accounts[f"teacher{index}@oral-sp.test"]
            class_group, _ = ClassGroup.objects.get_or_create(
                code=f"ORALSP-TEST-{index:02d}",
                defaults={"name": f"口腔问诊测试班{index}", "created_by": teacher},
            )
            if class_group.created_by_id != teacher.id:
                raise CommandError(
                    f"班级 {class_group.code} 已存在，但所属教师不符；未修改任何数据。"
                )
            first_student = (index - 1) * STUDENTS_PER_CLASS + 1
            for student_index in range(first_student, first_student + STUDENTS_PER_CLASS):
                ClassMembership.objects.get_or_create(
                    class_group=class_group,
                    student=accounts[f"student{student_index}@oral-sp.test"],
                )

        self.stdout.write(
            self.style.SUCCESS(
                f"测试账号初始化完成：新建 {created_count} 个，重置密码 {changed_count} 个。"
            )
        )
        for email, _, role_code in specs:
            state = "正常" if accounts[email].is_active else "已停用"
            self.stdout.write(f"{role_code.label}\t{email}\t{state}")
        self.stdout.write("教师初始密码：" + TEACHER_PASSWORD)
        self.stdout.write("学生初始密码：" + STUDENT_PASSWORD)
        self.stdout.write("已有账号的密码和停用状态默认保留。")
