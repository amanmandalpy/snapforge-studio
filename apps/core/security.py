"""
Security utilities for SnapForge Studio:
- Strict SSRF URL, DNS, IP, and redirect validation
- Safe filename sanitization
- Uploaded image validation & decompression bomb protection
"""

from __future__ import annotations

import ipaddress
import os
import re
import shutil
import socket
from io import BytesIO
from pathlib import Path
from urllib.parse import urlparse

from PIL import Image, UnidentifiedImageError

ALLOWED_SCHEMES = {"http", "https"}
BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata",
    "metadata.google.internal",
    "metadata.goog",
    "instance-data",
    "169.254.169.254",
    "0.0.0.0",
}
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".localdomain", ".arpa")

EXTRA_BLOCKED_NETWORKS = (
    ipaddress.ip_network("100.64.0.0/10"),     # Carrier-grade NAT (RFC 6598)
    ipaddress.ip_network("169.254.0.0/16"),    # Link-local / Cloud metadata
    ipaddress.ip_network("192.0.0.0/24"),      # IETF Protocol Assignments
    ipaddress.ip_network("198.18.0.0/15"),     # Benchmarking
    ipaddress.ip_network("224.0.0.0/4"),       # Multicast
    ipaddress.ip_network("240.0.0.0/4"),       # Reserved
    ipaddress.ip_network("fd00:ec2::/32"),     # AWS IPv6 metadata
)

SAFE_IMAGE_FORMATS = {"PNG", "JPEG", "WEBP"}
MAX_SAFE_PIXELS = 450_000_000  # Supports 100+ high-DPI continuous scroll viewports safely


class SSRFProtectionError(ValueError):
    """Raised when a URL fails SSRF validation."""


class ImageValidationError(ValueError):
    """Raised when an uploaded image fails validation."""


class StorageQuotaError(OSError):
    """Raised when server storage is insufficient to safely persist media."""


def ensure_sufficient_storage(target_path: Path | str, *, required_bytes: int = 0, min_free_mb: int = 25) -> None:
    """Verify sufficient free disk space exists before saving captured media or slices."""
    probe = Path(target_path)
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    usage = shutil.disk_usage(probe)
    needed = max(0, int(required_bytes)) + max(1, int(min_free_mb)) * 1024 * 1024
    if usage.free < needed:
        raise StorageQuotaError(
            "Insufficient server storage space to save screenshot. Please free disk space and retry."
        )


def is_ip_safe(ip_str: str) -> bool:
    """Return True only if ip_str is a publicly routable global IP address."""
    try:
        ip_obj = ipaddress.ip_address(ip_str.split("%")[0])
    except ValueError:
        return False

    candidates = [ip_obj]
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped:
            candidates.append(ip_obj.ipv4_mapped)
        if ip_obj.sixtofour:
            candidates.append(ip_obj.sixtofour)
        if ip_obj.teredo:
            candidates.extend(ip_obj.teredo)

    for candidate in candidates:
        if (
            candidate.is_private
            or candidate.is_loopback
            or candidate.is_link_local
            or candidate.is_multicast
            or candidate.is_reserved
            or candidate.is_unspecified
            or not candidate.is_global
        ):
            return False
        for network in EXTRA_BLOCKED_NETWORKS:
            if candidate in network:
                return False
    return True


def _check_hostname_and_dns(hostname: str, port: int) -> None:
    normalized = hostname.rstrip(".").lower()
    if not normalized:
        raise SSRFProtectionError("URL is missing a valid hostname.")

    if normalized in BLOCKED_HOSTNAMES or any(
        normalized.endswith(suffix) for suffix in BLOCKED_SUFFIXES
    ):
        raise SSRFProtectionError(
            f"Access to internal or restricted host '{hostname}' is blocked by security policy."
        )

    # Check if host is already an IP literal
    try:
        ipaddress.ip_address(normalized)
    except ValueError:
        pass
    else:
        if not is_ip_safe(normalized):
            raise SSRFProtectionError(
                f"Access to private, loopback, or reserved IP '{hostname}' is blocked."
            )
        return

    # Resolve all A / AAAA DNS records
    try:
        addr_info = socket.getaddrinfo(
            normalized,
            port,
            family=socket.AF_UNSPEC,
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise SSRFProtectionError(
            f"Could not resolve hostname '{hostname}': {exc}"
        ) from exc

    resolved_ips = {info[4][0] for info in addr_info if info[4]}
    if not resolved_ips:
        raise SSRFProtectionError(f"Hostname '{hostname}' returned no DNS records.")

    for ip_str in resolved_ips:
        if not is_ip_safe(ip_str):
            raise SSRFProtectionError(
                f"Hostname '{hostname}' resolved to restricted IP address '{ip_str}'."
            )


def validate_target_url(raw_url: str) -> str:
    """
    Validate and normalize a user-supplied target URL against SSRF attacks.

    Blocks non-HTTP(S) schemes, credentials in URLs, internal hostnames,
    and any hostname resolving to loopback, private, link-local, or metadata IPs.
    """
    if not isinstance(raw_url, str):
        raise SSRFProtectionError("URL must be a string.")

    cleaned = raw_url.strip()
    if not cleaned:
        raise SSRFProtectionError("Please enter a website URL.")

    if len(cleaned) > 2048:
        raise SSRFProtectionError("URL exceeds maximum allowed length of 2048 characters.")

    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise SSRFProtectionError("URL contains invalid control characters.")

    # Auto-prepend https:// only when no scheme is present at all
    if "://" not in cleaned and not cleaned.lower().startswith(("javascript:", "data:", "file:")):
        cleaned = f"https://{cleaned}"

    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_SCHEMES:
        raise SSRFProtectionError(
            f"Unsupported URL scheme '{scheme or 'unknown'}'. Only http:// and https:// are allowed."
        )

    if parsed.username or parsed.password:
        raise SSRFProtectionError("URLs containing embedded credentials are not allowed.")

    hostname = parsed.hostname
    if not hostname:
        raise SSRFProtectionError("URL must include a valid domain name.")

    try:
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise SSRFProtectionError("URL specifies an invalid port number.") from exc

    if not (1 <= port <= 65535):
        raise SSRFProtectionError("URL port out of range.")

    _check_hostname_and_dns(hostname, port)
    return parsed.geturl()


def validate_browser_subresource_url(url: str) -> bool:
    """
    Validate subresources requested inside Playwright Chromium.

    Allows safe inline schemes ('data:', 'blob:', 'about:') for page rendering,
    blocks dangerous protocols ('file:', 'ftp:', etc.), and checks every network
    URL against SSRF rules.
    """
    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()

    if scheme in {"data", "blob", "about"}:
        return True

    if scheme in {"http", "https", "ws", "wss"}:
        hostname = parsed.hostname
        if not hostname:
            return False
        port = parsed.port or (443 if scheme in {"https", "wss"} else 80)
        try:
            _check_hostname_and_dns(hostname, port)
            return True
        except SSRFProtectionError:
            return False

    return False


def sanitize_filename(name: str, default: str = "screenshot") -> str:
    """Sanitize user-supplied filename preventing path traversal and invalid chars."""
    if not name:
        return default
    base = Path(str(name).replace("\\", "/")).name
    base = os.path.splitext(base)[0]
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", base).strip(" ._")
    if not cleaned:
        return default
    return cleaned[:120]


def validate_uploaded_image(
    raw_bytes: bytes,
    *,
    max_mb: int = 50,
    max_width: int = 16000,
    max_height: int = 160000,
) -> tuple[int, int, str]:
    """
    Validate raw uploaded bytes as a safe PNG/JPEG/WEBP image.

    Returns (width, height, normalized_format).
    """
    if not raw_bytes:
        raise ImageValidationError("Uploaded image is empty.")

    max_bytes = max_mb * 1024 * 1024
    if len(raw_bytes) > max_bytes:
        raise ImageValidationError(
            f"Image file size exceeds the {max_mb} MB limit."
        )

    prev_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_SAFE_PIXELS
    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            fmt = (img.format or "").upper()
            if fmt not in SAFE_IMAGE_FORMATS:
                raise ImageValidationError(
                    f"Unsupported image format '{fmt or 'unknown'}'. Allowed: PNG, JPEG, WEBP."
                )
            width, height = img.size
            if width <= 0 or height <= 0:
                raise ImageValidationError("Image has invalid dimensions.")
            if width > max_width or height > max_height:
                raise ImageValidationError(
                    f"Image dimensions ({width}x{height}) exceed maximum allowed ({max_width}x{max_height})."
                )
            img.verify()
    except Image.DecompressionBombError as exc:
        raise ImageValidationError("Image exceeds maximum safe pixel count.") from exc
    except (UnidentifiedImageError, OSError) as exc:
        raise ImageValidationError("Uploaded file is not a valid image.") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = prev_limit

    normalized_fmt = "JPG" if fmt == "JPEG" else fmt
    return width, height, normalized_fmt
