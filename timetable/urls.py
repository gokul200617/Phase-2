from django.urls import path

from . import views_admin as a
from . import views_common as c
from . import views_teacher as t

urlpatterns = [
    path("", c.home, name="home"),
    # administrator workflow
    path("manage/", a.dashboard, name="admin_dashboard"),
    path("manage/s/<int:semester_id>/", a.semester_overview, name="admin_semester"),
    path("manage/s/<int:semester_id>/submissions/<int:submission_id>/", a.submission_review, name="admin_review"),
    path("manage/s/<int:semester_id>/preflight/", a.preflight, name="admin_preflight"),
    path("manage/s/<int:semester_id>/generate/", a.generate, name="admin_generate"),
    path("manage/s/<int:semester_id>/audit/", a.audit_log, name="admin_audit"),
    path("manage/run/<int:run_id>/", a.run_detail, name="admin_run"),
    path("manage/run/<int:run_id>/publish/", a.publish, name="admin_publish"),
    path("manage/run/<int:run_id>/workload/", a.workload, name="admin_workload"),
    # teacher
    path("teacher/", t.dashboard, name="teacher_dashboard"),
    path("teacher/s/<int:semester_id>/submission/", t.submission, name="teacher_submission"),
    path("teacher/s/<int:semester_id>/timetable/", t.my_timetable, name="teacher_timetable"),
    # shared timetable views + JSON API
    path("timetable/<int:semester_id>/", c.timetable_index, name="tt_index"),
    path("timetable/<int:semester_id>/<str:kind>/<int:key>/", c.timetable_view, name="tt_view"),
    path("api/s/<int:semester_id>/sessions.json", c.api_sessions, name="api_sessions"),
]
