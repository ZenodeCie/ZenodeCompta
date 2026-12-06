from functools import wraps

from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.core.exceptions import PermissionDenied

TREASURER = "treasurer"
MEMBER = "member"
VIEWER = "viewer"


def user_roles(user):
    if not hasattr(user, "_zenode_roles"):
        user._zenode_roles = set(user.groups.values_list("name", flat=True))
    return user._zenode_roles


def has_role(user, *roles):
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return bool(user_roles(user) & set(roles))


def can_view_books(user):
    return has_role(user, TREASURER, VIEWER)


def can_edit_books(user):
    return has_role(user, TREASURER)


def can_submit_claims(user):
    return has_role(user, TREASURER, MEMBER)


def require(check):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(request, *args, **kwargs):
            if not check(request.user):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


class BooksReadMixin(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        return can_view_books(self.request.user)


class BooksWriteMixin(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        return can_edit_books(self.request.user)
