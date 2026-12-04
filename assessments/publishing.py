import hashlib
import json
from collections import Counter


def signature(course):
    rows = list(course.diagnostic_questions.filter(status="published").order_by("pk").values_list(
        "pk", "stage", "topic", "prompt", "option_a", "option_b", "option_c", "correct"
    ))
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def coverage(course):
    rows = course.diagnostic_questions.filter(status="published")
    first = Counter(rows.filter(stage="diagnostic").values_list("topic", flat=True))
    followup = Counter(rows.filter(stage="followup").values_list("topic", flat=True))
    return first, followup


def approved(course):
    first, followup = coverage(course)
    return bool(first and first == followup and course.quiz_approval == signature(course))


QUIZ_QUESTION_LIMIT = 25


def quiz_questions(course, stage):
    """Stable, topic-balanced selection; keep the full bank for authoring/history."""
    from collections import deque
    groups = {}
    for question in course.diagnostic_questions.filter(stage=stage, status="published").order_by("pk"):
        groups.setdefault(question.topic, deque()).append(question)
    selected = []
    while groups and len(selected) < QUIZ_QUESTION_LIMIT:
        for topic in sorted(list(groups), key=str.casefold):
            selected.append(groups[topic].popleft())
            if not groups[topic]:
                del groups[topic]
            if len(selected) == QUIZ_QUESTION_LIMIT:
                break
    return selected


def comparison_signature(course):
    """Do not compare the shortened assessment with earlier full-bank attempts."""
    bank = signature(course)
    if any(course.diagnostic_questions.filter(stage=stage, status="published").count() > QUIZ_QUESTION_LIMIT
           for stage in ("diagnostic", "followup")):
        return hashlib.sha256(("balanced-25-v1:" + bank).encode()).hexdigest()
    return bank
