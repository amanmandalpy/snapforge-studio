"""Custom DRF exception handling for clear, structured API error payloads."""

from __future__ import annotations

import errno
import logging

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError as DjangoValidationError
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.views import exception_handler

from apps.core.security import StorageQuotaError

logger = logging.getLogger(__name__)


def custom_drf_exception_handler(exc, context):
    """Return consistent JSON error structures across all API endpoints."""
    response = exception_handler(exc, context)

    if response is not None:
        detail = response.data
        message = "Request failed."
        if isinstance(detail, dict):
            if "detail" in detail:
                message = str(detail["detail"])
            else:
                first_key = next(iter(detail))
                val = detail[first_key]
                message = str(val[0] if isinstance(val, list) and val else val)
        elif isinstance(detail, list) and detail:
            message = str(detail[0])

        response.data = {
            "error": message,
            "code": getattr(exc, "default_code", "api_error"),
            "details": detail,
        }
        return response

    if isinstance(exc, DjangoValidationError):
        return Response(
            {
                "error": "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc),
                "code": "validation_error",
                "details": getattr(exc, "message_dict", None),
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    if isinstance(exc, (StorageQuotaError,)) or (isinstance(exc, OSError) and getattr(exc, "errno", None) == errno.ENOSPC):
        return Response(
            {
                "error": "Insufficient server storage space to complete this operation. Please free space and retry.",
                "code": "insufficient_storage",
            },
            status=status.HTTP_507_INSUFFICIENT_STORAGE,
        )

    if isinstance(exc, PermissionDenied):
        return Response(
            {"error": "Permission denied.", "code": "permission_denied"},
            status=status.HTTP_403_FORBIDDEN,
        )

    if not isinstance(exc, APIException):
        logger.exception("Unhandled exception in API view", exc_info=exc)
        msg = (
            f"Server error: {str(exc)[:240]}"
            if getattr(settings, "DEBUG", False)
            else "An unexpected server error occurred. Please try again."
        )
        return Response(
            {
                "error": msg,
                "code": "internal_server_error",
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    return response
