"""REST API URL routing."""

from django.urls import path

from . import views

app_name = "api"

urlpatterns = [
    # Preferences & Extension Token
    path("preferences/", views.PreferencesView.as_view(), name="preferences"),
    path("preferences/rotate-token/", views.RotateExtensionTokenView.as_view(), name="rotate_token"),
    # Capture Engine Jobs
    path("captures/start/", views.StartCaptureView.as_view(), name="capture_start"),
    path("captures/area-preview/", views.AreaPreviewCaptureView.as_view(), name="capture_area_preview"),
    path("captures/stitch-frames/", views.StitchVisualFramesView.as_view(), name="capture_stitch_frames"),
    path("captures/manual/start/", views.ManualCaptureStartView.as_view(), name="manual_capture_start"),
    path("captures/manual/<uuid:session_id>/scroll/", views.ManualCaptureScrollView.as_view(), name="manual_capture_scroll"),
    path("captures/manual/<uuid:session_id>/capture-view/", views.ManualCaptureViewSnapshotView.as_view(), name="manual_capture_view"),
    path("captures/manual/<uuid:session_id>/control/", views.ManualCaptureControlView.as_view(), name="manual_capture_control"),
    path("captures/manual/<uuid:session_id>/finish/", views.ManualCaptureFinishView.as_view(), name="manual_capture_finish"),
    path("captures/<uuid:job_id>/status/", views.CaptureJobStatusView.as_view(), name="capture_status"),
    path("captures/<uuid:job_id>/pause/", views.CaptureJobControlView.as_view(action_type="pause"), name="capture_pause"),
    path("captures/<uuid:job_id>/resume/", views.CaptureJobControlView.as_view(action_type="resume"), name="capture_resume"),
    path("captures/<uuid:job_id>/cancel/", views.CaptureJobControlView.as_view(action_type="cancel"), name="capture_cancel"),
    path("captures/<uuid:job_id>/restart/", views.CaptureJobControlView.as_view(action_type="restart"), name="capture_restart"),
    # Uploads & Chrome Extension Sync
    path("screenshots/upload/", views.ScreenshotUploadView.as_view(default_capture_type="computer_screen"), name="screenshot_upload"),
    path("extension/ping/", views.ExtensionPingView.as_view(), name="extension_ping"),
    path("extension/upload/", views.ScreenshotUploadView.as_view(default_capture_type="extension"), name="extension_upload"),
    # Screenshots History, Media, Exports & Editor
    path("screenshots/", views.ScreenshotListView.as_view(), name="screenshot_list"),
    path("screenshots/<uuid:screenshot_id>/", views.ScreenshotDetailView.as_view(), name="screenshot_detail"),
    path("screenshots/<uuid:screenshot_id>/pages/", views.ScreenshotPagesView.as_view(), name="screenshot_pages"),
    path("screenshots/<uuid:screenshot_id>/image/", views.ScreenshotMediaView.as_view(kind="image"), name="screenshot_image"),
    path("screenshots/<uuid:screenshot_id>/thumbnail/", views.ScreenshotMediaView.as_view(kind="thumbnail"), name="screenshot_thumbnail"),
    path("screenshots/<uuid:screenshot_id>/download/", views.ScreenshotDownloadView.as_view(), name="screenshot_download"),
    path("screenshots/<uuid:screenshot_id>/edit/", views.ScreenshotEditView.as_view(), name="screenshot_edit"),
    path("screenshots/<uuid:screenshot_id>/enhance/", views.ScreenshotEnhanceView.as_view(), name="screenshot_enhance"),
    path("screenshots/<uuid:screenshot_id>/transform/", views.ScreenshotTransformView.as_view(), name="screenshot_transform"),
]
