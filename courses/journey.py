from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, render, redirect
from django.urls import reverse
from .resources import available_courses
from .models import ResourceProgress, LessonCompletion
from recommendations.plans import topic_plan
from assessments.publishing import signature

@login_required
def journey(request, pk):
    course=get_object_or_404(available_courses(request.user),pk=pk)
    if request.user.role!="student": return redirect("course_report",pk=pk)
    plan=topic_plan(request.user,course)
    latest=plan.get("attempt")
    diagnostic=course.diagnostic_attempts.filter(student=request.user,stage="diagnostic").last()
    current_diagnostic=diagnostic and diagnostic.comparison_key==signature(course)
    studied=ResourceProgress.objects.filter(student=request.user,resource__course=course,completed_at__isnull=False).exists() or LessonCompletion.objects.filter(student=request.user,lesson__course=course).exists()
    compared=bool(latest and latest.stage=="followup" and any(topic.get("change") is not None for topic in plan["topics"]))
    action="Open my learning plan";url=reverse("dashboard")+"?section=recommended"
    if not diagnostic or (plan["followup_ready"] and not current_diagnostic):
        action="Take diagnostic quiz";url=reverse("diagnostic",args=[pk])
    elif studied and plan["followup_ready"] and not compared:
        action="Take follow-up quiz";url=reverse("diagnostic",args=[pk])+"?stage=followup"
    steps=[("Diagnostic quiz",bool(diagnostic)),("Results and topic analysis",bool(latest)),("Personalized learning plan",bool(latest)),("Study and practice",bool(studied)),("Comparable follow-up",compared),("Updated recommendations",compared)]
    return render(request,"courses/journey.html",{"course":course,"plan":plan,"steps":steps,"next_action":action,"next_url":url})
