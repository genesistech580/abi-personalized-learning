"""Small, interpretable CART regression tree predicting observed follow-up scores.
No external AI service, fabricated labels, pickle files or request-time training.
"""
import hashlib
import json
from math import ceil
from django.db.models import F
from assessments.models import DiagnosticAttempt
from courses.models import ResourceProgress
from .models import TrainedPerformanceModel

FEATURES = ["topic_score", "previous_change", "previous_attempts", "completed_resources"]
MIN_LEARNERS = 15
MIN_ROWS = 60


def eligible_rows(course):
    attempts = list(DiagnosticAttempt.objects.filter(course=course,student__is_demo=False,student__is_active=True,
        student__researchconsent__consented_at__isnull=False,student__researchconsent__withdrawn_at__isnull=True,
        submitted_at__gte=F("student__researchconsent__consented_at")).exclude(comparison_key="").order_by("submitted_at","pk"))
    first, rows = {}, []
    for attempt in attempts:
        key=(attempt.student_id,attempt.comparison_key)
        if attempt.stage=="diagnostic" and key not in first:
            first[key]=attempt
        elif attempt.stage=="followup" and key in first:
            baseline=first.pop(key)
            for topic, result in baseline.results.items():
                later=attempt.results.get(topic)
                if not result["total"] or not later or not later["total"]: continue
                prior=[a for a in attempts if a.student_id==attempt.student_id and a.pk<baseline.pk and a.comparison_key==baseline.comparison_key and topic in a.results and a.results[topic]["total"]]
                score=100*result["correct"]/result["total"]
                previous=100*prior[-1].results[topic]["correct"]/prior[-1].results[topic]["total"] if prior else score
                completed=ResourceProgress.objects.filter(student_id=attempt.student_id,resource__course=course,resource__topic__iexact=topic,completed_at__lte=baseline.submitted_at).count()
                rows.append({"student":attempt.student_id,"baseline":baseline.pk,"followup":attempt.pk,"topic":topic,
                    "at":baseline.submitted_at.isoformat(),"label_at":attempt.submitted_at.isoformat(),
                    "x":[score,score-previous,len(prior),completed],"y":100*later["correct"]/later["total"]})
    return rows


def digest(rows):
    return hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()


def mean(values):
    return sum(values)/len(values)


def fit_tree(rows, depth=0):
    prediction=mean([row["y"] for row in rows])
    leaf={"prediction":prediction,"samples":len(rows)}
    if depth>=3 or len(rows)<10: return leaf
    best=None
    for feature in range(len(FEATURES)):
        values=sorted({row["x"][feature] for row in rows})
        candidates=list(zip(values,values[1:]))
        if len(candidates)>32: candidates=[candidates[int(i*(len(candidates)-1)/31)] for i in range(32)]
        for left,right in candidates:
            threshold=(left+right)/2
            a=[row for row in rows if row["x"][feature]<=threshold]
            b=[row for row in rows if row["x"][feature]>threshold]
            if min(len(a),len(b))<5: continue
            ma,mb=mean([r["y"] for r in a]),mean([r["y"] for r in b])
            loss=sum((row["y"]-ma)**2 for row in a)+sum((row["y"]-mb)**2 for row in b)
            if best is None or loss<best[0]:best=(loss,feature,threshold,a,b)
    initial=sum((row["y"]-prediction)**2 for row in rows)
    if best is None or best[0]>=initial: return leaf
    _,feature,threshold,a,b=best
    return {**leaf,"feature":feature,"threshold":threshold,"left":fit_tree(a,depth+1),"right":fit_tree(b,depth+1)}


def predict(tree, values):
    while "feature" in tree:
        tree=tree["left"] if values[tree["feature"]]<=tree["threshold"] else tree["right"]
    return max(0,min(100,float(tree["prediction"])))


def train_course(course):
    rows=eligible_rows(course)
    students=sorted({row["student"] for row in rows},key=lambda sid:min(row["at"] for row in rows if row["student"]==sid))
    metrics={"rows":len(rows),"learners":len(students),"features":FEATURES,"algorithm":"CART regression tree, depth <= 3","active":False}
    tree={};enabled=False
    if len(students)<MIN_LEARNERS or len(rows)<MIN_ROWS:
        metrics["reason"]="Need at least 15 real consenting learners and 60 comparable topic pairs."
    else:
        test_ids=set(students[-max(3,ceil(len(students)*.3)):])
        test=[row for row in rows if row["student"] in test_ids]
        cutoff=min(row["at"] for row in test)
        train=[row for row in rows if row["student"] not in test_ids and row["label_at"]<cutoff]
        metrics.update(train_rows=len(train),test_rows=len(test),train_learners=len({r["student"] for r in train}),test_learners=len(test_ids),split="Later learners held out; training outcomes precede the earliest held-out baseline.")
        if len(train)<30 or len(test)<10 or metrics["train_learners"]<5:
            metrics["reason"]="Insufficient chronological, student-independent holdout data."
        else:
            candidate=fit_tree(train)
            model_error=mean([abs(predict(candidate,row["x"])-row["y"]) for row in test])
            baseline_error=mean([abs(row["x"][0]-row["y"]) for row in test])
            enabled=model_error+1<baseline_error
            metrics.update(model_mae=model_error,baseline_mae=baseline_error,reason="Held-out error improved by more than 1 percentage point." if enabled else "The trained tree did not sufficiently outperform the score baseline.")
            tree=candidate
    metrics["active"]=enabled
    model,_=TrainedPerformanceModel.objects.update_or_create(course=course,defaults={"tree":tree,"metrics":metrics,"dataset_digest":digest(rows),"enabled":enabled})
    return model


def model_for_plan(student,course,latest):
    if student.is_demo: return None
    model=TrainedPerformanceModel.objects.filter(course=course,enabled=True).first()
    if not model or not model.tree:return None
    # Revoked consent, changed outcomes or deleted evidence invalidate deployment immediately.
    rows=eligible_rows(course)
    if digest(rows)!=model.dataset_digest:return None
    # Do not report in-sample predictions for learners used in training or evaluation.
    if any(row["student"]==student.pk for row in rows):return None
    return model
