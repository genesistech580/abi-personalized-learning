import re
from django.test import TestCase
from django.urls import reverse
from accounts.models import User
from courses.models import Course,Enrollment,LearningResource,ResourceProgress
from assessments.models import DiagnosticQuestion,DiagnosticAttempt
from assessments.publishing import signature

class ProfessionalJourneyTests(TestCase):
    def setUp(self):
        self.teacher=User.objects.create_user("journey-teacher",role="lecturer")
        self.student=User.objects.create_user("journey-student")
        self.course=Course.objects.create(code="JOURNEY",title="DSA",lecturer=self.teacher)
        Enrollment.objects.create(course=self.course,student=self.student)
        for stage in ["diagnostic","followup"]:
            DiagnosticQuestion.objects.create(course=self.course,stage=stage,topic="Arrays",prompt=stage,option_a="One",option_b="Two",option_c="Three",correct="A")
        self.course.quiz_approval=signature(self.course);self.course.save()
        self.client.force_login(self.student)

    def answer(self,stage):
        url=reverse("diagnostic",args=[self.course.pk])+"?stage="+stage
        page=self.client.get(url)
        data={name:re.search(('name="'+name+'" value="([^\"]+)"').encode(),page.content)[1].decode() for name in ["quiz_version","attempt_token"]}
        data[str(self.course.diagnostic_questions.get(stage=stage).pk)]="A"
        return url,data

    def test_full_path_results_replay_study_followup_and_updated_plan(self):
        journey=reverse("course_journey",args=[self.course.pk])
        self.assertContains(self.client.get(journey),"Take diagnostic quiz")
        url,data=self.answer("diagnostic")
        response=self.client.post(url,data)
        self.client.post(url,data)
        self.assertEqual(DiagnosticAttempt.objects.count(),1)
        page=self.client.get(response.url)
        self.assertNotContains(page,'name="attempt_token"')
        self.assertContains(page,"Continue to my learning plan")
        resource=LearningResource.objects.create(course=self.course,title="Array work",topic="Arrays",difficulty="advanced",kind="practice",status="published",content="Practise.")
        self.client.get(reverse("resource_detail",args=[resource.pk]))
        self.client.post(reverse("resource_detail",args=[resource.pk]))
        before=ResourceProgress.objects.get(student=self.student,resource=resource).completed_at
        self.client.post(reverse("resource_detail",args=[resource.pk]))
        self.assertEqual(before,ResourceProgress.objects.get(student=self.student,resource=resource).completed_at)
        self.assertContains(self.client.get(journey),"Take follow-up quiz")
        url,data=self.answer("followup");self.client.post(url,data)
        self.assertContains(self.client.get('/?section=performance'),"percentage points")
        self.assertEqual(DiagnosticAttempt.objects.count(),2)

    def test_result_id_is_private_and_malformed_ids_are_404(self):
        url,data=self.answer("diagnostic");response=self.client.post(url,data)
        other=User.objects.create_user("journey-other")
        Enrollment.objects.create(student=other,course=self.course)
        self.client.force_login(other)
        self.assertEqual(self.client.get(response.url).status_code,404)
        self.assertEqual(self.client.get(url+"&result=invalid").status_code,404)

    def test_expired_or_altered_quiz_token_does_not_save(self):
        url,data=self.answer("diagnostic");data["attempt_token"]+="altered"
        self.assertEqual(self.client.post(url,data).status_code,200)
        self.assertFalse(DiagnosticAttempt.objects.exists())

    def test_changed_questions_require_current_diagnostic_for_followup(self):
        from recommendations.plans import topic_plan
        url, data = self.answer("diagnostic")
        self.client.post(url, data)
        question = self.course.diagnostic_questions.filter(stage="diagnostic").first()
        question.prompt = "Updated question"
        question.save()
        self.course.quiz_approval = signature(self.course)
        self.course.save()
        plan = topic_plan(self.student, self.course)
        self.assertTrue(plan["content_changed"])
        self.assertFalse(plan["followup_ready"])
        self.assertContains(self.client.get(reverse("course_journey", args=[self.course.pk])), "Take diagnostic quiz")

    def test_old_completion_does_not_complete_new_study_cycle(self):
        from datetime import timedelta
        from django.utils import timezone
        resource = LearningResource.objects.create(course=self.course, title="Old study", topic="Arrays", content="Notes", status="published")
        ResourceProgress.objects.create(student=self.student, resource=resource, completed_at=timezone.now()-timedelta(days=1))
        url, data = self.answer("diagnostic")
        self.client.post(url, data)
        page = self.client.get(reverse("course_journey", args=[self.course.pk]))
        self.assertEqual(page.context["next_action"], "Open my learning plan")
        self.assertFalse(dict(page.context["steps"])["Study and practice"])

    def test_analysis_and_remaining_stages_are_visible_after_diagnostic(self):
        url, data = self.answer("diagnostic")
        self.client.post(url, data)
        page = self.client.get('/?section=recommended')
        for label in ["Performance analysis / AI component", "Identified learning needs",
                      "Score and activity rules", "Recommended learning materials and activities",
                      "Follow-up assessment and performance comparison"]:
            self.assertContains(page, label)
        self.assertNotContains(page, "Predicted follow-up:")
        journey = self.client.get(reverse("course_journey", args=[self.course.pk]))
        self.assertContains(journey, "View performance analysis and learning needs")

    def test_quiz_caps_at_25_with_balanced_topics_and_correct_scoring(self):
        from collections import Counter
        from assessments.publishing import quiz_questions, comparison_signature
        self.course.diagnostic_questions.all().delete()
        for stage in ("diagnostic", "followup"):
            for topic in ("Arrays", "Lists", "Stacks", "Queues", "Sorting"):
                for number in range(10):
                    DiagnosticQuestion.objects.create(course=self.course, stage=stage, topic=topic,
                        prompt=f"{topic} {number}", option_a="A", option_b="B", option_c="C", correct="A")
        self.course.quiz_approval = signature(self.course)
        self.course.save()
        selected = quiz_questions(self.course, "diagnostic")
        self.assertEqual(len(selected), 25)
        self.assertEqual(set(Counter(q.topic for q in selected).values()), {5})
        self.assertEqual(Counter(q.topic for q in selected), Counter(q.topic for q in quiz_questions(self.course, "followup")))
        self.assertNotEqual(signature(self.course), comparison_signature(self.course))
        url = reverse("diagnostic", args=[self.course.pk])
        page = self.client.get(url)
        data = {name: re.search(('name="'+name+'" value="([^\"]+)"').encode(), page.content)[1].decode()
                for name in ("quiz_version", "attempt_token")}
        data.update({str(q.pk): "A" for q in selected})
        self.assertEqual(self.client.post(url, data).status_code, 302)
        attempt = DiagnosticAttempt.objects.get()
        self.assertEqual(attempt.question_count, 25)
        self.assertEqual(attempt.correct_count, 25)
        self.assertEqual(attempt.comparison_key, comparison_signature(self.course))
        self.assertEqual(self.client.get(url+"?stage=followup").status_code, 200)
        self.assertEqual(self.course.diagnostic_questions.count(), 100)
