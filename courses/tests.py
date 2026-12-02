from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User
from .models import (
    Course,
    Enrollment,
    Exam,
    ExamSection,
    ExamSubmission,
    Material,
    MaterialView,
    Question,
    Announcement,
    CalendarEvent,
    Notification,
    AnnouncementRead,
    StudentFeedback,
)


class PublicHomepageStatsTests(APITestCase):
    def test_stats_are_public_and_count_live_records(self):
        teacher = User.objects.create_user(
            username='stats-teacher',
            password='TeacherPass123!',
            role='teacher',
        )
        student = User.objects.create_user(
            username='stats-student',
            password='StudentPass123!',
            role='student',
        )
        blocked_student = User.objects.create_user(
            username='blocked-stats-student',
            password='StudentPass123!',
            role='student',
            is_blocked=True,
        )
        first_course = Course.objects.create(
            title='First course',
            teacher=teacher,
            jitsi_room_name='stats-first-course',
        )
        second_course = Course.objects.create(
            title='Second course',
            teacher=teacher,
            jitsi_room_name='stats-second-course',
        )
        Enrollment.objects.create(student=student, course=first_course)
        Enrollment.objects.create(student=student, course=second_course)
        Enrollment.objects.create(student=blocked_student, course=first_course)
        Exam.objects.create(
            title='Published exam',
            course=first_course,
            is_published=True,
        )
        Exam.objects.create(title='Draft exam', course=second_course)

        response = self.client.get(reverse('public-homepage-stats'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {
            'students': 1,
            'courses': 2,
            'exams': 1,
        })


class SubmissionReviewTests(APITestCase):
    def setUp(self):
        self.teacher = User.objects.create_user(
            username='reviewteacher', password='TeacherPass123!', role='teacher'
        )
        self.other_teacher = User.objects.create_user(
            username='otherteacher', password='TeacherPass123!', role='teacher'
        )
        self.student = User.objects.create_user(
            username='reviewstudent', password='StudentPass123!', role='student'
        )
        self.other_student = User.objects.create_user(
            username='otherstudent', password='StudentPass123!', role='student'
        )
        for student in (self.student, self.other_student):
            student.payment_valid_until = timezone.now() + timedelta(days=30)
            student.save(
                update_fields=['payment_valid_until'],
            )
        self.course = Course.objects.create(
            title='Review course',
            teacher=self.teacher,
            jitsi_room_name='review-room',
        )
        self.exam = Exam.objects.create(title='Review exam', course=self.course)
        section = ExamSection.objects.create(
            exam=self.exam, title='Section 1', marks_per_question=2
        )
        self.question = Question.objects.create(
            section=section,
            text='Select B',
            question_type='MCQ',
            option_a='First',
            option_b='Second',
            correct_option='B',
        )
        self.submission = ExamSubmission.objects.create(
            exam=self.exam,
            student=self.student,
            answers_json={str(self.question.id): 'B'},
            score=100,
            is_passed=True,
            status='GRADED',
        )
        self.review_url = reverse(
            'submission-review',
            kwargs={'submission_id': self.submission.id},
        )

    def test_student_can_review_own_answers(self):
        self.client.force_authenticate(self.student)

        response = self.client.get(self.review_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['exam_title'], self.exam.title)
        self.assertEqual(response.data['answers'][0]['student_answer'], 'B')
        self.assertEqual(response.data['answers'][0]['correct_option_id'], 'B')
        self.assertEqual(response.data['answers'][0]['score'], 2)

    def test_student_cannot_review_another_students_answers(self):
        self.client.force_authenticate(self.other_student)

        response = self.client.get(self.review_url)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_student_dashboard_submissions_include_class_average(self):
        ExamSubmission.objects.create(
            exam=self.exam,
            student=self.other_student,
            score=25,
            status='PENDING',
        )
        self.client.force_authenticate(self.student)

        response = self.client.get(reverse('my-submissions'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data[0]['exam_title'], self.exam.title)
        self.assertEqual(response.data[0]['class_average'], 100)

    def test_teacher_dashboard_exam_analytics_are_scoped_and_graded(self):
        ExamSubmission.objects.create(
            exam=self.exam,
            student=self.other_student,
            score=25,
            status='PENDING',
        )
        other_course = Course.objects.create(
            title='Other course',
            teacher=self.other_teacher,
            jitsi_room_name='other-dashboard-room',
        )
        Exam.objects.create(title='Other exam', course=other_course)
        self.client.force_authenticate(self.teacher)

        response = self.client.get(reverse('teacher-exam-analytics'))
        users_response = self.client.get(reverse('all-users'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['average_student_score'], 100)
        self.assertEqual(response.data[0]['passed_submissions'], 1)
        self.assertEqual(response.data[0]['failed_submissions'], 0)
        self.assertEqual(users_response.status_code, status.HTTP_200_OK)
        self.assertTrue(all('date_joined' in user for user in users_response.data))

    def test_student_material_view_is_included_in_course_payload(self):
        material = Material.objects.create(
            course=self.course,
            title='Dashboard material',
            file=SimpleUploadedFile('dashboard.txt', b'Dashboard analytics'),
        )
        self.addCleanup(material.file.delete, save=False)
        Enrollment.objects.create(student=self.student, course=self.course)
        self.client.force_authenticate(self.student)

        before_view = self.client.get(reverse('my-courses'))
        self.assertFalse(before_view.data[0]['materials'][0]['is_viewed'])

        material_response = self.client.get(
            reverse('material-file', kwargs={'pk': material.id})
        )
        try:
            self.assertEqual(material_response.status_code, status.HTTP_200_OK)
            self.assertTrue(
                MaterialView.objects.filter(
                    student=self.student,
                    material=material,
                ).exists()
            )
        finally:
            material_response.close()

        after_view = self.client.get(reverse('my-courses'))
        self.assertTrue(after_view.data[0]['materials'][0]['is_viewed'])

    def test_student_exam_payload_does_not_expose_answer_key(self):
        self.exam.is_published = True
        self.exam.save(update_fields=['is_published'])
        Enrollment.objects.create(student=self.student, course=self.course)
        self.client.force_authenticate(self.student)

        response = self.client.get(reverse('my-exams'))

        question_data = response.data[0]['sections'][0]['questions'][0]
        self.assertNotIn('correct_option', question_data)
        self.assertNotIn('correct_text_answer', question_data)

    def test_multiple_choice_and_true_false_are_automatically_graded(self):
        self.submission.delete()
        true_false = Question.objects.create(
            section=self.question.section,
            text='This statement is true',
            question_type='TF',
            correct_option='True',
        )
        self.client.force_authenticate(self.student)

        response = self.client.post(
            reverse('submit-exam', kwargs={'exam_id': self.exam.id}),
            {
                'answers': {
                    str(self.question.id): 'B',
                    str(true_false.id): 'True',
                },
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['score'], 100)
        self.assertEqual(response.data['status'], 'GRADED')

    def test_course_teacher_can_review_but_other_teacher_cannot(self):
        self.client.force_authenticate(self.teacher)
        self.assertEqual(self.client.get(self.review_url).status_code, status.HTTP_200_OK)

        self.client.force_authenticate(self.other_teacher)
        self.assertEqual(
            self.client.get(self.review_url).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_objective_answer_key_edit_regrades_existing_submissions(self):
        self.client.force_authenticate(self.teacher)

        response = self.client.patch(
            reverse('question-detail', kwargs={'pk': self.question.id}),
            {'correct_option': 'A'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.score, 0)

        self.client.patch(
            reverse('question-detail', kwargs={'pk': self.question.id}),
            {'correct_option': 'B'},
            format='json',
        )
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.score, 100)

    def test_teacher_can_grade_essays_but_not_objective_questions(self):
        essay = Question.objects.create(
            section=self.question.section,
            text='Explain your answer',
            question_type='ESSAY',
        )
        self.submission.answers_json[str(essay.id)] = 'An explanation'
        self.submission.status = 'PENDING'
        self.submission.save(update_fields=['answers_json', 'status'])
        self.client.force_authenticate(self.teacher)

        invalid_response = self.client.patch(
            reverse('grade-essay', kwargs={'submission_id': self.submission.id}),
            {'grades': {str(self.question.id): 2}},
            format='json',
        )
        self.assertEqual(invalid_response.status_code, status.HTTP_400_BAD_REQUEST)

        response = self.client.patch(
            reverse('grade-essay', kwargs={'submission_id': self.submission.id}),
            {'grades': {str(essay.id): 1.5}, 'feedback': 'Good work'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.score, 87.5)
        self.assertEqual(self.submission.status, 'GRADED')
        self.assertEqual(self.submission.teacher_feedback, 'Good work')


class OptionalExamScheduleTests(APITestCase):
    def test_exam_can_be_created_without_a_publish_schedule(self):
        teacher = User.objects.create_user(
            username='examteacher', password='TeacherPass123!', role='teacher'
        )
        course = Course.objects.create(
            title='Unscheduled course',
            teacher=teacher,
            jitsi_room_name='unscheduled-room',
        )
        self.client.force_authenticate(teacher)

        response = self.client.post(
            reverse('create-exam'),
            {
                'course': course.id,
                'title': 'No schedule',
                'duration_minutes': 30,
                'passing_score': 50,
                'publish_at': None,
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(response.data['publish_at'])

    def test_scheduled_exam_is_added_to_the_student_calendar(self):
        teacher = User.objects.create_user(
            username='scheduledteacher', password='TeacherPass123!', role='teacher'
        )
        student = User.objects.create_user(
            username='scheduledstudent',
            password='StudentPass123!',
            role='student',
            payment_valid_until=timezone.now() + timedelta(days=30),
        )
        course = Course.objects.create(
            title='Scheduled course',
            teacher=teacher,
            jitsi_room_name='scheduled-course-room',
        )
        Enrollment.objects.create(student=student, course=course)
        publish_at = timezone.now() + timedelta(days=2)
        self.client.force_authenticate(teacher)

        response = self.client.post(
            reverse('create-exam'),
            {
                'course': course.id,
                'title': 'Scheduled exam',
                'duration_minutes': 30,
                'passing_score': 50,
                'publish_at': publish_at.isoformat(),
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        event = CalendarEvent.objects.get(exam_id=response.data['id'])
        self.assertEqual(event.title, 'Scheduled exam')
        self.assertEqual(event.event_type, 'exam')
        self.assertTrue(Notification.objects.filter(recipient=student, category='calendar').exists())


class AcademicHubTests(APITestCase):
    def setUp(self):
        self.teacher = User.objects.create_user(
            username='hubteacher', password='TeacherPass123!', role='teacher'
        )
        self.other_teacher = User.objects.create_user(
            username='hubotherteacher', password='TeacherPass123!', role='teacher'
        )
        self.student = User.objects.create_user(
            username='hubstudent', password='StudentPass123!', role='student',
            payment_valid_until=timezone.now() + timedelta(days=30),
        )
        self.other_student = User.objects.create_user(
            username='huboutsider', password='StudentPass123!', role='student',
            payment_valid_until=timezone.now() + timedelta(days=30),
        )
        self.course = Course.objects.create(
            title='Hub course',
            teacher=self.teacher,
            jitsi_room_name='hub-course-room',
        )
        self.other_course = Course.objects.create(
            title='Private course',
            teacher=self.other_teacher,
            jitsi_room_name='hub-private-room',
        )
        Enrollment.objects.create(student=self.student, course=self.course)

    def test_scheduled_event_is_visible_to_enrolled_students_and_notifies_them(self):
        self.client.force_authenticate(self.teacher)
        response = self.client.post(
            reverse('calendar-events'),
            {
                'course': self.course.id,
                'title': 'Next class',
                'description': 'Bring your notes.',
                'event_type': 'course',
                'starts_at': (timezone.now() + timedelta(days=1)).isoformat(),
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(CalendarEvent.objects.count(), 1)
        self.assertEqual(Notification.objects.filter(recipient=self.student).count(), 1)
        self.assertFalse(Notification.objects.filter(recipient=self.other_student).exists())

        self.client.force_authenticate(self.student)
        events_response = self.client.get(reverse('calendar-events'))
        self.assertEqual(events_response.status_code, status.HTTP_200_OK)
        self.assertEqual([event['title'] for event in events_response.data], ['Next class'])

    def test_news_and_feedback_are_readable_only_by_the_intended_students(self):
        self.client.force_authenticate(self.teacher)
        news_response = self.client.post(
            reverse('announcements'),
            {'course': self.course.id, 'title': 'Course update', 'content': 'Read chapter two.'},
            format='json',
        )
        feedback_response = self.client.post(
            reverse('student-feedback'),
            {
                'student': self.student.id,
                'course': self.course.id,
                'title': 'Good progress',
                'message': 'Keep up the good work.',
            },
            format='json',
        )

        self.assertEqual(news_response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(feedback_response.status_code, status.HTTP_201_CREATED)

        self.client.force_authenticate(self.other_student)
        self.assertEqual(self.client.get(reverse('announcements')).data, [])
        self.assertEqual(self.client.get(reverse('student-feedback')).data, [])

        self.client.force_authenticate(self.student)
        news = self.client.get(reverse('announcements')).data[0]
        feedback = self.client.get(reverse('student-feedback')).data[0]
        self.assertEqual(news['title'], 'Course update')
        self.assertEqual(feedback['title'], 'Good progress')
        self.assertEqual(
            self.client.post(reverse('announcement-read', kwargs={'pk': news['id']})).status_code,
            status.HTTP_200_OK,
        )
        self.assertTrue(AnnouncementRead.objects.filter(student=self.student).exists())
        self.assertEqual(
            self.client.post(reverse('student-feedback-read', kwargs={'pk': feedback['id']})).status_code,
            status.HTTP_200_OK,
        )
        feedback_item = StudentFeedback.objects.get(pk=feedback['id'])
        self.assertIsNotNone(feedback_item.read_at)

    def test_news_accepts_image_uploads_and_returns_a_browser_url(self):
        self.client.force_authenticate(self.teacher)
        response = self.client.post(
            reverse('announcements'),
            {
                'title': 'Image update',
                'media': SimpleUploadedFile(
                    'update.png',
                    b'image payload',
                    content_type='image/png',
                ),
            },
            format='multipart',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(response.data['media'].startswith('http://testserver/media/'))
        announcement = Announcement.objects.get(pk=response.data['id'])
        self.addCleanup(announcement.media.delete, save=False)

    def test_created_questions_are_saved_and_can_be_reused_in_another_exam(self):
        exam = Exam.objects.create(title='First exam', course=self.course)
        section = ExamSection.objects.create(exam=exam, title='First section')
        self.client.force_authenticate(self.teacher)

        create_response = self.client.post(
            reverse('create-question'),
            {
                'section': section.id,
                'question_type': 'MCQ',
                'text': 'Which answer is correct?',
                'option_a': 'A',
                'option_b': 'B',
                'correct_option': 'B',
            },
            format='json',
        )
        self.assertEqual(create_response.status_code, status.HTTP_201_CREATED)
        entries = self.client.get(reverse('question-bank'))
        self.assertEqual(len(entries.data), 1)

        second_exam = Exam.objects.create(title='Second exam', course=self.course)
        second_section = ExamSection.objects.create(exam=second_exam, title='Reused section')
        reuse_response = self.client.post(
            reverse('question-bank-reuse', kwargs={'pk': entries.data[0]['id']}),
            {'section': second_section.id},
            format='json',
        )
        self.assertEqual(reuse_response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(reuse_response.data['text'], 'Which answer is correct?')
        self.assertEqual(Question.objects.filter(section=second_section).count(), 1)
        self.assertEqual(self.client.get(reverse('question-bank')).data.__len__(), 2)
