import hashlib
import json
from uuid import uuid4
from django.core import signing
from django.http import Http404
from django.db import transaction

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from accounts.models import User
from courses.models import Course

from recommendations.services import diagnostic_reviews

from .models import DiagnosticAttempt, DiagnosticQuestion
from .publishing import approved, coverage, signature, quiz_questions, comparison_signature
from recommendations.plans import topic_plan


class QuestionForm(forms.ModelForm):
    class Meta:
        model = DiagnosticQuestion
        fields = ("status", "stage", "topic", "prompt", "option_a", "option_b", "option_c", "correct", "explanation", "practice", "review_lesson")


@login_required
@require_http_methods(["GET", "POST"])
def diagnostic(request, pk):
    student = request.user
    if student.role != User.Role.STUDENT:
        raise PermissionDenied
    course = get_object_or_404(Course, pk=pk, enrollments__student=student, enrollments__withdrawn_at__isnull=True, archived_at__isnull=True)
    stage = request.GET.get("stage", "diagnostic")
    if stage not in {"diagnostic", "followup"}:
        raise Http404
    questions = quiz_questions(course, stage)
    payload = [
        (q.pk, q.topic, q.prompt, q.option_a, q.option_b, q.option_c, q.correct)
        for q in questions
    ]
    version = hashlib.sha256(json.dumps(payload).encode("utf-8")).hexdigest()
    form = forms.Form(request.POST if request.method == "POST" else None, initial={"quiz_version": version, "attempt_token": signing.dumps({"student": student.pk, "course": course.pk, "stage": stage, "version": version, "nonce": uuid4().hex}, salt="quiz-submission")})
    form.fields["quiz_version"] = forms.CharField(widget=forms.HiddenInput)
    form.fields["attempt_token"] = forms.CharField(required=False, widget=forms.HiddenInput)
    for question in questions:
        form.fields[str(question.pk)] = forms.ChoiceField(
            label=question.prompt,
            choices=(("A", question.option_a), ("B", question.option_b), ("C", question.option_c)),
            widget=forms.RadioSelect,
        )

    if stage == "followup" and not course.diagnostic_attempts.filter(student=student, stage="diagnostic").exists():
        messages.info(request, "Take the diagnostic quiz before the follow-up.")
        return redirect("diagnostic", pk=course.pk)
    if stage == "followup" and not approved(course):
        messages.info(request, "Follow-up quiz is awaiting lecturer review.")
        return redirect("learning_path", pk=course.pk)

    if stage == "followup" and not course.diagnostic_attempts.filter(student=student,stage="diagnostic",comparison_key=comparison_signature(course)).exists():
        messages.info(request, "The quiz bank changed. Take the current diagnostic before its follow-up.")
        return redirect("diagnostic", pk=course.pk)
    if questions and request.method == "POST" and request.POST.get("quiz_version") != version:
        messages.error(request, "The quiz changed. Please try the updated questions.")
        from django.urls import reverse
        return redirect(reverse("diagnostic", args=[course.pk]) + "?stage=" + stage)

    if questions and form.is_bound and not form.errors:
        submission_key = None
        token = form.cleaned_data.get("attempt_token")
        if token:
            try:
                claim = signing.loads(token, salt="quiz-submission", max_age=7200)
                if any(claim.get(key) != value for key, value in {"student":student.pk,"course":course.pk,"stage":stage,"version":version}.items()):
                    raise signing.BadSignature
                submission_key = hashlib.sha256(token.encode()).hexdigest()
            except signing.BadSignature:
                form.add_error(None, "This quiz session expired or changed. Reload the quiz before submitting.")
        if form.errors:
            return render(request, "assessments/diagnostic.html", {"course":course,"form":form,"has_questions":True,"stage":stage})
        results = {}
        feedback = []
        for question in questions:
            topic = results.setdefault(question.topic, {"correct": 0, "total": 0})
            topic["total"] += 1
            correct = form.cleaned_data[str(question.pk)] == question.correct
            topic["correct"] += int(correct)
            if not correct:
                feedback.append({
                    "prompt": question.prompt,
                    "explanation": question.explanation,
                    "practice": question.practice,
                    "lesson_id": question.review_lesson_id,
                })
        first_coverage, followup_coverage = coverage(course)
        comparison_identity = comparison_signature(course) if first_coverage and first_coverage == followup_coverage else ""
        attempt_data = dict(
            course=course, student=student, results=results, quiz_version=version,
            stage=stage, comparison_key=(
                comparison_identity
            ), question_feedback=feedback,
            question_snapshot=[
                {"topic": q.topic, "prompt": q.prompt, "selected": form.cleaned_data[str(q.pk)],
                 "correct": q.correct, "options": [q.option_a, q.option_b, q.option_c]}
                for q in questions
            ],
        )
        if submission_key:
            with transaction.atomic():
                saved, _ = DiagnosticAttempt.objects.get_or_create(submission_key=submission_key, defaults=attempt_data)
        else:
            saved = DiagnosticAttempt.objects.create(**attempt_data)
        from django.urls import reverse
        return redirect(reverse("diagnostic", args=[course.pk]) + "?stage=" + stage + "&result=" + str(saved.pk))

    attempts = list(course.diagnostic_attempts.filter(student=student).order_by("-pk")[:10])
    latest = next((attempt for attempt in attempts if attempt.stage == stage), None)
    show_result = False
    if request.GET.get("result"):
        if not request.GET["result"].isdecimal() or len(request.GET["result"]) > 18:
            raise Http404
        latest = get_object_or_404(course.diagnostic_attempts, pk=request.GET["result"], student=student, stage=stage)
        show_result = True
    review_lessons = diagnostic_reviews(student, course=course)
    visible_lessons = set(course.lessons.filter(status="published").values_list("pk", flat=True))
    safe_feedback = [{**item, "lesson_id": item.get("lesson_id") if item.get("lesson_id") in visible_lessons else None} for item in (latest.question_feedback if latest else [])]
    return render(request, "assessments/diagnostic.html", {
        "course": course, "form": form, "latest": latest, "has_questions": bool(questions),
        "safe_feedback": safe_feedback, "show_result": show_result, "attempts": attempts, "review_lessons": review_lessons, "stage": stage,
        "plan": topic_plan(student, course, through=latest.pk) if latest else topic_plan(student, course),
        "has_followup": approved(course), "quiz_question_count": len(questions),
    })


@login_required
@require_http_methods(["GET", "POST"])
def add_diagnostic_question(request, pk):
    if request.user.role != User.Role.LECTURER:
        raise PermissionDenied
    course = get_object_or_404(request.user.teaching_courses, pk=pk)
    form = QuestionForm(request.POST if request.method == "POST" else None, initial={"status": "draft"})
    form.fields["review_lesson"].queryset = course.lessons.all()
    if form.is_valid():
        question = form.save(commit=False)
        question.course = course
        question.save()
        return redirect("add_diagnostic_question", pk=course.pk)
    return render(request, "assessments/diagnostic_author.html", {"course": course, "form": form})




