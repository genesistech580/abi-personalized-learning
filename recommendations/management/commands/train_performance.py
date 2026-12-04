from django.core.management.base import BaseCommand
from courses.models import Course
from recommendations.trained import train_course

class Command(BaseCommand):
    help="Train and evaluate course performance trees using real consenting learners only."
    def handle(self,*args,**options):
        for course in Course.objects.filter(archived_at=None):
            model=train_course(course)
            self.stdout.write(course.code+": "+model.metrics["reason"])
