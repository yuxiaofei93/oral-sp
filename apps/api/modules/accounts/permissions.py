from django.db.models import Q
from rest_framework.permissions import BasePermission

from .models import RoleCode, User


def teacher_portal_users():
    return User.objects.filter(is_active=True).filter(
        Q(is_superuser=True) | Q(roles__code__in=[RoleCode.TEACHER, RoleCode.ADMINISTRATOR])
    ).distinct()


class HasAnyRole(BasePermission):
    allowed_roles: tuple[str, ...] = ()

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated or not user.is_active:
            return False
        return user.is_superuser or user.roles.filter(code__in=self.allowed_roles).exists()


class IsStudent(HasAnyRole):
    allowed_roles = (RoleCode.STUDENT,)


class IsTeacher(HasAnyRole):
    allowed_roles = (RoleCode.TEACHER,)


class IsAdministrator(HasAnyRole):
    allowed_roles = (RoleCode.ADMINISTRATOR,)


class IsTeacherOrAdministrator(HasAnyRole):
    allowed_roles = (RoleCode.TEACHER, RoleCode.ADMINISTRATOR)

