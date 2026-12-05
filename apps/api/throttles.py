"""Scoped rate-limiting throttles for capture and upload operations."""

from rest_framework.throttling import UserRateThrottle


class CaptureRateThrottle(UserRateThrottle):
    scope = "capture"


class UploadRateThrottle(UserRateThrottle):
    scope = "upload"
