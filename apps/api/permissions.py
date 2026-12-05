"""Custom object-level ownership permissions."""

from rest_framework import permissions


class IsOwner(permissions.BasePermission):
    """Allow access only to objects owned by the authenticated user."""

    def has_object_permission(self, request, view, obj) -> bool:
        return bool(request.user and request.user.is_authenticated and obj.user_id == request.user.id)
