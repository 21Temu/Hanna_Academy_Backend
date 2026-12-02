from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.decorators import api_view, permission_classes
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.db import transaction
from django.db.models import Avg, Count, Q
from django.shortcuts import get_object_or_404
from accounts.permissions import IsPaymentActivated, IsTeacher
from accounts.audit import record_system_log
import math
import mimetypes
import uuid
from pathlib import Path

from django.http import FileResponse
from rest_framework.exceptions import PermissionDenied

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
from .serializers import (
    CourseSerializer, MaterialSerializer, EnrollmentSerializer, 
    ExamSerializer, QuestionSerializer, ExamSubmissionSerializer, ExamSectionSerializer, 
    DetailedSubmissionSerializer, StudentDashboardSubmissionSerializer,
    TeacherDashboardExamSerializer,
    NotificationSerializer,
    CalendarEventSerializer,
    AnnouncementSerializer,
    StudentFeedbackSerializer,
    QuestionBankEntrySerializer,
)

User = get_user_model()


def create_notifications(recipients, title, message, category, link=''):
    Notification.objects.bulk_create([
        Notification(
            recipient=recipient,
            title=title,
            message=message,
            category=category,
            link=link,
        )
        for recipient in recipients
    ])


class PublicHomepageStatsView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        return Response({
            'students': Enrollment.objects.filter(
                student__role='student',
                student__is_active=True,
                student__is_blocked=False,
            ).values('student_id').distinct().count(),
            'courses': Course.objects.count(),
            'exams': Exam.objects.filter(is_published=True).count(),
        })


def question_bank_values(question):
    return {
        'question_type': question.question_type,
        'text': question.text,
        'option_a': question.option_a,
        'option_b': question.option_b,
        'option_c': question.option_c,
        'option_d': question.option_d,
        'correct_option': question.correct_option,
        'correct_text_answer': question.correct_text_answer,
    }


def sync_exam_calendar_event(exam):
    if not exam.publish_at:
        CalendarEvent.objects.filter(exam=exam).delete()
        return
    _, created = CalendarEvent.objects.update_or_create(
        exam=exam,
        defaults={
            'teacher': exam.course.teacher,
            'course': exam.course,
            'title': exam.title,
            'description': 'Scheduled exam',
            'event_type': 'exam',
            'starts_at': exam.publish_at,
            'ends_at': None,
        },
    )
    if created:
        recipients = User.objects.filter(
            role='student',
            payment_valid_until__gt=timezone.now(),
            enrollments__course=exam.course,
        ).distinct()
        create_notifications(
            recipients,
            'Exam scheduled',
            f'{exam.title} is scheduled for {timezone.localtime(exam.publish_at).strftime("%b %d, %Y %H:%M")}.',
            'calendar',
            '/student/hub',
        )


def calculate_submission_grade(exam, answers, manual_grades):
    total_possible_marks = 0
    earned_marks = 0
    has_ungraded_essay = False

    questions = Question.objects.filter(
        section__exam=exam
    ).select_related('section')

    for question in questions:
        section = question.section
        total_possible_marks += section.marks_per_question
        student_answer = str(answers.get(str(question.id), '') or '').strip()

        if question.question_type in ('MCQ', 'TF'):
            if student_answer == (question.correct_option or ''):
                earned_marks += section.marks_per_question
            elif student_answer:
                earned_marks -= section.negative_marks
        elif question.question_type == 'SHORT':
            if (
                question.correct_text_answer
                and student_answer.casefold()
                == question.correct_text_answer.strip().casefold()
            ):
                earned_marks += section.marks_per_question
            elif student_answer:
                earned_marks -= section.negative_marks
        elif question.question_type == 'ESSAY':
            manual_score = manual_grades.get(str(question.id))
            if manual_score is None:
                has_ungraded_essay = True
            else:
                earned_marks += float(manual_score)

    earned_marks = max(0, earned_marks)
    score = (
        round((earned_marks / total_possible_marks) * 100, 2)
        if total_possible_marks > 0
        else 0
    )
    status_value = 'PENDING' if has_ungraded_essay else 'GRADED'
    is_passed = (
        score >= exam.passing_score
        and not has_ungraded_essay
    )
    return score, is_passed, status_value


def recalculate_submission(submission):
    submission.score, submission.is_passed, submission.status = calculate_submission_grade(
        submission.exam,
        submission.answers_json,
        submission.manual_grades_json,
    )
    submission.save(update_fields=['score', 'is_passed', 'status'])


# ==========================================
# COURSE & MATERIAL VIEWS
# ==========================================

class MyCoursesView(generics.ListAPIView):
    serializer_class = CourseSerializer
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def get_queryset(self):
        user = self.request.user
        if user.role == 'teacher':
            return Course.objects.filter(teacher=user).prefetch_related('materials')
        return Course.objects.filter(enrollments__student=user).prefetch_related('materials')


class MaterialDownloadView(APIView):
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def get(self, request, pk):
        material = get_object_or_404(
            Material.objects.select_related('course'),
            pk=pk,
        )
        if request.user.role == 'teacher':
            if material.course.teacher_id != request.user.id:
                raise PermissionDenied('You cannot access materials for this course.')
        elif not Enrollment.objects.filter(
            course=material.course,
            student=request.user,
        ).exists():
            raise PermissionDenied('Enroll in this course to access its materials.')

        material_file = material.file.open('rb')
        if request.user.role == 'student':
            MaterialView.objects.get_or_create(
                student=request.user,
                material=material,
            )

        filename = Path(material.file.name).name
        content_type = mimetypes.guess_type(filename)[0] or 'application/octet-stream'
        response = FileResponse(
            material_file,
            content_type=content_type,
            filename=filename,
        )
        response['X-Content-Type-Options'] = 'nosniff'
        return response


class AllCoursesView(generics.ListAPIView):
    queryset = Course.objects.all().prefetch_related('materials')
    serializer_class = CourseSerializer
    permission_classes = [IsAuthenticated, IsPaymentActivated]

class CreateCourseView(generics.CreateAPIView):
    queryset = Course.objects.all()
    serializer_class = CourseSerializer
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def perform_create(self, serializer):
        room_name = f"hanna-academy-{uuid.uuid4().hex[:8]}"
        serializer.save(teacher=self.request.user, jitsi_room_name=room_name)

class ToggleLiveStatusView(generics.UpdateAPIView):
    queryset = Course.objects.all()
    serializer_class = CourseSerializer
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def update(self, request, *args, **kwargs):
        course = self.get_object()
        course.is_live = not course.is_live
        course.save()
        return Response({'status': 'live' if course.is_live else 'offline'})

class UploadMaterialView(generics.CreateAPIView):
    queryset = Material.objects.all()
    serializer_class = MaterialSerializer
    permission_classes = [IsAuthenticated, IsPaymentActivated]

class CourseStudentsView(generics.ListAPIView):
    serializer_class = EnrollmentSerializer
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def get_queryset(self):
        course_id = self.kwargs['course_id']
        return Enrollment.objects.filter(course_id=course_id)

class EnrollCourseView(APIView):
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def post(self, request, course_id):
        course = Course.objects.get(id=course_id)
        enrollment, created = Enrollment.objects.get_or_create(student=request.user, course=course)
        if created:
            return Response({"message": "Enrolled successfully"}, status=status.HTTP_201_CREATED)
        return Response({"message": "Already enrolled"}, status=status.HTTP_200_OK)


# ==========================================
# TEACHER EXAM VIEWS
# ==========================================

class CreateExamView(generics.CreateAPIView):
    queryset = Exam.objects.all()
    serializer_class = ExamSerializer
    permission_classes = [IsAuthenticated, IsTeacher, IsPaymentActivated]

    def perform_create(self, serializer):
        course = serializer.validated_data['course']
        if course.teacher_id != self.request.user.id:
            raise PermissionDenied("You can only create exams for your own courses.")
        exam = serializer.save()
        sync_exam_calendar_event(exam)
        if exam.is_published:
            recipients = User.objects.filter(
                role='student',
                payment_valid_until__gt=timezone.now(),
                enrollments__course=exam.course,
            ).distinct()
            create_notifications(
                recipients,
                'New exam available',
                exam.title,
                'exam',
                '/student/exams',
            )

class ExamDetailView(generics.RetrieveUpdateDestroyAPIView):
    """Allows Hanna to Edit or Delete an Exam"""
    serializer_class = ExamSerializer
    permission_classes = [IsAuthenticated, IsTeacher, IsPaymentActivated]

    def get_queryset(self):
        return Exam.objects.filter(course__teacher=self.request.user)

    def perform_update(self, serializer):
        course = serializer.validated_data.get('course', self.get_object().course)
        if course.teacher_id != self.request.user.id:
            raise PermissionDenied("You can only keep exams in your own courses.")
        exam = serializer.save()
        sync_exam_calendar_event(exam)

class CreateSectionView(generics.CreateAPIView):
    queryset = ExamSection.objects.all()
    serializer_class = ExamSectionSerializer
    permission_classes = [IsAuthenticated, IsTeacher, IsPaymentActivated]

    def perform_create(self, serializer):
        exam = serializer.validated_data['exam']
        if exam.course.teacher_id != self.request.user.id:
            raise PermissionDenied("You can only add sections to your own exams.")
        serializer.save()

class CreateQuestionView(generics.CreateAPIView):
    queryset = Question.objects.all()
    serializer_class = QuestionSerializer
    permission_classes = [IsAuthenticated, IsTeacher, IsPaymentActivated]

    def perform_create(self, serializer):
        section = serializer.validated_data['section']
        if section.exam.course.teacher_id != self.request.user.id:
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("You cannot add questions to another teacher's exam.")

        with transaction.atomic():
            question = serializer.save()
            QuestionBankEntry.objects.update_or_create(
                source_question=question,
                defaults={
                    'teacher': self.request.user,
                    **question_bank_values(question),
                },
            )
            submissions = ExamSubmission.objects.filter(
                exam=question.section.exam
            ).select_related('exam')
            for submission in submissions:
                recalculate_submission(submission)
        record_system_log(
            self.request.user,
            'exam_question_created',
            {'question_id': question.id, 'exam_id': question.section.exam_id},
        )


class QuestionDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = QuestionSerializer
    permission_classes = [IsAuthenticated, IsTeacher, IsPaymentActivated]

    def get_queryset(self):
        return Question.objects.filter(
            section__exam__course__teacher=self.request.user
        ).select_related('section__exam')

    def perform_update(self, serializer):
        with transaction.atomic():
            question = serializer.save()
            QuestionBankEntry.objects.filter(source_question=question).update(
                **question_bank_values(question)
            )
            submissions = ExamSubmission.objects.filter(
                exam=question.section.exam
            ).select_related('exam')
            for submission in submissions:
                recalculate_submission(submission)
        record_system_log(
            self.request.user,
            'exam_question_updated',
            {'question_id': question.id, 'exam_id': question.section.exam_id},
        )

    def perform_destroy(self, instance):
        exam = instance.section.exam
        with transaction.atomic():
            instance.delete()
            submissions = ExamSubmission.objects.filter(exam=exam).select_related('exam')
            for submission in submissions:
                recalculate_submission(submission)
        record_system_log(
            self.request.user,
            'exam_question_deleted',
            {'question_id': instance.id, 'exam_id': exam.id},
        )

class CourseExamsView(generics.ListAPIView):
    serializer_class = ExamSerializer
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def get_queryset(self):
        course_id = self.kwargs['course_id']
        return Exam.objects.filter(course_id=course_id).prefetch_related('sections__questions')

class ExamSubmissionsListView(generics.ListAPIView):
    serializer_class = ExamSubmissionSerializer
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def get_queryset(self):
        if self.request.user.role != 'teacher':
            return ExamSubmission.objects.none()
        exam_id = self.kwargs['exam_id']
        return ExamSubmission.objects.filter(
            exam_id=exam_id,
            exam__course__teacher=self.request.user
        ).order_by('-submitted_at')


class TeacherDashboardExamListView(generics.ListAPIView):
    serializer_class = TeacherDashboardExamSerializer
    permission_classes = [IsAuthenticated, IsPaymentActivated, IsTeacher]

    def get_queryset(self):
        return (
            Exam.objects.filter(course__teacher=self.request.user)
            .select_related('course')
            .annotate(
                average_student_score=Avg(
                    'submissions__score',
                    filter=Q(submissions__status='GRADED'),
                ),
                passed_submissions=Count(
                    'submissions',
                    filter=Q(
                        submissions__status='GRADED',
                        submissions__is_passed=True,
                    ),
                ),
                failed_submissions=Count(
                    'submissions',
                    filter=Q(
                        submissions__status='GRADED',
                        submissions__is_passed=False,
                    ),
                ),
            )
            .order_by('created_at', 'id')
        )


class ToggleExamPublishView(generics.UpdateAPIView):
    serializer_class = ExamSerializer
    permission_classes = [IsAuthenticated, IsTeacher, IsPaymentActivated]

    def get_queryset(self):
        return Exam.objects.filter(course__teacher=self.request.user)

    def update(self, request, *args, **kwargs):
        exam = self.get_object()
        exam.is_published = not exam.is_published
        exam.save()
        sync_exam_calendar_event(exam)
        if exam.is_published:
            recipients = User.objects.filter(
                role='student',
                payment_valid_until__gt=timezone.now(),
                enrollments__course=exam.course,
            ).distinct()
            create_notifications(
                recipients,
                'New exam available',
                exam.title,
                'exam',
                '/student/exams',
            )
        return Response({'status': 'published' if exam.is_published else 'draft'})


# ==========================================
# STUDENT EXAM VIEWS
# ==========================================

class MyExamsView(generics.ListAPIView):
    serializer_class = ExamSerializer
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def get_queryset(self):
        user = self.request.user
        enrolled_courses = Enrollment.objects.filter(student=user).values_list('course_id', flat=True)
        
        # Auto-publish if the scheduled time has passed
        now = timezone.now()
        Exam.objects.filter(is_published=False, publish_at__lte=now).update(is_published=True)
        
        return Exam.objects.filter(course_id__in=enrolled_courses, is_published=True).prefetch_related('sections__questions')

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['hide_answers'] = True # Hides correct options while taking the test
        return context

class MySubmissionsView(generics.ListAPIView):
    serializer_class = StudentDashboardSubmissionSerializer
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def get_queryset(self):
        return ExamSubmission.objects.filter(
            student=self.request.user,
        ).select_related('exam').order_by('-submitted_at')


@api_view(['POST'])
@permission_classes([IsAuthenticated, IsPaymentActivated])
def submit_exam(request, exam_id):
    try:
        exam = Exam.objects.get(id=exam_id)
        student = request.user
        
        if ExamSubmission.objects.filter(exam=exam, student=student).exists():
            return Response({"error": "You have already taken this exam."}, status=status.HTTP_400_BAD_REQUEST)
        
        student_answers = request.data.get('answers', {})
        if not isinstance(student_answers, dict):
            return Response(
                {"answers": ["Answers must be an object keyed by question ID."]},
                status=status.HTTP_400_BAD_REQUEST
            )

        score, is_passed, status_value = calculate_submission_grade(
            exam, student_answers, {}
        )
        
        submission = ExamSubmission.objects.create(
            exam=exam,
            student=student,
            answers_json=student_answers,
            score=score,
            is_passed=is_passed,
            status=status_value
        )
        create_notifications(
            [exam.course.teacher],
            'New exam submission',
            f'{student.display_name or student.username} submitted {exam.title}.',
            'exam',
            '/teacher/grading',
        )
        
        return Response({
            "message": "Exam submitted",
            "score": score if status_value == 'GRADED' else None,
            "is_passed": is_passed if status_value == 'GRADED' else None,
            "status": status_value,
            "submission_id": submission.id
        }, status=status.HTTP_201_CREATED)
        
    except Exam.DoesNotExist:
        return Response({"error": "Exam not found"}, status=status.HTTP_404_NOT_FOUND)

# --- DETAILED RESULTS (For Both Student and Teacher) ---

class StudentExamResultView(APIView):
    """Student fetches their own detailed results with correct answers"""
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def get(self, request, submission_id):
        try:
            submission = ExamSubmission.objects.get(id=submission_id, student=request.user)
            serializer = DetailedSubmissionSerializer(submission)
            
            exam = submission.exam
            detailed_answers = []
            
            for section in exam.sections.all():
                for q in section.questions.all():
                    student_ans = submission.answers_json.get(str(q.id), "")
                    is_correct = False
                    
                    if q.question_type in ['MCQ', 'TF']:
                        is_correct = student_ans == q.correct_option
                    elif q.question_type == 'SHORT':
                        is_correct = q.correct_text_answer and student_ans.lower() == q.correct_text_answer.lower()
                    
                    detailed_answers.append({
                        "question_id": q.id,
                        "question_text": q.text,
                        "question_type": q.question_type,
                        "student_answer": student_ans,
                        "correct_answer": q.correct_option or q.correct_text_answer or "Graded manually",
                        "is_correct": None if q.question_type == 'ESSAY' else is_correct,
                        "marks_earned": section.marks_per_question if is_correct else (0 if student_ans == "" else -section.negative_marks)
                    })

            return Response({
                "submission": serializer.data,
                "detailed_answers": detailed_answers
            })
        except ExamSubmission.DoesNotExist:
            return Response({"error": "Submission not found."}, status=status.HTTP_404_NOT_FOUND)

class TeacherViewStudentSubmissionView(APIView):
    """Teacher fetches a specific student's submission with correct answers"""
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def get(self, request, submission_id):
        if request.user.role != 'teacher':
            return Response({"error": "Only teachers can view this."}, status=status.HTTP_403_FORBIDDEN)
            
        try:
            submission = ExamSubmission.objects.get(id=submission_id)
            serializer = DetailedSubmissionSerializer(submission)
            
            exam = submission.exam
            detailed_answers = []
            
            for section in exam.sections.all():
                for q in section.questions.all():
                    student_ans = submission.answers_json.get(str(q.id), "")
                    is_correct = False
                    
                    if q.question_type in ['MCQ', 'TF']:
                        is_correct = student_ans == q.correct_option
                    elif q.question_type == 'SHORT':
                        is_correct = q.correct_text_answer and student_ans.lower() == q.correct_text_answer.lower()
                    
                    detailed_answers.append({
                        "question_id": q.id,
                        "question_text": q.text,
                        "question_type": q.question_type,
                        "student_answer": student_ans,
                        "correct_answer": q.correct_option or q.correct_text_answer or "Manual Grade",
                        "is_correct": is_correct
                    })

            return Response({
                "submission": serializer.data,
                "detailed_answers": detailed_answers
            })
        except ExamSubmission.DoesNotExist:
            return Response({"error": "Submission not found."}, status=status.HTTP_404_NOT_FOUND)


class SubmissionReviewView(APIView):
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def get(self, request, submission_id):
        submission = get_object_or_404(
            ExamSubmission.objects.select_related(
                'exam', 'student', 'exam__course', 'exam__course__teacher'
            ),
            pk=submission_id
        )

        if request.user.role == 'teacher':
            if submission.exam.course.teacher_id != request.user.id:
                return Response(
                    {"error": "You cannot review submissions for this course."},
                    status=status.HTTP_403_FORBIDDEN
                )
        elif submission.student_id != request.user.id:
            return Response(
                {"error": "You can only review your own submissions."},
                status=status.HTTP_403_FORBIDDEN
            )

        answers = []
        max_score = 0
        questions = Question.objects.filter(
            section__exam=submission.exam
        ).select_related('section').order_by('section__order', 'id')

        for question in questions:
            section = question.section
            max_score += section.marks_per_question
            student_answer = str(
                submission.answers_json.get(str(question.id), '') or ''
            )
            correct_answer = question.correct_option or question.correct_text_answer or ''
            is_correct = False
            earned_score = None

            if question.question_type in ('MCQ', 'TF'):
                is_correct = student_answer == (question.correct_option or '')
            elif question.question_type == 'SHORT':
                is_correct = (
                    bool(question.correct_text_answer)
                    and student_answer.strip().casefold()
                    == question.correct_text_answer.strip().casefold()
                )

            if question.question_type != 'ESSAY':
                earned_score = (
                    section.marks_per_question
                    if is_correct
                    else -section.negative_marks if student_answer else 0
                )
            else:
                earned_score = submission.manual_grades_json.get(str(question.id))

            options = [
                {"id": label, "label": label, "text": getattr(question, f'option_{label.lower()}')}
                for label in ('A', 'B', 'C', 'D')
                if getattr(question, f'option_{label.lower()}')
            ]
            if question.question_type == 'MCQ' and question.correct_option:
                correct_text = next(
                    (option['text'] for option in options if option['id'] == question.correct_option),
                    ''
                )
                correct_answer = f"{question.correct_option}. {correct_text}".strip()

            answers.append({
                "question_id": question.id,
                "question_text": question.text,
                "question_type": question.question_type,
                "student_answer": student_answer,
                "correct_answer": correct_answer or (
                    "Manually graded" if question.question_type == 'ESSAY' else ""
                ),
                "is_correct": None if question.question_type == 'ESSAY' else is_correct,
                "score": earned_score,
                "max_score": section.marks_per_question,
                "options": options,
                "selected_option_id": student_answer,
                "correct_option_id": question.correct_option,
            })

        return Response({
            "exam_title": submission.exam.title,
            "student_name": submission.student.display_name or submission.student.username,
            "score": submission.score,
            "status": submission.status,
            "teacher_feedback": submission.teacher_feedback,
            "max_score": max_score,
            "answers": answers,
        })


# --- MANUAL GRADING ---
@api_view(['PATCH'])
@permission_classes([IsAuthenticated, IsPaymentActivated])
def grade_essay(request, submission_id):
    try:
        submission = ExamSubmission.objects.select_related(
            'exam__course__teacher'
        ).get(id=submission_id)
        if request.user.role != 'teacher':
            return Response({"error": "Only teachers can grade."}, status=status.HTTP_403_FORBIDDEN)

        if submission.exam.course.teacher_id != request.user.id:
            return Response(
                {"error": "You cannot grade submissions for this course."},
                status=status.HTTP_403_FORBIDDEN
            )

        if 'score' in request.data:
            return Response(
                {"error": "Overall scores cannot be overridden; objective questions are auto-graded."},
                status=status.HTTP_400_BAD_REQUEST
            )

        grades = request.data.get('grades', {})
        if not isinstance(grades, dict):
            return Response(
                {"grades": ["Essay grades must be an object keyed by question ID."]},
                status=status.HTTP_400_BAD_REQUEST
            )

        essay_questions = {
            str(question.id): question
            for question in Question.objects.filter(
                section__exam=submission.exam,
                question_type='ESSAY'
            ).select_related('section')
        }
        updated_grades = dict(submission.manual_grades_json or {})

        for question_id, value in grades.items():
            question = essay_questions.get(str(question_id))
            if question is None:
                return Response(
                    {"grades": [f"Question {question_id} is not an essay in this exam."]},
                    status=status.HTTP_400_BAD_REQUEST
                )
            try:
                numeric_score = float(value)
            except (TypeError, ValueError):
                return Response(
                    {"grades": [f"Grade for question {question_id} must be numeric."]},
                    status=status.HTTP_400_BAD_REQUEST
                )
            if (
                not math.isfinite(numeric_score)
                or numeric_score < 0
                or numeric_score > question.section.marks_per_question
            ):
                return Response(
                    {"grades": [
                        f"Grade for question {question_id} must be between 0 and "
                        f"{question.section.marks_per_question}."
                    ]},
                    status=status.HTTP_400_BAD_REQUEST
                )
            updated_grades[str(question.id)] = numeric_score

        if not grades and 'feedback' not in request.data:
            return Response(
                {"error": "Provide essay grades or feedback to save."},
                status=status.HTTP_400_BAD_REQUEST
            )
        feedback = request.data.get('feedback', submission.teacher_feedback or '')
        if not isinstance(feedback, str):
            return Response(
                {"feedback": ["Feedback must be text."]},
                status=status.HTTP_400_BAD_REQUEST
            )

        with transaction.atomic():
            submission.manual_grades_json = updated_grades
            submission.teacher_feedback = feedback
            submission.save(update_fields=['manual_grades_json', 'teacher_feedback'])
            recalculate_submission(submission)

        record_system_log(
            request.user,
            'essay_grading_saved',
            {
                'submission_id': submission.id,
                'question_ids': list(grades.keys()),
                'score': submission.score,
            },
        )
        return Response({
            "message": "Essay grading saved.",
            "score": submission.score,
            "status": submission.status,
            "is_passed": submission.is_passed,
        })
    except ExamSubmission.DoesNotExist:
        return Response({"error": "Submission not found"}, status=status.HTTP_404_NOT_FOUND)


class NotificationsView(generics.ListAPIView):
    serializer_class = NotificationSerializer
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def get_queryset(self):
        return Notification.objects.filter(recipient=self.request.user)


class NotificationReadView(APIView):
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def post(self, request, pk):
        notification = get_object_or_404(
            Notification,
            pk=pk,
            recipient=request.user,
        )
        if notification.read_at is None:
            notification.read_at = timezone.now()
            notification.save(update_fields=['read_at'])
        return Response({'read_at': notification.read_at})


class MarkNotificationsReadView(APIView):
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def post(self, request):
        Notification.objects.filter(
            recipient=request.user,
            read_at__isnull=True,
        ).update(read_at=timezone.now())
        return Response({'status': 'read'})


class CalendarEventsView(APIView):
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def get(self, request):
        events = CalendarEvent.objects.select_related('teacher', 'course')
        if request.user.role == 'teacher':
            events = events.filter(teacher=request.user)
        else:
            course_ids = Enrollment.objects.filter(
                student=request.user,
            ).values_list('course_id', flat=True)
            events = events.filter(Q(course__isnull=True) | Q(course_id__in=course_ids))
        return Response(CalendarEventSerializer(events, many=True).data)

    def post(self, request):
        if request.user.role != 'teacher':
            return Response({'error': 'Only teachers can create calendar events.'}, status=403)
        serializer = CalendarEventSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        course = serializer.validated_data.get('course')
        if course and course.teacher_id != request.user.id:
            return Response({'error': 'You can only schedule events for your own courses.'}, status=403)
        event = serializer.save(teacher=request.user)
        if course:
            recipients = User.objects.filter(
                role='student',
                payment_valid_until__gt=timezone.now(),
                enrollments__course=course,
            ).distinct()
        else:
            recipients = User.objects.filter(
                role='student',
                payment_valid_until__gt=timezone.now(),
            )
        create_notifications(
            recipients,
            f'New {event.get_event_type_display().lower()} scheduled',
            event.title,
            'calendar',
            '/student/hub',
        )
        return Response(
            CalendarEventSerializer(event, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


class AnnouncementsView(APIView):
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def get(self, request):
        announcements = Announcement.objects.select_related('teacher', 'course')
        if request.user.role == 'teacher':
            announcements = announcements.filter(teacher=request.user)
        else:
            course_ids = Enrollment.objects.filter(
                student=request.user,
            ).values_list('course_id', flat=True)
            announcements = announcements.filter(
                Q(course__isnull=True) | Q(course_id__in=course_ids)
            )
        return Response(
            AnnouncementSerializer(
                announcements,
                many=True,
                context={'request': request},
            ).data
        )

    def post(self, request):
        if request.user.role != 'teacher':
            return Response({'error': 'Only teachers can publish news.'}, status=403)
        serializer = AnnouncementSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        if not serializer.validated_data.get('content') and not serializer.validated_data.get('media'):
            return Response(
                {'content': 'Add text or attach an image/video.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        course = serializer.validated_data.get('course')
        if course and course.teacher_id != request.user.id:
            return Response({'error': 'You can only publish to your own courses.'}, status=403)
        announcement = serializer.save(teacher=request.user)
        if course:
            recipients = User.objects.filter(
                role='student',
                payment_valid_until__gt=timezone.now(),
                enrollments__course=course,
            ).distinct()
        else:
            recipients = User.objects.filter(
                role='student',
                payment_valid_until__gt=timezone.now(),
            )
        create_notifications(
            recipients,
            'New course news',
            announcement.title,
            'news',
            '/student/hub',
        )
        return Response(
            AnnouncementSerializer(announcement, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


class AnnouncementReadView(APIView):
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def post(self, request, pk):
        if request.user.role != 'student':
            return Response({'error': 'Only students can mark news as read.'}, status=403)
        announcement = get_object_or_404(Announcement, pk=pk)
        enrolled = announcement.course_id is None or Enrollment.objects.filter(
            student=request.user,
            course_id=announcement.course_id,
        ).exists()
        if not enrolled:
            return Response({'error': 'This news is not available to you.'}, status=403)
        _, created = AnnouncementRead.objects.get_or_create(
            announcement=announcement,
            student=request.user,
        )
        return Response({'read': True, 'newly_read': created})


class StudentFeedbackView(APIView):
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def get(self, request):
        feedback = StudentFeedback.objects.select_related('teacher', 'student', 'course')
        if request.user.role == 'teacher':
            feedback = feedback.filter(teacher=request.user)
        else:
            feedback = feedback.filter(student=request.user)
        return Response(StudentFeedbackSerializer(feedback, many=True).data)

    def post(self, request):
        if request.user.role != 'teacher':
            return Response({'error': 'Only teachers can send student feedback.'}, status=403)
        serializer = StudentFeedbackSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        student = serializer.validated_data['student']
        course = serializer.validated_data.get('course')
        if student.role != 'student':
            return Response({'student': 'Choose a student account.'}, status=400)
        if course and (
            course.teacher_id != request.user.id
            or not Enrollment.objects.filter(student=student, course=course).exists()
        ):
            return Response(
                {'course': 'Choose one of your courses in which this student is enrolled.'},
                status=400,
            )
        feedback = serializer.save(teacher=request.user)
        create_notifications(
            [student],
            'New teacher feedback',
            feedback.title,
            'feedback',
            '/student/hub',
        )
        return Response(
            StudentFeedbackSerializer(feedback).data,
            status=status.HTTP_201_CREATED,
        )


class StudentFeedbackReadView(APIView):
    permission_classes = [IsAuthenticated, IsPaymentActivated]

    def post(self, request, pk):
        if request.user.role != 'student':
            return Response({'error': 'Only students can mark feedback as read.'}, status=403)
        feedback = get_object_or_404(StudentFeedback, pk=pk, student=request.user)
        if feedback.read_at is None:
            feedback.read_at = timezone.now()
            feedback.save(update_fields=['read_at'])
            create_notifications(
                [feedback.teacher],
                'Feedback read',
                f'{request.user.display_name or request.user.username} read "{feedback.title}".',
                'feedback',
                '/teacher/hub',
            )
        return Response({'read_at': feedback.read_at})


class QuestionBankView(generics.ListCreateAPIView):
    serializer_class = QuestionBankEntrySerializer
    permission_classes = [IsAuthenticated, IsTeacher, IsPaymentActivated]

    def get_queryset(self):
        return QuestionBankEntry.objects.filter(teacher=self.request.user)

    def perform_create(self, serializer):
        serializer.save(teacher=self.request.user)


class QuestionBankDetailView(generics.DestroyAPIView):
    serializer_class = QuestionBankEntrySerializer
    permission_classes = [IsAuthenticated, IsTeacher, IsPaymentActivated]

    def get_queryset(self):
        return QuestionBankEntry.objects.filter(teacher=self.request.user)


class ReuseBankQuestionView(APIView):
    permission_classes = [IsAuthenticated, IsTeacher, IsPaymentActivated]

    def post(self, request, pk):
        entry = get_object_or_404(QuestionBankEntry, pk=pk, teacher=request.user)
        section = get_object_or_404(
            ExamSection.objects.select_related('exam__course'),
            pk=request.data.get('section'),
        )
        if section.exam.course.teacher_id != request.user.id:
            return Response({'error': 'You can only add questions to your own exams.'}, status=403)
        values = question_bank_values(entry)
        question = Question.objects.create(section=section, **values)
        with transaction.atomic():
            QuestionBankEntry.objects.update_or_create(
                source_question=question,
                defaults={'teacher': request.user, **values},
            )
        return Response(
            QuestionSerializer(question).data,
            status=status.HTTP_201_CREATED,
        )