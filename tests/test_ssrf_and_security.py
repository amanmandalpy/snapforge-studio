"""Security and SSRF unit tests."""

from io import BytesIO
from unittest.mock import patch

import pytest
from PIL import Image

from apps.core.security import (
    ImageValidationError,
    SSRFProtectionError,
    is_ip_safe,
    sanitize_filename,
    validate_browser_subresource_url,
    validate_target_url,
    validate_uploaded_image,
)


@pytest.mark.parametrize(
    "ip_addr,expected",
    [
        ("93.184.216.34", True),
        ("1.1.1.1", True),
        ("2606:4700:4700::1111", True),
        ("127.0.0.1", False),
        ("127.0.0.55", False),
        ("10.0.0.5", False),
        ("172.16.10.1", False),
        ("192.168.1.1", False),
        ("169.254.169.254", False),
        ("100.64.0.1", False),
        ("0.0.0.0", False),
        ("::1", False),
        ("::ffff:127.0.0.1", False),
        ("::ffff:169.254.169.254", False),
        ("fe80::1", False),
        ("fd00:ec2::254", False),
    ],
)
def test_is_ip_safe(ip_addr, expected):
    assert is_ip_safe(ip_addr) is expected


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "file:///etc/passwd",
        "ftp://example.com/file.txt",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "http://user:pass@example.com/",
        "http://localhost:8000/",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://service.internal/secret",
        "http://printer.local/",
        "http://10.20.30.40/admin",
        "http://192.168.0.1/",
    ],
)
def test_validate_target_url_blocks_ssrf_and_unsafe_schemes(bad_url):
    with pytest.raises(SSRFProtectionError):
        validate_target_url(bad_url)


def test_validate_target_url_blocks_dns_resolving_to_private_ip():
    fake_addr = [(2, 1, 6, "", ("192.168.10.25", 443))]
    with patch("apps.core.security.socket.getaddrinfo", return_value=fake_addr):
        with pytest.raises(SSRFProtectionError):
            validate_target_url("https://rebind-attack.example.com/")


def test_validate_target_url_allows_public_ip_dns():
    fake_addr = [(2, 1, 6, "", ("93.184.216.34", 443))]
    with patch("apps.core.security.socket.getaddrinfo", return_value=fake_addr):
        normalized = validate_target_url("example.com/docs")
    assert normalized == "https://example.com/docs"


def test_validate_browser_subresource_url():
    assert validate_browser_subresource_url("data:image/png;base64,AAAA") is True
    assert validate_browser_subresource_url("blob:https://example.com/123") is True
    assert validate_browser_subresource_url("file:///C:/Windows/System32/drivers/etc/hosts") is False
    assert validate_browser_subresource_url("http://127.0.0.1:8000/api/screenshots/") is False
    assert validate_browser_subresource_url("http://169.254.169.254/latest/meta-data/") is False


def test_sanitize_filename_prevents_path_traversal():
    assert sanitize_filename("../../etc/passwd.png") == "passwd"
    assert sanitize_filename("..\\..\\secret\\my shot?.png") == "my shot"
    assert sanitize_filename("...") == "screenshot"


def test_validate_uploaded_image():
    buf = BytesIO()
    Image.new("RGB", (320, 240), (30, 144, 255)).save(buf, format="PNG")
    w, h, fmt = validate_uploaded_image(buf.getvalue())
    assert (w, h, fmt) == (320, 240, "PNG")

    with pytest.raises(ImageValidationError):
        validate_uploaded_image(b"not an image at all")

    with pytest.raises(ImageValidationError):
        validate_uploaded_image(buf.getvalue(), max_width=100)
