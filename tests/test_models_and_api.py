"""Database, auth, IDOR permissions, and REST API tests."""

import base64
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from apps.accounts.models import UserPreferences
from apps.screenshots.models import CaptureJob, Screenshot


def _png_bytes(w: int = 300, h: int = 200, color=(99, 102, 241)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.django_db
def test_user_creation_provisions_preferences_and_token():
    user = User.objects.create_user(username="alice", password="Password123!")
    assert UserPreferences.objects.filter(user=user).exists()
    assert Token.objects.filter(user=user).exists()


@pytest.mark.django_db
def test_api_requires_authentication_and_enforces_ownership():
    alice = User.objects.create_user(username="alice", password="Password123!")
    bob = User.objects.create_user(username="bob", password="Password123!")

    anon = APIClient()
    assert anon.get("/api/screenshots/").status_code in (401, 403)
    assert anon.post("/api/captures/start/", {"target_url": "https://example.com"}).status_code in (401, 403)

    alice_client = APIClient()
    alice_client.force_authenticate(user=alice)

    upload = SimpleUploadedFile("screen.png", _png_bytes(400, 300), content_type="image/png")
    resp = alice_client.post(
        "/api/screenshots/upload/",
        {"image": upload, "capture_type": "computer_screen", "filename": "alice-screen"},
        format="multipart",
    )
    assert resp.status_code == 201
    ss_id = resp.data["id"]

    # Bob cannot access, download, rename, edit, or delete Alice's screenshot
    bob_client = APIClient()
    bob_client.force_authenticate(user=bob)
    assert bob_client.get(f"/api/screenshots/{ss_id}/").status_code == 404
    assert bob_client.get(f"/api/screenshots/{ss_id}/image/").status_code == 404
    assert bob_client.get(f"/api/screenshots/{ss_id}/download/").status_code == 404
    assert bob_client.patch(f"/api/screenshots/{ss_id}/", {"filename": "hijack"}).status_code == 404
    assert bob_client.delete(f"/api/screenshots/{ss_id}/").status_code == 404


@pytest.mark.django_db
def test_extension_token_auth_ping_upload_and_rotation():
    user = User.objects.create_user(username="extuser", password="Password123!")
    token = Token.objects.get(user=user)

    ext_client = APIClient()
    ext_client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

    ping = ext_client.get("/api/extension/ping/")
    assert ping.status_code == 200
    assert ping.data["username"] == "extuser"

    b64 = "data:image/png;base64," + base64.b64encode(_png_bytes(640, 480)).decode("ascii")
    up = ext_client.post(
        "/api/extension/upload/",
        {
            "image_data": b64,
            "capture_type": "extension",
            "source_url": "https://example.com/page",
            "filename": "ext-shot",
        },
        format="json",
    )
    assert up.status_code == 201
    assert up.data["capture_type"] == "extension"
    assert up.data["open_url"].startswith("/?screenshot=")

    # Rotate token via session client and ensure old token stops working
    sess = APIClient()
    sess.force_authenticate(user=user)
    rot = sess.post("/api/preferences/rotate-token/")
    assert rot.status_code == 200
    new_key = rot.data["extension_token"]
    assert new_key != token.key

    assert ext_client.get("/api/extension/ping/").status_code == 401
    ext_client.credentials(HTTP_AUTHORIZATION=f"Token {new_key}")
    assert ext_client.get("/api/extension/ping/").status_code == 200


@pytest.mark.django_db
def test_history_search_sort_rename_and_media_cleanup_on_delete():
    user = User.objects.create_user(username="hist", password="Password123!")
    client = APIClient()
    client.force_authenticate(user=user)

    for idx, (name, ctype) in enumerate([("alpha-page", "full_page"), ("beta-area", "selected_area")]):
        f = SimpleUploadedFile(f"{name}.png", _png_bytes(200 + idx * 50, 200), content_type="image/png")
        r = client.post(
            "/api/screenshots/upload/",
            {"image": f, "capture_type": ctype, "filename": name},
            format="multipart",
        )
        assert r.status_code == 201

    res = client.get("/api/screenshots/?q=beta")
    assert res.status_code == 200
    assert res.data["count"] == 1
    assert res.data["results"][0]["filename"] == "beta-area.png"

    oldest = client.get("/api/screenshots/?ordering=oldest").data["results"]
    assert oldest[0]["filename"] == "alpha-page.png"

    ss_obj = Screenshot.objects.get(id=oldest[0]["id"])
    img_path = Path(ss_obj.image.path)
    thumb_path = Path(ss_obj.thumbnail.path)
    assert img_path.exists() and thumb_path.exists()

    # Rename
    ren = client.patch(f"/api/screenshots/{ss_obj.id}/", {"filename": "renamed-alpha"}, format="json")
    assert ren.status_code == 200
    assert ren.data["filename"] == "renamed-alpha.png"

    # Delete removes DB row AND files on disk
    d = client.delete(f"/api/screenshots/{ss_obj.id}/")
    assert d.status_code == 204
    assert not Screenshot.objects.filter(id=ss_obj.id).exists()
    assert not img_path.exists()
    assert not thumb_path.exists()


@pytest.mark.django_db
def test_start_capture_blocks_ssrf_and_queues_valid_url():
    user = User.objects.create_user(username="capuser", password="Password123!")
    client = APIClient()
    client.force_authenticate(user=user)

    bad = client.post("/api/captures/start/", {"target_url": "http://127.0.0.1:8000/admin/"}, format="json")
    assert bad.status_code == 400

    with patch("apps.core.security.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]), \
         patch("apps.api.views.submit_capture_job", return_value="threadpool") as mock_sub:
        good = client.post(
            "/api/captures/start/",
            {
                "target_url": "https://example.com",
                "viewport_preset": "mobile",
                "capture_mode": "scroll_stitch",
            },
            format="json",
        )
        assert good.status_code == 202
        assert mock_sub.called
        job = CaptureJob.objects.get(id=good.data["id"])
        assert job.viewport_width == 390
        assert job.viewport_height == 844
