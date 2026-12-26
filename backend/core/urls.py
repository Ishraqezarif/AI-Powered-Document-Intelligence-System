from django.urls import path

from . import views as v

urlpatterns = [
    path("health", v.health), path("ready", v.ready),
    path("auth/login", v.login_view), path("auth/register", v.register_view), path("auth/logout", v.logout_view), path("auth/me", v.me_view),
    path("documents", v.DocumentsView.as_view()),
    path("batches/<uuid:pk>", v.BatchView.as_view()),
    path("documents/<uuid:pk>/status", v.DocStatusView.as_view()),
    path("documents/<uuid:pk>/results", v.DocResultsView.as_view()),
    path("documents/<uuid:pk>/source", v.DocSourceView.as_view()),
    path("documents/<uuid:pk>/retry", v.DocRetryView.as_view()),
    path("documents/<uuid:pk>/review", v.DocReviewView.as_view()),
    path("records/<int:pk>", v.RecordView.as_view()),
    path("records/<int:pk>/history", v.RecordHistoryView.as_view()),
    path("records/<int:pk>/review", v.RecordReviewView.as_view()),
    path("search", v.SearchView.as_view()),
    path("review-queue", v.ReviewQueueView.as_view()),
    path("comparisons", v.ComparisonsView.as_view()),
    path("comparisons/<uuid:pk>", v.ComparisonView.as_view()),
    path("comparisons/<uuid:pk>/matches", v.ComparisonMatchesView.as_view()),
    path("comparisons/<uuid:pk>/recompute", v.ComparisonRecomputeView.as_view()),
]
