from django.db import models

class TrainedPerformanceModel(models.Model):
    course = models.OneToOneField("courses.Course", on_delete=models.CASCADE)
    tree = models.JSONField(default=dict)
    metrics = models.JSONField(default=dict)
    dataset_digest = models.CharField(max_length=64, blank=True)
    enabled = models.BooleanField(default=False)
    trained_at = models.DateTimeField(auto_now=True)
