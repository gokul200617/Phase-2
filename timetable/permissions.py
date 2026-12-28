"""Server-side role checks. Every view uses one of these decorators; templates only hide links."""
from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied

from .models import Faculty


def is_admin(user):
    return bool(user.is_authenticated and user.is_active and user.is_staff)


def faculty_of(user):
    if not user.is_authenticated:
        return None
    try:
        return Faculty.objects.get(user=user, active=True)
    except Faculty.DoesNotExist:
        return None


def _login_needed(request):
    return redirect_to_login(request.get_full_path())


def admin_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return _login_needed(request)
        if not is_admin(request.user):
            raise PermissionDenied("Administrator role required")
        return view(request, *args, **kwargs)

    return wrapper


def teacher_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return _login_needed(request)
        fac = faculty_of(request.user)
        if fac is None:
            raise PermissionDenied("Teacher account linked to an official faculty ID required")
        request.faculty = fac
        return view(request, *args, **kwargs)

    return wrapper


def signed_in_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return _login_needed(request)
        if not is_admin(request.user) and faculty_of(request.user) is None:
            raise PermissionDenied("No role assigned to this account")
        return view(request, *args, **kwargs)

    return wrapper
