from django.urls import path
from . import views

urlpatterns = [
    path('public/stats/', views.PublicHomepageStatsView.as_view(), name='public-homepage-stats'),

    # Course & Material
    path('my-courses/', views.MyCoursesView.as_view(), name='my-courses'),
    path('materials/<int:pk>/file/', views.MaterialDownloadView.as_view(), name='material-file'),
    path('all-courses/', views.AllCoursesView.as_view(), name='all-courses'),
    path('courses/<int:course_id>/enroll/', views.EnrollCourseView.as_view(), name='enroll'),
    path('create-course/', views.CreateCourseView.as_view(), name='create-course'),
    path('courses/<int:pk>/toggle-live/', views.ToggleLiveStatusView.as_view(), name='toggle-live'),
    path('upload-material/', views.UploadMaterialView.as_view(), name='upload-material'),
    path('courses/<int:course_id>/students/', views.CourseStudentsView.as_view(), name='course-students'),
    
    # Teacher Exam Management
    path('create-exam/', views.CreateExamView.as_view(), name='create-exam'),
    path('exams/<int:pk>/', views.ExamDetailView.as_view(), name='exam-detail'), # NEW: Edit/Delete Exam
    path('create-section/', views.CreateSectionView.as_view(), name='create-section'),
    path('create-question/', views.CreateQuestionView.as_view(), name='create-question'),
    path('questions/<int:pk>/', views.QuestionDetailView.as_view(), name='question-detail'),
    path('courses/<int:course_id>/exams/', views.CourseExamsView.as_view(), name='course-exams'),
    path('exams/', views.TeacherDashboardExamListView.as_view(), name='teacher-exam-analytics'),
    path('exams/<int:pk>/toggle-publish/', views.ToggleExamPublishView.as_view(), name='toggle-publish'),
    path('exams/<int:exam_id>/submissions/', views.ExamSubmissionsListView.as_view(), name='exam-submissions'),

    # Student Exam
    path('my-exams/', views.MyExamsView.as_view(), name='my-exams'),
    path('my-submissions/', views.MySubmissionsView.as_view(), name='my-submissions'),
    path('exams/<int:exam_id>/submit/', views.submit_exam, name='submit-exam'),
    
    # Detailed Results
    path('my-results/<int:submission_id>/', views.StudentExamResultView.as_view(), name='student-result'), # NEW
    path('teacher/submissions/<int:submission_id>/', views.TeacherViewStudentSubmissionView.as_view(), name='teacher-view-submission'), # NEW
    path('submissions/<int:submission_id>/review/', views.SubmissionReviewView.as_view(), name='submission-review'),

    # Grading
    path('submissions/<int:submission_id>/grade/', views.grade_essay, name='grade-essay'),

    # Notifications, calendar, news and student feedback
    path('notifications/', views.NotificationsView.as_view(), name='notifications'),
    path('notifications/<int:pk>/read/', views.NotificationReadView.as_view(), name='notification-read'),
    path('notifications/read-all/', views.MarkNotificationsReadView.as_view(), name='notifications-read-all'),
    path('calendar/events/', views.CalendarEventsView.as_view(), name='calendar-events'),
    path('announcements/', views.AnnouncementsView.as_view(), name='announcements'),
    path('announcements/<int:pk>/read/', views.AnnouncementReadView.as_view(), name='announcement-read'),
    path('student-feedback/', views.StudentFeedbackView.as_view(), name='student-feedback'),
    path('student-feedback/<int:pk>/read/', views.StudentFeedbackReadView.as_view(), name='student-feedback-read'),

    # Reusable teacher question bank
    path('question-bank/', views.QuestionBankView.as_view(), name='question-bank'),
    path('question-bank/<int:pk>/', views.QuestionBankDetailView.as_view(), name='question-bank-detail'),
    path('question-bank/<int:pk>/reuse/', views.ReuseBankQuestionView.as_view(), name='question-bank-reuse'),
]