"""One course entry point for the assessment and adaptive study cycle."""
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render, redirect
from django.urls import reverse
from .resources import available_courses
from .models import ResourceProgress, LessonCompletion
from recommendations.plans import topic_plan
from assessments.publishing import comparison_signature


@login_required
def journey(request, pk):
    course = get_object_or_404(available_courses(request.user), pk=pk)
    if request.user.role != "student":
        return redirect("course_report", pk=pk)
    plan = topic_plan(request.user, course)
    latest = plan.get("attempt")
    diagnostic = course.diagnostic_attempts.filter(student=request.user, stage="diagnostic").last()
    current_diagnostic = bool(diagnostic and diagnostic.comparison_key == comparison_signature(course))
    studied = False
    if diagnostic:
        studied = ResourceProgress.objects.filter(
            student=request.user, resource__course=course,
            completed_at__gte=diagnostic.submitted_at,
        ).exists() or LessonCompletion.objects.filter(
            student=request.user, lesson__course=course,
            completed_at__gte=diagnostic.submitted_at,
        ).exists()
    compared = bool(current_diagnostic and latest and latest.stage == "followup" and any(
        topic.get("change") is not None for topic in plan["topics"]))
    action = "Open my learning plan"
    url = reverse("dashboard") + "?section=recommended#plan-" + str(pk)
    if not current_diagnostic:
        action = "Take diagnostic quiz"
        url = reverse("diagnostic", args=[pk])
    elif studied and plan["followup_ready"] and not compared:
        action = "Take follow-up quiz"
        url = reverse("diagnostic", args=[pk]) + "?stage=followup"
    steps = [
        ("Diagnostic quiz", current_diagnostic),
        ("Assessment results", current_diagnostic),
        ("Performance analysis / AI component", current_diagnostic),
        ("Identification of learning needs", current_diagnostic),
        ("Personalized recommendations", current_diagnostic),
        ("Study and practice", current_diagnostic and studied),
        ("Follow-up assessment", compared),
        ("Performance comparison", compared),
        ("Updated learning plan", compared),
    ]
    return render(request, "courses/journey.html", {
        "course": course, "plan": plan, "steps": steps,
        "next_action": action, "next_url": url,
    })
