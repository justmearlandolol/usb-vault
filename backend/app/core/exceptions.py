"""Domain exceptions with safe, non-leaky messages.

Messages returned to clients must never contain absolute filesystem paths,
stack traces, or other sensitive system information.
"""
from __future__ import annotations


class VaultError(Exception):
    """Base class. `message` is safe to show to the user."""

    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, *, code: str | None = None, status_code: int | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code


class PathValidationError(VaultError):
    status_code = 400
    code = "invalid_path"


class PathNotFoundError(VaultError):
    status_code = 404
    code = "not_found"


class DeviceNotRegistered(VaultError):
    status_code = 409
    code = "device_not_registered"


class DeviceDisconnected(VaultError):
    status_code = 503
    code = "usb_disconnected"


class DeviceIdentityMismatch(VaultError):
    status_code = 409
    code = "device_identity_mismatch"


class ReadOnlyMode(VaultError):
    """Raised for every filesystem mutation while read-only mode is active."""

    status_code = 403
    code = "read_only_mode"


class OperationFailed(VaultError):
    status_code = 500
    code = "operation_failed"


class ConflictError(VaultError):
    status_code = 409
    code = "conflict"


class PayloadTooLarge(VaultError):
    status_code = 413
    code = "payload_too_large"


class UnsupportedMediaType(VaultError):
    status_code = 415
    code = "unsupported_media_type"
