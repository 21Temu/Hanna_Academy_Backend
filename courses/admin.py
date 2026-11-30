from django.contrib import admin
from .models import Course, Material, Enrollment, Exam, Question, ExamSubmission, ExamSection

@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ('title', 'teacher', 'jitsi_room_name', 'created_at')

@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
    list_display = ('student', 'course', 'enrolled_at')

@admin.register(Exam)
class ExamAdmin(admin.ModelAdmin):
    list_display = ('title', 'course', 'is_published', 'duration_minutes')

@admin.register(ExamSection)
class ExamSectionAdmin(admin.ModelAdmin):
    list_display = ('title', 'exam', 'marks_per_question', 'negative_marks')

@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ('section', 'text', 'question_type', 'correct_option')

@admin.register(ExamSubmission)
class ExamSubmissionAdmin(admin.ModelAdmin):
    list_display = ('exam', 'student', 'score', 'is_passed', 'status', 'submitted_at')