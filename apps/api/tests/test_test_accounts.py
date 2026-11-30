from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client
from django.urls import reverse

from modules.accounts.models import Role, RoleCode, UserRole
from modules.teaching.models import ClassGroup, ClassMembership

User = get_user_model()


def seed(*args):
    call_command("seed_test_accounts", *args, stdout=StringIO())


@pytest.mark.django_db
def test_test_accounts_can_log_in_with_correct_permissions_and_class_rosters():
    seed()
    cache.clear()
    assert User.objects.count() == 4
    assert ClassGroup.objects.count() == 1
    assert ClassMembership.objects.count() == 3
    assert not User.objects.filter(is_superuser=True).exists()
    assert not User.objects.filter(is_staff=True).exists()
    assert all(user.email_verified_at for user in User.objects.all())
    assert not mail.outbox

    for role, count, password in [
        ("teacher", 1, "123456"),
        ("student", 3, "123456"),
    ]:
        for index in range(1, count + 1):
            client = Client(enforce_csrf_checks=True)
            token = client.get(reverse("auth-csrf")).json()["csrf_token"]
            email = f"{role}{index}@oral-sp.test"
            if role == "teacher":
                endpoint = "auth-teacher-login"
                account_id = User.objects.get(email=email).pk
                credentials = {"account_id": str(account_id), "password": password}
            else:
                endpoint = "auth-student-login"
                credentials = {"email": email, "password": password}
            response = client.post(
                reverse(endpoint),
                credentials,
                content_type="application/json",
                HTTP_X_CSRFTOKEN=token,
            )
            assert response.status_code == 200
            assert response.json()["roles"] == [role]
            classes = client.get(reverse("teacher-class-list"))
            if role == "teacher":
                assert classes.status_code == 200
                assert len(classes.json()) == 1
                assert classes.json()[0]["student_count"] == 3
            else:
                assert classes.status_code == 403
                assert response.json()["class_names"] == [
                    f"口腔问诊测试班{(index - 1) // 3 + 1}"
                ]
                assert client.get("/api/student/assignments/").status_code == 200


@pytest.mark.django_db
def test_repeated_seed_preserves_passwords_account_states_and_class_states():
    seed()
    user = User.objects.get(email="student1@oral-sp.test")
    user.set_password("ChangedPassword!2026")
    user.is_active = False
    user.save()
    ClassGroup.objects.update(is_active=False)
    seed()
    user.refresh_from_db()
    assert user.check_password("ChangedPassword!2026")
    assert not user.is_active
    assert User.objects.count() == 4
    assert ClassGroup.objects.count() == 1
    assert ClassMembership.objects.count() == 3
    assert not ClassGroup.objects.filter(is_active=True).exists()
    seed("--reset-passwords")
    user.refresh_from_db()
    assert user.check_password("123456")
    assert not user.is_active


@pytest.mark.django_db
def test_disable_keeps_records_and_does_not_touch_other_users():
    seed("--disable")
    assert not User.objects.exists()
    assert not ClassGroup.objects.exists()
    seed()
    regular_user = User.objects.create_user(
        email="real@example.com", password="RealPassword!2026", display_name="正式学生"
    )
    client = Client()
    client.force_login(User.objects.get(email="teacher1@oral-sp.test"))
    assert client.get(reverse("auth-me")).status_code == 200
    seed("--disable")
    seed("--disable")
    assert client.get(reverse("auth-me")).status_code == 403
    assert User.objects.filter(is_active=True).get() == regular_user
    assert ClassMembership.objects.count() == 3
    assert ClassGroup.objects.count() == 1
    # Disabled accounts cannot authenticate even with the known password.
    assert not Client().login(email="teacher1@oral-sp.test", password="123456")


@pytest.mark.django_db
def test_conflicting_existing_account_rolls_back_all_changes():
    existing = User.objects.create_superuser(
        email="student3@oral-sp.test", password="ExistingPassword!2026", display_name="已有账号"
    )
    with pytest.raises(CommandError, match="权限与测试账号不符"):
        seed()
    assert User.objects.count() == 1
    assert ClassGroup.objects.count() == 0
    existing.refresh_from_db()
    assert existing.check_password("ExistingPassword!2026")
    assert existing.is_superuser


@pytest.mark.django_db
def test_conflicting_class_owner_rolls_back_account_creation():
    teacher = User.objects.create_user(
        email="real-teacher@example.com", password="ExistingPassword!2026", display_name="教师"
    )
    role = Role.objects.get(code=RoleCode.TEACHER)
    UserRole.objects.create(user=teacher, role=role)
    ClassGroup.objects.create(code="ORALSP-TEST-01", name="已有班级", created_by=teacher)
    with pytest.raises(CommandError, match="所属教师不符"):
        seed()
    assert User.objects.count() == 1
    assert ClassGroup.objects.count() == 1
    assert ClassMembership.objects.count() == 0
