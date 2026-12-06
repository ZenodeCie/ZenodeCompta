import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from treasury.administration import user_role
from treasury.models import Organization
from treasury.roles import MEMBER, TREASURER


def test_member_cannot_open_administration(client, member):
    client.force_login(member)
    assert client.get(reverse("admin_home")).status_code == 403
    assert client.get(reverse("admin_user_list")).status_code == 403


def test_treasurer_sees_admin_hub(client, treasurer):
    client.force_login(treasurer)
    response = client.get(reverse("admin_home"))
    assert response.status_code == 200
    assert "Utilisateurs".encode() in response.content


def test_update_organization_name(client, treasurer):
    client.force_login(treasurer)
    response = client.post(
        reverse("admin_organization"),
        {"name": "Zenode Association"},
    )
    assert response.status_code == 302
    assert Organization.get().name == "Zenode Association"


def test_create_and_edit_user(client, treasurer):
    client.force_login(treasurer)
    response = client.post(
        reverse("admin_user_create"),
        {
            "username": "claire",
            "first_name": "Claire",
            "last_name": "Dupont",
            "email": "claire@example.org",
            "role": MEMBER,
            "is_active": "on",
            "password1": "MotDePasse123",
            "password2": "MotDePasse123",
        },
    )
    assert response.status_code == 302
    claire = User.objects.get(username="claire")
    assert user_role(claire) == MEMBER
    assert not claire.is_staff

    response = client.post(
        reverse("admin_user_edit", args=[claire.pk]),
        {
            "username": "claire",
            "first_name": "Claire",
            "last_name": "Martin",
            "email": "claire@example.org",
            "role": TREASURER,
            "is_active": "on",
            "password1": "",
            "password2": "",
        },
    )
    assert response.status_code == 302
    claire.refresh_from_db()
    assert claire.last_name == "Martin"
    assert user_role(claire) == TREASURER
    assert claire.is_staff


def test_cannot_deactivate_self(client, treasurer):
    client.force_login(treasurer)
    response = client.post(reverse("admin_user_toggle", args=[treasurer.pk]))
    assert response.status_code == 302
    treasurer.refresh_from_db()
    assert treasurer.is_active


def test_django_admin_moved_off_public_path(client, treasurer):
    client.force_login(treasurer)
    # L'usine Django n'est plus sur /admin/ ; éventuel accès technique sous /_django/
    assert client.get("/admin/").status_code == 404
    assert client.get("/_django/").status_code in (200, 302)
