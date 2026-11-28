import uuid

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from modules.accounts.models import Role, RoleCode

User = get_user_model()
PASSWORD = "123456"


@pytest.fixture(autouse=True)
def reset_throttle_cache():
    cache.clear()


def make_account(name, role=None, active=True, superuser=False):
    user = User.objects.create_user(
        email=f"{name}@example.com", password=PASSWORD, display_name=name,
        is_active=active, is_superuser=superuser,
    )
    if role:
        user.roles.add(Role.objects.get(code=role))
    return user


def teacher_login(client, account_id, password=PASSWORD):
    token = client.get(reverse("auth-csrf")).json()["csrf_token"]
    return client.post(
        reverse("auth-teacher-login"),
        {"account_id": str(account_id), "password": password},
        content_type="application/json", HTTP_X_CSRFTOKEN=token,
    )


@pytest.mark.django_db
def test_teacher_choices_only_expose_names_and_ids_of_enabled_authorized_accounts():
    teacher = make_account("teacher", RoleCode.TEACHER)
    teacher.roles.add(Role.objects.get(code=RoleCode.ADMINISTRATOR))
    administrator = make_account("administrator", RoleCode.ADMINISTRATOR)
    superuser = make_account("superuser", superuser=True)
    make_account("student", RoleCode.STUDENT)
    make_account("unassigned")
    staff = make_account("staff")
    staff.is_staff = True
    staff.save()
    make_account("disabled", RoleCode.TEACHER, active=False)
    response = Client().get(reverse("auth-teacher-accounts"))
    assert response.status_code == 200
    assert response["Cache-Control"] == "no-store"
    assert response.json() == [
        {"id": str(user.id), "display_name": user.display_name}
        for user in [administrator, superuser, teacher]
    ]


@pytest.mark.django_db
@pytest.mark.parametrize("role", [RoleCode.TEACHER, RoleCode.ADMINISTRATOR, "superuser"])
def test_selected_authorized_account_requires_password_and_csrf(role):
    user = make_account(
        "authorized", None if role == "superuser" else role, superuser=role == "superuser"
    )
    client = Client(enforce_csrf_checks=True)
    payload = {"account_id": str(user.id), "password": PASSWORD}
    assert client.post(
        reverse("auth-teacher-login"), payload, content_type="application/json"
    ).status_code == 403
    wrong = teacher_login(client, user.id, "wrong-password")
    assert wrong.status_code == 400
    assert client.get(reverse("auth-me")).status_code == 403
    response = teacher_login(client, user.id)
    assert response.status_code == 200
    assert response.json()["id"] == str(user.id)
    assert client.get(reverse("teacher-class-list")).status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("kind", ["student", "unassigned", "disabled", "unknown"])
def test_forged_or_stale_selection_cannot_log_in(kind):
    if kind == "unknown":
        account_id = uuid.uuid4()
    else:
        role = RoleCode.STUDENT if kind == "student" else RoleCode.TEACHER
        user = make_account(kind, None if kind == "unassigned" else role, active=kind != "disabled")
        account_id = user.id
    client = Client(enforce_csrf_checks=True)
    response = teacher_login(client, account_id)
    assert response.status_code == 400
    assert response.json() == {"detail": "账号不可用或密码错误。"}
    assert client.get(reverse("auth-me")).status_code == 403


@pytest.mark.django_db
def test_revoking_teacher_access_invalidates_choices_and_protects_existing_sessions():
    user = make_account("revoked", RoleCode.TEACHER)
    client = Client(enforce_csrf_checks=True)
    assert teacher_login(client, user.id).status_code == 200
    user.roles.clear()
    assert Client().get(reverse("auth-teacher-accounts")).json() == []
    assert client.get(reverse("teacher-class-list")).status_code == 403
    assert teacher_login(Client(enforce_csrf_checks=True), user.id).status_code == 400
