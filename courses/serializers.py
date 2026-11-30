from django.db.models import Avg
from rest_framework import serializers
from .models import (
    Course,
    Material,
    MaterialView,
    Enrollment,
    Exam,
    Question,
    ExamSubmission,
    ExamSection,
    Notification,
    CalendarEvent,
    Announcement,
    AnnouncementRead,
    StudentFeedback,
    QuestionBankEntry,
)
from django.contrib.auth import get_user_model

User = get_user_model()

class MaterialSerializer(serializers.ModelSerializer):
    file = serializers.FileField()
    is_viewed = serializers.SerializerMethodField()

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data['file'] = f'/materials/{instance.pk}/file/'
        return data

    def get_is_viewed(self, instance):
        request = self.context.get('request')
        user = getattr(request, 'user', None)
        if not user or not user.is_authenticated or user.role != 'student':
            return False
        return MaterialView.objects.filter(
            student=user,
            material=instance,
        ).exists()

    class Meta:
        model = Material
        fields = ('id', 'title', 'file', 'course', 'uploaded_at', 'is_viewed')

class StudentSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ('id', 'username', 'display_name', 'email')

class CourseSerializer(serializers.ModelSerializer):
    teacher_name = serializers.ReadOnlyField(source='teacher.display_name')
    materials = MaterialSerializer(many=True, read_only=True)
    
    class Meta:
        model = Course
        fields = '__all__'
        read_only_fields = ('teacher', 'jitsi_room_name')

class EnrollmentSerializer(serializers.ModelSerializer):
    student_details = StudentSerializer(source='student', read_only=True)
    
    class Meta:
        model = Enrollment
        fields = '__all__'

# --- EXAM SERIALIZERS ---

class QuestionSerializer(serializers.ModelSerializer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance is not None:
            self.fields['section'].read_only = True

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if self.context.get('hide_answers'):
            data.pop('correct_option', None)
            data.pop('correct_text_answer', None)
        return data

    class Meta:
        model = Question
        fields = '__all__'
        # We remove 'write_only' so teachers can see the correct answers
        # (We will secure this in the View so students can't see it while taking the test)

class ExamSectionSerializer(serializers.ModelSerializer):
    questions = QuestionSerializer(many=True, read_only=True)
    class Meta:
        model = ExamSection
        fields = '__all__'

class ExamSerializer(serializers.ModelSerializer):
    sections = ExamSectionSerializer(many=True, read_only=True)
    class Meta:
        model = Exam
        fields = '__all__'

class ExamSubmissionSerializer(serializers.ModelSerializer):
    student_name = serializers.ReadOnlyField(source='student.display_name')
    
    class Meta:
        model = ExamSubmission
        fields = '__all__'
        read_only_fields = ('student', 'submitted_at')


class StudentDashboardSubmissionSerializer(serializers.ModelSerializer):
    student_name = serializers.ReadOnlyField(source='student.display_name')
    exam_title = serializers.ReadOnlyField(source='exam.title')
    class_average = serializers.SerializerMethodField()

    class Meta:
        model = ExamSubmission
        fields = (
            'id',
            'exam',
            'exam_title',
            'student',
            'student_name',
            'answers_json',
            'manual_grades_json',
            'score',
            'is_passed',
            'status',
            'teacher_feedback',
            'submitted_at',
            'class_average',
        )
        read_only_fields = fields

    def get_class_average(self, submission):
        average = ExamSubmission.objects.filter(
            exam_id=submission.exam_id,
            status='GRADED',
        ).aggregate(value=Avg('score'))['value']
        return round(average, 2) if average is not None else None


class TeacherDashboardExamSerializer(serializers.ModelSerializer):
    course_title = serializers.ReadOnlyField(source='course.title')
    average_student_score = serializers.FloatField(
        read_only=True,
        allow_null=True,
    )
    passed_submissions = serializers.IntegerField(read_only=True)
    failed_submissions = serializers.IntegerField(read_only=True)

    class Meta:
        model = Exam
        fields = (
            'id',
            'title',
            'course',
            'course_title',
            'created_at',
            'passing_score',
            'average_student_score',
            'passed_submissions',
            'failed_submissions',
        )
        read_only_fields = fields


class DetailedSubmissionSerializer(serializers.ModelSerializer):
    exam_title = serializers.ReadOnlyField(source='exam.title')
    student_name = serializers.ReadOnlyField(source='student.display_name')
    
    class Meta:
        model = ExamSubmission
        fields = '__all__'


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ('id', 'title', 'message', 'category', 'link', 'created_at', 'read_at')
        read_only_fields = fields


class CalendarEventSerializer(serializers.ModelSerializer):
    course_title = serializers.ReadOnlyField(source='course.title')
    teacher_name = serializers.ReadOnlyField(source='teacher.display_name')

    class Meta:
        model = CalendarEvent
        fields = (
            'id', 'teacher', 'teacher_name', 'course', 'course_title', 'title',
            'description', 'event_type', 'starts_at', 'ends_at', 'created_at',
        )
        read_only_fields = ('teacher', 'teacher_name', 'course_title', 'created_at')

    def validate(self, attrs):
        starts_at = attrs.get('starts_at', getattr(self.instance, 'starts_at', None))
        ends_at = attrs.get('ends_at', getattr(self.instance, 'ends_at', None))
        if ends_at and starts_at and ends_at < starts_at:
            raise serializers.ValidationError({'ends_at': 'End time must be after the start time.'})
        return attrs


class AnnouncementSerializer(serializers.ModelSerializer):
    course_title = serializers.ReadOnlyField(source='course.title')
    teacher_name = serializers.ReadOnlyField(source='teacher.display_name')
    is_read = serializers.SerializerMethodField()

    class Meta:
        model = Announcement
        fields = (
            'id', 'teacher', 'teacher_name', 'course', 'course_title', 'title',
            'content', 'media', 'created_at', 'is_read',
        )
        read_only_fields = ('teacher', 'teacher_name', 'course_title', 'created_at', 'is_read')

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        if instance.media and request:
            data['media'] = request.build_absolute_uri(instance.media.url)
        return data

    def validate_media(self, media):
        content_type = (getattr(media, 'content_type', '') or '').lower()
        extension = media.name.rsplit('.', 1)[-1].lower() if '.' in media.name else ''
        allowed_types = {
            'jpg': 'image/jpeg',
            'jpeg': 'image/jpeg',
            'png': 'image/png',
            'gif': 'image/gif',
            'webp': 'image/webp',
            'avif': 'image/avif',
            'mp4': 'video/mp4',
            'webm': 'video/webm',
            'mov': 'video/quicktime',
            'm4v': 'video/x-m4v',
        }
        if allowed_types.get(extension) != content_type:
            raise serializers.ValidationError('Upload an image or video file.')
        if media.size > 100 * 1024 * 1024:
            raise serializers.ValidationError('Media files must be 100 MB or smaller.')
        return media

    def get_is_read(self, announcement):
        request = self.context.get('request')
        if not request or not request.user.is_authenticated or request.user.role != 'student':
            return False
        return AnnouncementRead.objects.filter(
            announcement=announcement,
            student=request.user,
        ).exists()


class StudentFeedbackSerializer(serializers.ModelSerializer):
    teacher_name = serializers.ReadOnlyField(source='teacher.display_name')
    student_name = serializers.ReadOnlyField(source='student.display_name')
    course_title = serializers.ReadOnlyField(source='course.title')

    class Meta:
        model = StudentFeedback
        fields = (
            'id', 'teacher', 'teacher_name', 'student', 'student_name',
            'course', 'course_title', 'title', 'message', 'created_at', 'read_at',
        )
        read_only_fields = (
            'teacher', 'teacher_name', 'student_name', 'course_title', 'created_at', 'read_at',
        )


class QuestionBankEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = QuestionBankEntry
        fields = (
            'id', 'question_type', 'text', 'option_a', 'option_b', 'option_c',
            'option_d', 'correct_option', 'correct_text_answer', 'created_at',
        )
        read_only_fields = ('id', 'created_at')