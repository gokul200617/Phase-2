from django.urls import reverse

from .models import Semester
from .permissions import faculty_of, is_admin


def _item(request, title, url, icon, prefixes=None, exact=False):
    path = request.path
    if exact:
        active = path == url
    else:
        active = any(path.startswith(p) for p in (prefixes or [url]))
    return {"title": title, "url": url, "icon": icon, "active": active}


def role(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"is_admin_role": False, "current_faculty": None, "nav_items": []}
    admin = is_admin(user)
    fac = faculty_of(user)
    sem = Semester.objects.order_by("-id").first()
    nav = []
    if admin:
        nav.append({"section": "Overview"})
        nav.append(_item(request, "Dashboard", reverse("admin_dashboard"), "home", exact=True))
        if sem:
            nav.append(_item(request, "Semester workspace", reverse("admin_semester", args=[sem.id]), "layers",
                             [reverse("admin_semester", args=[sem.id]).rstrip("/") + "/$"]))
            nav[-1]["active"] = request.path == reverse("admin_semester", args=[sem.id]) or "/submissions/" in request.path
            nav.append(_item(request, "Preflight checks", reverse("admin_preflight", args=[sem.id]), "check"))
            nav.append(_item(request, "Generation runs", reverse("admin_semester", args=[sem.id]) + "#runs", "cpu", ["/manage/run/"]))
            nav.append(_item(request, "Timetables", reverse("tt_index", args=[sem.id]), "calendar", ["/timetable/"]))
            nav.append(_item(request, "Audit history", reverse("admin_audit", args=[sem.id]), "history"))
        nav.append({"section": "Setup"})
        nav.append(_item(request, "Curriculum", "/setup/timetable/curriculumrequirement/", "book"))
        nav.append(_item(request, "Faculty", "/setup/timetable/faculty/", "users"))
        nav.append(_item(request, "Workload policies", "/setup/timetable/workloadpolicy/", "gauge"))
        nav.append(_item(request, "Rooms & labs", "/setup/timetable/room/", "door"))
        nav.append(_item(request, "All master data", "/setup/", "settings", exact=True))
    if fac:
        nav.append({"section": "Teaching" if admin else "My portal"})
        nav.append(_item(request, "My dashboard", reverse("teacher_dashboard"), "home", exact=True))
        if sem:
            nav.append(_item(request, "My submission", reverse("teacher_submission", args=[sem.id]), "file"))
            nav.append(_item(request, "My timetable", reverse("teacher_timetable", args=[sem.id]), "calendar"))
            if not admin:
                nav.append(_item(request, "Class & room timetables", reverse("tt_index", args=[sem.id]), "grid", ["/timetable/"]))
    display = user.get_full_name() or user.username
    initials = "".join(p[0] for p in display.split()[:2]).upper() or user.username[:2].upper()
    return {
        "is_admin_role": admin, "current_faculty": fac, "nav_items": nav, "nav_semester": sem,
        "display_name": display, "initials": initials,
        "role_label": "Administrator" if admin else ("Teacher" if fac else "No role"),
    }
