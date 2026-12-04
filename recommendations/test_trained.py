from unittest.mock import patch
from django.test import TestCase
from accounts.models import User
from courses.models import Course
from recommendations.trained import fit_tree,predict,train_course,digest,model_for_plan

class TrainedTreeTests(TestCase):
    def setUp(self):
        teacher=User.objects.create_user("model-teacher",role="lecturer")
        self.course=Course.objects.create(code="ML",title="Model",lecturer=teacher)

    def test_tree_learns_observed_outcomes(self):
        rows=[{"x":[x,0,0,0],"y":20 if x<50 else 90} for x in range(100)]
        tree=fit_tree(rows)
        self.assertLess(predict(tree,[10,0,0,0]),30)
        self.assertGreater(predict(tree,[80,0,0,0]),80)

    def test_insufficient_data_cannot_activate_model(self):
        model=train_course(self.course)
        self.assertFalse(model.enabled)
        self.assertEqual(model.metrics["rows"],0)

    def test_holdout_beats_baseline_without_training_on_later_students(self):
        rows=[]
        for student in range(20):
            for topic in range(5):
                rows.append({"student":student,"baseline":student*2,"followup":student*2+1,"topic":str(topic),"at":f"2026-01-{student+1:02d}T10:00:00","label_at":f"2026-01-{student+1:02d}T11:00:00","x":[40,0,0,0],"y":75})
        with patch("recommendations.trained.eligible_rows",return_value=rows): model=train_course(self.course)
        self.assertTrue(model.enabled)
        self.assertLess(model.metrics["model_mae"],model.metrics["baseline_mae"])
        self.assertEqual(model.metrics["train_learners"]+model.metrics["test_learners"],20)
        student=User.objects.create_user("new-learner")
        with patch("recommendations.trained.eligible_rows",return_value=[]):
            self.assertIsNone(model_for_plan(student,self.course,None))
        student.is_demo=True
        self.assertIsNone(model_for_plan(student,self.course,None))

    def test_training_pairs_followup_with_most_recent_diagnostic(self):
        from datetime import timedelta
        from django.utils import timezone
        from dashboard.models import ResearchConsent
        from assessments.models import DiagnosticAttempt
        from recommendations.trained import eligible_rows
        learner = User.objects.create_user("consenting-learner")
        ResearchConsent.objects.create(student=learner, consented_at=timezone.now()-timedelta(days=1))
        for stage, score in [("diagnostic", 20), ("diagnostic", 60), ("followup", 80)]:
            DiagnosticAttempt.objects.create(student=learner, course=self.course, stage=stage,
                comparison_key="same-version", results={"Arrays": {"correct": score, "total": 100}})
        rows = eligible_rows(self.course)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["x"][0], 60)
        self.assertEqual(rows[0]["y"], 80)
