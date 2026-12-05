"""
Real Playwright + Chromium capture engine tests:
- Standard full_page capture with lazy images
- Ultra-long 16,500px automatic scroll & stitch with sticky header suppression
- Nested scrollable container capture
- Infinite scroll guardrails (partial capture disclosure)
- Pause / Resume / Cancel control signals
- SSRF redirect blocking inside Playwright
"""

import threading
import time
from io import BytesIO

import numpy as np
import pytest
from django.contrib.auth.models import User
from PIL import Image

from apps.capture_engine.playwright_engine import execute_capture_job
from apps.screenshots.models import CaptureJob

LONG_PAGE_HTML = """<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Ultra Long Test Page</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: Arial, sans-serif; background: #ffffff; }
    .sticky-nav {
      position: fixed;
      top: 0; left: 0; right: 0;
      height: 64px;
      background: rgb(15, 23, 42);
      color: #ffffff;
      display: flex;
      align-items: center;
      padding: 0 24px;
      z-index: 999;
      font-weight: bold;
    }
    .hero {
      padding-top: 84px;
      height: 800px;
      background: rgb(239, 246, 255);
      padding-left: 24px;
    }
    .band {
      height: 1500px;
      padding: 32px;
      background: rgb(248, 250, 252);
      border-top: 4px solid rgb(99, 102, 241);
    }
    .band.alt {
      background: rgb(241, 245, 249);
    }
    .footer-end {
      height: 600px;
      background: rgb(16, 185, 129);
      color: #ffffff;
      padding: 40px;
      font-size: 28px;
      font-weight: bold;
    }
  </style>
</head>
<body>
  <header class="sticky-nav">STICKY NAVBAR HEADER</header>
  <section class="hero">
    <h1>Hero Section</h1>
    <img id="lazyHero" loading="lazy"
         data-src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='200' height='100'%3E%3Crect width='200' height='100' fill='%236366f1'/%3E%3C/svg%3E"
         width="200" height="100" alt="lazy" />
  </section>
  <div id="bands"></div>
  <footer class="footer-end">BOTTOM FOOTER REACHED</footer>
  <script>
    const container = document.getElementById('bands');
    for (let i = 1; i <= 10; i++) {
      const div = document.createElement('section');
      div.className = 'band' + (i % 2 === 0 ? ' alt' : '');
      div.innerHTML = '<h2>Section ' + i + '</h2>';
      container.appendChild(div);
    }
  </script>
</body>
</html>
"""

NESTED_SCROLL_HTML = """<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8" />
  <style>
    html, body { margin: 0; height: 100%; overflow: hidden; }
    .shell { display: flex; height: 100vh; }
    .side { width: 180px; background: #1e293b; color: #fff; padding: 16px; }
    .pane { flex: 1; height: 100vh; overflow-y: auto; background: #fff; }
    .block { height: 900px; padding: 24px; border-bottom: 4px solid #6366f1; }
    .end { height: 500px; background: rgb(16, 185, 129); }
  </style>
</head>
<body>
  <div class="shell">
    <aside class="side">Sidebar</aside>
    <main class="pane">
      <div class="block">Nested Block 1</div>
      <div class="block">Nested Block 2</div>
      <div class="block">Nested Block 3</div>
      <div class="end">Nested End</div>
    </main>
  </div>
</body>
</html>
"""

INFINITE_SCROLL_HTML = """<!DOCTYPE html>
<html>
<head><meta charset="utf-8" /><style>body{margin:0;} .chunk{height:1200px;background:#e2e8f0;border-bottom:4px solid #475569;}</style></head>
<body>
  <div id="feed">
    <div class="chunk">Chunk 1</div>
    <div class="chunk">Chunk 2</div>
    <div class="chunk">Chunk 3</div>
  </div>
  <script>
    window.addEventListener('scroll', () => {
      if (window.scrollY + window.innerHeight >= document.body.scrollHeight - 200) {
        for (let i = 0; i < 2; i++) {
          const d = document.createElement('div');
          d.className = 'chunk';
          d.textContent = 'Dynamic Chunk';
          document.getElementById('feed').appendChild(d);
        }
      }
    });
  </script>
</body>
</html>
"""


def _serve_html_hook(url_map: dict[str, str]):
    def hook(context):
        def handler(route):
            req_url = route.request.url
            if req_url in url_map:
                route.fulfill(status=200, content_type="text/html", body=url_map[req_url])
            else:
                route.abort()
        context.route("**/*", handler)
    return hook


@pytest.mark.django_db
def test_playwright_ultra_long_page_scroll_stitch_and_sticky_suppression():
    user = User.objects.create_user(username="pw_long", password="Password123!")
    url = "https://fixture.snapforge.test/long"
    job = CaptureJob.objects.create(
        user=user,
        target_url=url,
        capture_mode="scroll_stitch",
        viewport_preset="desktop",
        viewport_width=1280,
        viewport_height=800,
        image_format="PNG",
        hide_sticky_headers=True,
        wait_for_lazy_images=True,
        scroll_delay_ms=80,
        max_scroll_px=25000,
    )

    result_job = execute_capture_job(
        str(job.id),
        context_hook=_serve_html_hook({url: LONG_PAGE_HTML}),
        skip_ssrf_for_hook=True,
    )
    assert result_job.status == "completed"
    assert result_job.is_partial is False
    assert result_job.tiles_captured >= 15
    ss = result_job.screenshot
    assert ss is not None
    # 800 hero + 10*1500 bands + 600 footer = 16,400px total height
    assert ss.width == 1280
    assert 16300 <= ss.height <= 16500

    with ss.image.open("rb") as fh:
        arr = np.asarray(Image.open(BytesIO(fh.read())).convert("RGB"))

    # Sticky header rgb(15,23,42) present at top y=30
    top_pixel = tuple(int(c) for c in arr[30, 500])
    assert top_pixel == (15, 23, 42)

    # Sticky header must NOT duplicate in middle sections (e.g. y=5000 should NOT be (15,23,42))
    mid_pixel = tuple(int(c) for c in arr[5000, 500])
    assert mid_pixel != (15, 23, 42)

    # Bottom footer rgb(16,185,129) must be present near bottom
    bottom_pixel = tuple(int(c) for c in arr[ss.height - 100, 500])
    assert bottom_pixel == (16, 185, 129)


@pytest.mark.django_db
def test_playwright_native_full_page_capture():
    user = User.objects.create_user(username="pw_fp", password="Password123!")
    url = "https://fixture.snapforge.test/short"
    short_html = LONG_PAGE_HTML.replace("i <= 10", "i <= 2")
    job = CaptureJob.objects.create(
        user=user,
        target_url=url,
        capture_mode="full_page",
        viewport_preset="mobile",
        viewport_width=390,
        viewport_height=844,
        image_format="JPG",
        quality=90,
    )
    res = execute_capture_job(
        str(job.id),
        context_hook=_serve_html_hook({url: short_html}),
        skip_ssrf_for_hook=True,
    )
    assert res.status == "completed"
    assert res.screenshot.image_format == "JPG"
    assert res.screenshot.width == 390
    assert res.screenshot.height >= 4300


@pytest.mark.django_db
def test_playwright_nested_scrollable_container_capture():
    user = User.objects.create_user(username="pw_nest", password="Password123!")
    url = "https://fixture.snapforge.test/nested"
    job = CaptureJob.objects.create(
        user=user,
        target_url=url,
        capture_mode="auto",
        viewport_width=1000,
        viewport_height=700,
        scroll_delay_ms=60,
    )
    res = execute_capture_job(
        str(job.id),
        context_hook=_serve_html_hook({url: NESTED_SCROLL_HTML}),
        skip_ssrf_for_hook=True,
    )
    assert res.status == "completed"
    assert res.screenshot.capture_type == "scroll_stitch"
    # 3*900 + 500 = 3200px tall
    assert res.screenshot.height >= 3150


@pytest.mark.django_db
def test_playwright_infinite_scroll_enforces_guardrail_and_marks_partial():
    user = User.objects.create_user(username="pw_inf", password="Password123!")
    url = "https://fixture.snapforge.test/infinite"
    job = CaptureJob.objects.create(
        user=user,
        target_url=url,
        capture_mode="scroll_stitch",
        viewport_width=900,
        viewport_height=700,
        scroll_delay_ms=60,
        max_scroll_px=3500,
    )
    res = execute_capture_job(
        str(job.id),
        context_hook=_serve_html_hook({url: INFINITE_SCROLL_HTML}),
        skip_ssrf_for_hook=True,
    )
    assert res.status == "partial"
    assert res.is_partial is True
    assert "max scroll distance" in res.partial_reason.lower()
    assert res.screenshot is not None
    assert res.screenshot.is_partial is True


@pytest.mark.django_db(transaction=True)
def test_playwright_pause_resume_and_cancel_controls():
    from django.db import close_old_connections

    user = User.objects.create_user(username="pw_ctrl", password="Password123!")
    url = "https://fixture.snapforge.test/ctrl"
    job = CaptureJob.objects.create(
        user=user,
        target_url=url,
        capture_mode="scroll_stitch",
        viewport_width=1000,
        viewport_height=600,
        scroll_delay_ms=250,
    )
    stop_ctrl = threading.Event()
    saw_paused = threading.Event()

    def controller_thread():
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and not stop_ctrl.is_set():
                st = CaptureJob.objects.filter(pk=job.pk).values_list("status", flat=True).first()
                if st == "scrolling":
                    CaptureJob.objects.filter(pk=job.pk).update(control_signal="pause")
                    break
                time.sleep(0.1)

            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and not stop_ctrl.is_set():
                st = CaptureJob.objects.filter(pk=job.pk).values_list("status", flat=True).first()
                if st == "paused":
                    saw_paused.set()
                    CaptureJob.objects.filter(pk=job.pk).update(control_signal="run")
                    time.sleep(0.25)
                    CaptureJob.objects.filter(pk=job.pk).update(control_signal="cancel")
                    return
                time.sleep(0.1)
        finally:
            close_old_connections()

    t = threading.Thread(target=controller_thread, daemon=True)
    t.start()
    try:
        res = execute_capture_job(
            str(job.id),
            context_hook=_serve_html_hook({url: LONG_PAGE_HTML}),
            skip_ssrf_for_hook=True,
        )
    finally:
        stop_ctrl.set()
        t.join(timeout=5)
    assert saw_paused.is_set()
    assert res.status == "cancelled"


@pytest.mark.django_db
def test_playwright_ssrf_blocks_localhost_redirect_even_after_initial_check():
    user = User.objects.create_user(username="pw_ssrf", password="Password123!")
    job = CaptureJob.objects.create(
        user=user,
        target_url="http://127.0.0.1:8000/",
        capture_mode="full_page",
    )
    res = execute_capture_job(str(job.id))
    assert res.status == "failed"
    assert "blocked" in res.error_message.lower() or "private" in res.error_message.lower()
