import json
import urllib.error
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

from django.test import override_settings
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from .models import (
    PaymentBankAccount,
    PaymentSubmission,
    SystemAuditLog,
    SystemSettings,
    User,
    UserSession,
)
from .ai_context import extract_pdf_text
from courses.models import Course, Enrollment, Material


class TeacherStudentManagementTests(APITestCase):
    def setUp(self):
        self.teacher = User.objects.create_user(
            username='manageteacher', password='TeacherPass123!', role='teacher'
        )
        self.student = User.objects.create_user(
            username='managedstudent',
            password='StudentPass123!',
            role='student',
            display_name='Managed Student',
        )
        self.client.force_authenticate(self.teacher)

    def test_teacher_can_create_student(self):
        response = self.client.post(
            reverse('create-student'),
            {
                'username': 'newstudent',
                'password': 'InitialPass123!',
                'display_name': 'New Student',
                'email': 'newstudent@example.com',
                'role': 'teacher',
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        student = User.objects.get(username='newstudent')
        self.assertEqual(student.role, 'student')
        self.assertTrue(student.check_password('InitialPass123!'))

    def test_teacher_can_edit_student_but_cannot_change_role(self):
        response = self.client.patch(
            reverse('user-detail', kwargs={'pk': self.student.id}),
            {'display_name': 'Updated Student', 'role': 'teacher'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.student.refresh_from_db()
        self.assertEqual(self.student.display_name, 'Updated Student')
        self.assertEqual(self.student.role, 'student')

    def test_teacher_can_regenerate_student_password(self):
        response = self.client.post(
            reverse('regenerate-student-password', kwargs={'pk': self.student.id})
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        password = response.data['temporary_password']
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(password))
        self.assertFalse(self.student.check_password('StudentPass123!'))

    def test_student_cannot_create_or_regenerate_passwords(self):
        self.client.force_authenticate(self.student)

        create_response = self.client.post(
            reverse('create-student'),
            {'username': 'notallowed', 'password': 'InitialPass123!'},
            format='json',
        )
        reset_response = self.client.post(
            reverse('regenerate-student-password', kwargs={'pk': self.student.id})
        )
        settings_response = self.client.get(reverse('system-settings'))

        self.assertEqual(create_response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(reset_response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(settings_response.status_code, status.HTTP_403_FORBIDDEN)

    def test_student_login_lock_blocks_new_logins_but_keeps_existing_sessions(self):
        self.client.force_authenticate(user=None)
        student_login = self.client.post(
            reverse('token_obtain_pair'),
            {'username': self.student.username, 'password': 'StudentPass123!'},
            format='json',
        )
        self.assertEqual(student_login.status_code, status.HTTP_200_OK)

        self.client.force_authenticate(self.teacher)
        lock_response = self.client.patch(
            reverse('system-settings'),
            {
                'students_login_locked': True,
                'maintenance_message': 'Classes are paused for maintenance.',
                'idle_timeout_minutes': 10,
            },
            format='json',
        )
        self.assertEqual(lock_response.status_code, status.HTTP_200_OK)
        self.assertTrue(SystemSettings.get_solo().students_login_locked)
        self.assertEqual(SystemSettings.get_solo().idle_timeout_minutes, 10)
        self.assertTrue(
            SystemAuditLog.objects.filter(action='system_settings_updated').exists()
        )

        self.client.force_authenticate(user=None)
        denied_login = self.client.post(
            reverse('token_obtain_pair'),
            {'username': self.student.username, 'password': 'StudentPass123!'},
            format='json',
        )
        teacher_login = self.client.post(
            reverse('token_obtain_pair'),
            {'username': self.teacher.username, 'password': 'TeacherPass123!'},
            format='json',
        )
        self.assertEqual(denied_login.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(
            denied_login.data['detail'],
            'Classes are paused for maintenance.',
        )
        self.assertEqual(teacher_login.status_code, status.HTTP_200_OK)

        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {student_login.data['access']}"
        )
        existing_session_response = self.client.get(reverse('profile'))
        self.assertEqual(
            existing_session_response.status_code,
            status.HTTP_200_OK,
        )

    def test_idle_access_token_expires_after_configured_inactivity(self):
        self.client.force_authenticate(user=None)
        login = self.client.post(
            reverse('token_obtain_pair'),
            {'username': self.student.username, 'password': 'StudentPass123!'},
            format='json',
        )
        self.assertEqual(login.status_code, status.HTTP_200_OK)
        session_id = login.data['session_id']
        UserSession.objects.filter(session_id=session_id).update(
            last_activity=timezone.now() - timedelta(minutes=31)
        )
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {login.data['access']}"
        )

        response = self.client.get(reverse('profile'))

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertIn('inactivity', response.data['detail'])
        self.assertFalse(UserSession.objects.filter(session_id=session_id).exists())
        self.assertTrue(
            SystemAuditLog.objects.filter(action='session_expired').exists()
        )

    def test_logout_ends_the_server_session(self):
        self.client.force_authenticate(user=None)
        login = self.client.post(
            reverse('token_obtain_pair'),
            {'username': self.student.username, 'password': 'StudentPass123!'},
            format='json',
        )
        session_id = login.data['session_id']
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {login.data['access']}"
        )

        response = self.client.post(reverse('logout'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(UserSession.objects.filter(session_id=session_id).exists())
        self.assertTrue(SystemAuditLog.objects.filter(action='logout').exists())

    def test_idle_refresh_token_is_rejected_after_configured_inactivity(self):
        self.client.force_authenticate(user=None)
        login = self.client.post(
            reverse('token_obtain_pair'),
            {'username': self.student.username, 'password': 'StudentPass123!'},
            format='json',
        )
        session_id = login.data['session_id']
        UserSession.objects.filter(session_id=session_id).update(
            last_activity=timezone.now() - timedelta(minutes=31)
        )

        response = self.client.post(
            reverse('token_refresh'),
            {'refresh': login.data['refresh']},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertFalse(UserSession.objects.filter(session_id=session_id).exists())


class StudentPaymentActivationTests(APITestCase):
    def setUp(self):
        self.teacher = User.objects.create_user(
            username='paymentteacher',
            password='TeacherPass123!',
            role='teacher',
        )
        self.student = User.objects.create_user(
            username='paymentstudent',
            password='StudentPass123!',
            role='student',
            display_name='Payment Student',
        )
        self.bank_account = PaymentBankAccount.objects.create(
            bank_name='Example Bank',
            account_holder='School Account',
            account_number='100200300',
            created_by=self.teacher,
        )

    def tearDown(self):
        for payment in PaymentSubmission.objects.all():
            payment.receipt.delete(save=False)
        for material in Material.objects.filter(title='Access controlled material'):
            material.file.delete(save=False)
        super().tearDown()

    def make_payment_data(self, reference):
        return {
            'bank_account': str(self.bank_account.id),
            'transaction_reference': reference,
            'receipt': SimpleUploadedFile(
                f'{reference}.pdf',
                b'%PDF-1.4 sample receipt',
                content_type='application/pdf',
            ),
        }

    def test_student_must_submit_payment_before_accessing_courses(self):
        self.client.force_authenticate(self.student)
        portal = self.client.get(reverse('payment-portal'))
        self.assertEqual(portal.status_code, status.HTTP_200_OK)
        self.assertEqual(portal.data['activation_fee'], '100.00')
        self.assertEqual(portal.data['period_count'], 1)
        self.assertEqual(portal.data['period_unit'], 'MONTHS')
        self.assertFalse(portal.data['is_activated'])

        payment = self.client.post(
            reverse('payment-submissions'),
            self.make_payment_data('REF-PENDING-1'),
            format='multipart',
        )
        self.assertEqual(payment.status_code, status.HTTP_201_CREATED)
        self.assertEqual(payment.data['status'], PaymentSubmission.Status.PENDING)
        self.assertNotIn('/media/', payment.data['receipt_endpoint'])
        receipt_response = self.client.get(
            reverse('payment-receipt', kwargs={'pk': payment.data['id']})
        )
        try:
            self.assertEqual(receipt_response.status_code, status.HTTP_200_OK)
            self.assertEqual(receipt_response['Content-Type'], 'application/pdf')
            self.assertEqual(receipt_response['X-Content-Type-Options'], 'nosniff')
        finally:
            receipt_response.close()
        self.assertEqual(
            self.client.get(reverse('my-courses')).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_teacher_rejection_reason_and_approval_control_student_access(self):
        self.client.force_authenticate(self.student)
        rejected_candidate = self.client.post(
            reverse('payment-submissions'),
            self.make_payment_data('REF-REJECT-1'),
            format='multipart',
        )
        payment_id = rejected_candidate.data['id']

        self.client.force_authenticate(self.teacher)
        missing_reason = self.client.patch(
            reverse('payment-review-detail', kwargs={'pk': payment_id}),
            {'status': PaymentSubmission.Status.REJECTED},
            format='json',
        )
        self.assertEqual(missing_reason.status_code, status.HTTP_400_BAD_REQUEST)
        rejected = self.client.patch(
            reverse('payment-review-detail', kwargs={'pk': payment_id}),
            {
                'status': PaymentSubmission.Status.REJECTED,
                'rejection_reason': 'The receipt does not show the transfer reference.',
            },
            format='json',
        )
        self.assertEqual(rejected.status_code, status.HTTP_200_OK)
        history = self.client.get(f"{reverse('payment-reviews')}?status=ALL")
        pending = self.client.get(
            f"{reverse('payment-reviews')}?status={PaymentSubmission.Status.PENDING}"
        )
        rejected_history = self.client.get(
            f"{reverse('payment-reviews')}?status={PaymentSubmission.Status.REJECTED}"
        )
        self.assertEqual(len(history.data), 1)
        self.assertEqual(history.data[0]['status'], PaymentSubmission.Status.REJECTED)
        self.assertEqual(pending.data, [])
        self.assertEqual(len(rejected_history.data), 1)

        self.client.force_authenticate(self.student)
        portal = self.client.get(reverse('payment-portal'))
        self.assertEqual(
            portal.data['payments'][0]['rejection_reason'],
            'The receipt does not show the transfer reference.',
        )
        replacement = self.client.post(
            reverse('payment-submissions'),
            self.make_payment_data('REF-APPROVE-2'),
            format='multipart',
        )
        self.assertEqual(replacement.status_code, status.HTTP_201_CREATED)

        self.client.force_authenticate(self.teacher)
        approved = self.client.patch(
            reverse(
                'payment-review-detail',
                kwargs={'pk': replacement.data['id']},
            ),
            {'status': PaymentSubmission.Status.APPROVED},
            format='json',
        )
        self.assertEqual(approved.status_code, status.HTTP_200_OK)
        history = self.client.get(f"{reverse('payment-reviews')}?status=ALL")
        verified = self.client.get(
            f"{reverse('payment-reviews')}?status={PaymentSubmission.Status.APPROVED}"
        )
        self.assertEqual(
            {payment['status'] for payment in history.data},
            {PaymentSubmission.Status.APPROVED, PaymentSubmission.Status.REJECTED},
        )
        self.assertEqual(len(verified.data), 1)

        self.student.refresh_from_db()
        self.client.force_authenticate(self.student)
        portal = self.client.get(reverse('payment-portal'))
        self.assertTrue(portal.data['is_activated'])
        self.assertEqual(
            {payment['status'] for payment in portal.data['payments']},
            {PaymentSubmission.Status.APPROVED, PaymentSubmission.Status.REJECTED},
        )
        self.assertEqual(
            self.client.get(reverse('my-courses')).status_code,
            status.HTTP_200_OK,
        )

    def test_teacher_can_change_activation_fee_and_add_bank_account(self):
        self.client.force_authenticate(self.teacher)
        fee_response = self.client.patch(
            reverse('payment-settings'),
            {
                'activation_fee': '125.50',
                'activation_period_count': 7,
                'activation_period_unit': 'DAYS',
            },
            format='json',
        )
        account_response = self.client.post(
            reverse('payment-bank-accounts'),
            {
                'bank_name': 'New Bank',
                'account_holder': 'School Office',
                'account_number': '400500600',
                'branch_name': 'Central',
                'instructions': 'Use student name as reference.',
            },
            format='json',
        )

        self.assertEqual(fee_response.status_code, status.HTTP_200_OK)
        self.assertEqual(fee_response.data['activation_fee'], '125.50')
        self.assertEqual(fee_response.data['activation_period_count'], 7)
        self.assertEqual(fee_response.data['activation_period_unit'], 'DAYS')
        self.assertEqual(account_response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(PaymentBankAccount.objects.count(), 2)

    def test_expired_period_blocks_courses_and_early_renewal_extends_existing_access(self):
        self.student.payment_valid_until = timezone.now() - timedelta(minutes=1)
        self.student.save(update_fields=['payment_valid_until'])
        self.client.force_authenticate(self.student)
        self.assertEqual(
            self.client.get(reverse('my-courses')).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertFalse(self.client.get(reverse('payment-portal')).data['is_activated'])

        paid_until = timezone.now() + timedelta(days=12)
        self.student.payment_valid_until = paid_until
        self.student.save(update_fields=['payment_valid_until'])
        payment_response = self.client.post(
            reverse('payment-submissions'),
            self.make_payment_data('REF-RENEWAL-1'),
            format='multipart',
        )
        self.assertEqual(payment_response.status_code, status.HTTP_201_CREATED)

        self.client.force_authenticate(self.teacher)
        approval = self.client.patch(
            reverse(
                'payment-review-detail',
                kwargs={'pk': payment_response.data['id']},
            ),
            {'status': PaymentSubmission.Status.APPROVED},
            format='json',
        )

        self.assertEqual(approval.status_code, status.HTTP_200_OK)
        self.assertEqual(approval.data['period_count'], 1)
        self.assertEqual(approval.data['period_unit'], 'MONTHS')
        self.assertEqual(
            datetime.fromisoformat(approval.data['valid_from']),
            paid_until,
        )
        self.assertGreater(
            datetime.fromisoformat(approval.data['valid_until']),
            paid_until,
        )

    def test_course_material_requires_active_payment_and_enrollment(self):
        course = Course.objects.create(
            title='Access controlled course',
            teacher=self.teacher,
            jitsi_room_name='payment-gated-room',
        )
        material = Material.objects.create(
            course=course,
            title='Access controlled material',
            file=SimpleUploadedFile(
                'lesson.txt',
                b'Private course material',
                content_type='text/plain',
            ),
        )
        self.client.force_authenticate(self.student)
        file_url = reverse('material-file', kwargs={'pk': material.id})
        self.assertEqual(self.client.get(file_url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.client.get(f'/media/{material.file.name}').status_code,
            status.HTTP_404_NOT_FOUND,
        )

        self.student.payment_valid_until = timezone.now() + timedelta(days=1)
        self.student.save(update_fields=['payment_valid_until'])
        self.assertEqual(self.client.get(file_url).status_code, status.HTTP_403_FORBIDDEN)
        Enrollment.objects.create(student=self.student, course=course)
        response = self.client.get(file_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(b''.join(response.streaming_content), b'Private course material')


class GroqAssistantTests(APITestCase):
    def setUp(self):
        self.teacher = User.objects.create_user(
            username='groqteacher',
            password='TeacherPass123!',
            role='teacher',
        )
        self.student = User.objects.create_user(
            username='groqstudent',
            password='StudentPass123!',
            role='student',
        )
        self.url = reverse('groq-assistant')
        self.payload = {
            'tool': 'exam_draft',
            'messages': [
                {'role': 'user', 'content': 'Draft a short algebra quiz for grade 8.'},
            ],
        }

    @patch('accounts.ai_context.PdfReader')
    def test_pdf_material_text_is_extracted(self, mock_pdf_reader):
        course = Course.objects.create(
            title='Biology',
            teacher=self.teacher,
            jitsi_room_name='groq-pdf-extraction-room',
        )
        material = Material.objects.create(
            course=course,
            title='Cell structure',
            file=SimpleUploadedFile('cells.pdf', b'PDF placeholder'),
        )
        self.addCleanup(material.file.delete, save=False)
        page = MagicMock()
        page.extract_text.return_value = 'Cell membranes control transport.'
        reader = mock_pdf_reader.return_value
        reader.is_encrypted = False
        reader.pages = [page]

        extracted_text = extract_pdf_text(material)

        self.assertEqual(extracted_text, 'Cell membranes control transport.')
        page.extract_text.assert_called_once_with()

    @override_settings(GROQ_API_KEY='server-test-key')
    @patch('accounts.views.urllib.request.urlopen')
    def test_teacher_can_use_exam_draft_tool(self, mock_urlopen):
        upstream_response = MagicMock()
        upstream_response.__enter__.return_value.read.return_value = json.dumps({
            'choices': [{'message': {'content': 'Draft quiz content'}}],
        }).encode('utf-8')
        mock_urlopen.return_value = upstream_response
        self.client.force_authenticate(self.teacher)

        response = self.client.post(self.url, self.payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['reply'], 'Draft quiz content')
        self.assertNotIn('server-test-key', response.content.decode('utf-8'))
        upstream_request = mock_urlopen.call_args.args[0]
        request_payload = json.loads(upstream_request.data.decode('utf-8'))
        self.assertEqual(request_payload['messages'][-1]['content'], self.payload['messages'][0]['content'])
        self.assertIn('draft assessment', request_payload['messages'][0]['content'])

    def test_student_cannot_use_teacher_generation_tools(self):
        self.client.force_authenticate(self.student)

        response = self.client.post(self.url, self.payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    @override_settings(GROQ_API_KEY='server-test-key')
    @patch('accounts.views.urllib.request.urlopen')
    def test_student_can_use_study_chat(self, mock_urlopen):
        upstream_response = MagicMock()
        upstream_response.__enter__.return_value.read.return_value = json.dumps({
            'choices': [{'message': {'content': 'Here is an explanation.'}}],
        }).encode('utf-8')
        mock_urlopen.return_value = upstream_response
        self.client.force_authenticate(self.student)

        response = self.client.post(
            self.url,
            {
                'tool': 'chat',
                'messages': [
                    {'role': 'user', 'content': 'Explain fractions to me.'},
                ],
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['reply'], 'Here is an explanation.')
        request_payload = json.loads(mock_urlopen.call_args.args[0].data.decode('utf-8'))
        self.assertIn('study assistant', request_payload['messages'][0]['content'])

    @override_settings(GROQ_API_KEY='server-test-key')
    @patch('accounts.views.urllib.request.urlopen')
    @patch('accounts.ai_context.extract_pdf_text')
    def test_student_chat_uses_only_active_enrolled_course_materials(
        self,
        mock_extract_pdf_text,
        mock_urlopen,
    ):
        course = Course.objects.create(
            title='Biology',
            teacher=self.teacher,
            jitsi_room_name='groq-biology-room',
        )
        material = Material.objects.create(
            course=course,
            title='Cell structure',
            file=SimpleUploadedFile('cells.pdf', b'PDF placeholder'),
        )
        unrelated_course = Course.objects.create(
            title='History',
            teacher=self.teacher,
            jitsi_room_name='groq-history-room',
        )
        unrelated_material = Material.objects.create(
            course=unrelated_course,
            title='Ancient history',
            file=SimpleUploadedFile('history.pdf', b'PDF placeholder'),
        )
        self.addCleanup(material.file.delete, save=False)
        self.addCleanup(unrelated_material.file.delete, save=False)
        Enrollment.objects.create(student=self.student, course=course)
        self.student.payment_valid_until = timezone.now() + timedelta(days=30)
        self.student.save(update_fields=['payment_valid_until'])
        mock_extract_pdf_text.side_effect = lambda item: (
            'Cell membranes control what enters and leaves a cell.'
            if item.pk == material.pk
            else 'Unenrolled course content.'
        )
        upstream_response = MagicMock()
        upstream_response.__enter__.return_value.read.return_value = json.dumps({
            'choices': [{'message': {'content': 'Cell membranes regulate transport.'}}],
        }).encode('utf-8')
        mock_urlopen.return_value = upstream_response
        self.client.force_authenticate(self.student)

        response = self.client.post(
            self.url,
            {
                'tool': 'chat',
                'messages': [
                    {'role': 'user', 'content': 'Explain cell membranes.'},
                ],
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        mock_extract_pdf_text.assert_called_once_with(material)
        request_payload = json.loads(mock_urlopen.call_args.args[0].data.decode('utf-8'))
        context_message = request_payload['messages'][1]['content']
        self.assertIn('Cell membranes control', context_message)
        self.assertNotIn('Unenrolled course content', context_message)

    @override_settings(GROQ_API_KEY='server-test-key')
    @patch('accounts.views.urllib.request.urlopen')
    @patch('accounts.ai_context.extract_pdf_text')
    def test_unactivated_student_chat_does_not_send_course_materials(
        self,
        mock_extract_pdf_text,
        mock_urlopen,
    ):
        course = Course.objects.create(
            title='Biology',
            teacher=self.teacher,
            jitsi_room_name='groq-unpaid-biology-room',
        )
        material = Material.objects.create(
            course=course,
            title='Cell structure',
            file=SimpleUploadedFile('cells.pdf', b'PDF placeholder'),
        )
        self.addCleanup(material.file.delete, save=False)
        Enrollment.objects.create(student=self.student, course=course)
        upstream_response = MagicMock()
        upstream_response.__enter__.return_value.read.return_value = json.dumps({
            'choices': [{'message': {'content': 'A general explanation.'}}],
        }).encode('utf-8')
        mock_urlopen.return_value = upstream_response
        self.client.force_authenticate(self.student)

        response = self.client.post(
            self.url,
            {
                'tool': 'chat',
                'messages': [
                    {'role': 'user', 'content': 'Explain cells.'},
                ],
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        mock_extract_pdf_text.assert_not_called()
        request_payload = json.loads(mock_urlopen.call_args.args[0].data.decode('utf-8'))
        self.assertEqual(len(request_payload['messages']), 2)

    def test_assistant_requires_login(self):
        response = self.client.post(self.url, self.payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    @override_settings(GROQ_API_KEY='')
    @patch('accounts.views.urllib.request.urlopen')
    def test_missing_server_key_returns_configuration_error(self, mock_urlopen):
        self.client.force_authenticate(self.teacher)

        response = self.client.post(self.url, self.payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        mock_urlopen.assert_not_called()

    @override_settings(GROQ_API_KEY='server-test-key')
    @patch('accounts.views.urllib.request.urlopen')
    def test_upstream_auth_error_explains_backend_configuration(self, mock_urlopen):
        mock_urlopen.side_effect = urllib.error.HTTPError(
            'https://api.groq.com/openai/v1/chat/completions',
            401,
            'Unauthorized',
            None,
            None,
        )
        self.client.force_authenticate(self.teacher)

        response = self.client.post(self.url, self.payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertIn('GROQ_API_KEY', response.data['detail'])
