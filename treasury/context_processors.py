from .models import Organization
from .roles import can_edit_books, can_submit_claims, can_view_books


def roles(request):
    user = request.user
    org = None
    try:
        if Organization.configured():
            org = Organization.get()
    except Exception:
        org = None
    return {
        "can_view_books": can_view_books(user),
        "can_edit_books": can_edit_books(user),
        "can_submit_claims": can_submit_claims(user),
        "organization": org,
    }
