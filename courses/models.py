from django.db import models
from django.conf import settings

class Course(models.Model):
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    teacher = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='taught_courses')
    jitsi_room_name = models.CharField(max_length=100, unique=True)
    is_live = models.BooleanField(default=False) # NEW: Live status
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title

class Enrollment(models.Model):
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='enrollments')
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='enrollments')
    enrolled_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('student', 'course')

class Material(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='materials')
    title = models.CharField(max_length=200)
    file = models.FileField(upload_to='course_materials/')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.title} - {self.course.title}"


class MaterialView(models.Model):
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='material_views',
    )
    material = models.ForeignKey(
        Material,
        on_delete=models.CASCADE,
        related_name='student_views',
    )
    viewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('student', 'material'),
                name='unique_student_material_view',
            ),
        ]


class Exam(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='exams')
    title = models.CharField(max_length=200)
    duration_minutes = models.PositiveIntegerField(default=30)
    passing_score = models.PositiveIntegerField(default=50)
    is_published = models.BooleanField(default=False)
    publish_at = models.DateTimeField(null=True, blank=True, help_text="Schedule a time to automatically publish") # NEW
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title

# THIS IS THE MISSING MODEL
class ExamSection(models.Model):
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name='sections')
    title = models.CharField(max_length=200)
    instructions = models.TextField(blank=True)
    marks_per_question = models.FloatField(default=1.0)
    negative_marks = models.FloatField(default=0.0)
    order = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ['order']

    def __str__(self):
        return f"{self.exam.title} - {self.title}"

class Question(models.Model):
    QUESTION_TYPES = (
        ('MCQ', 'Multiple Choice'),
        ('TF', 'True/False'),
        ('SHORT', 'Short Answer'),
        ('ESSAY', 'Essay (Manual Grading)'),
    )
    # IMPORTANT: Notice it links to ExamSection now, not Exam
    section = models.ForeignKey(ExamSection, on_delete=models.CASCADE, related_name='questions')    
    question_type = models.CharField(max_length=10, choices=QUESTION_TYPES, default='MCQ')
    text = models.TextField()
    
    option_a = models.CharField(max_length=255, blank=True, null=True)
    option_b = models.CharField(max_length=255, blank=True, null=True)
    option_c = models.CharField(max_length=255, blank=True, null=True)
    option_d = models.CharField(max_length=255, blank=True, null=True)
    
    correct_option = models.CharField(max_length=10, blank=True, null=True) 
    correct_text_answer = models.CharField(max_length=255, blank=True, null=True)
    
    def __str__(self):
        return self.text[:50]

class ExamSubmission(models.Model):
    STATUS_CHOICES = (
        ('PENDING', 'Pending Manual Grading'),
        ('GRADED', 'Graded'),
    )
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name='submissions')
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='exam_submissions')
    
    answers_json = models.JSONField(default=dict) 
    manual_grades_json = models.JSONField(default=dict)
    score = models.FloatField(default=0)
    is_passed = models.BooleanField(default=False)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='PENDING')
    teacher_feedback = models.TextField(blank=True, null=True)
    
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('exam', 'student')


class Notification(models.Model):
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='notifications',
    )
    title = models.CharField(max_length=200)
    message = models.TextField(blank=True)
    category = models.CharField(max_length=30, default='general')
    link = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']


class CalendarEvent(models.Model):
    EVENT_TYPES = (
        ('course', 'Course'),
        ('exam', 'Exam'),
        ('other', 'Other'),
    )
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='calendar_events',
    )
    course = models.ForeignKey(
        Course,
        on_delete=models.CASCADE,
        related_name='calendar_events',
        null=True,
        blank=True,
    )
    exam = models.OneToOneField(
        Exam,
        on_delete=models.CASCADE,
        related_name='scheduled_event',
        null=True,
        blank=True,
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    event_type = models.CharField(max_length=10, choices=EVENT_TYPES, default='other')
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['starts_at', 'id']


class Announcement(models.Model):
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='announcements',
    )
    course = models.ForeignKey(
        Course,
        on_delete=models.CASCADE,
        related_name='announcements',
        null=True,
        blank=True,
    )
    title = models.CharField(max_length=200)
    content = models.TextField(blank=True)
    media = models.FileField(upload_to='announcements/', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class AnnouncementRead(models.Model):
    announcement = models.ForeignKey(
        Announcement,
        on_delete=models.CASCADE,
        related_name='reads',
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='announcement_reads',
    )
    read_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('announcement', 'student'),
                name='unique_student_announcement_read',
            ),
        ]


class StudentFeedback(models.Model):
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='student_feedback',
    )
    student = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='received_feedback',
    )
    course = models.ForeignKey(
        Course,
        on_delete=models.SET_NULL,
        related_name='student_feedback',
        null=True,
        blank=True,
    )
    title = models.CharField(max_length=200)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']


class QuestionBankEntry(models.Model):
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='question_bank_entries',
    )
    source_question = models.OneToOneField(
        Question,
        on_delete=models.SET_NULL,
        related_name='bank_entry',
        null=True,
        blank=True,
    )
    question_type = models.CharField(max_length=10, choices=Question.QUESTION_TYPES, default='MCQ')
    text = models.TextField()
    option_a = models.CharField(max_length=255, blank=True, null=True)
    option_b = models.CharField(max_length=255, blank=True, null=True)
    option_c = models.CharField(max_length=255, blank=True, null=True)
    option_d = models.CharField(max_length=255, blank=True, null=True)
    correct_option = models.CharField(max_length=10, blank=True, null=True)
    correct_text_answer = models.CharField(max_length=255, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']