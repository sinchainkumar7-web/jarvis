"""Unit tests for allowlisted Windows computer-use actions."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core.computer_control import (
    MAX_TYPE_CHARS,
    ComputerControlError,
    _INPUT,
    build_google_search_url,
    find_top_youtube_video,
    get_hardware_status_text,
    register_computer_use_actions,
    resolve_allowed_app_executable,
    validate_safe_url,
)
import ctypes
import httpx
from core.config import ProviderConfig
from core.database import Database
from core.provider_client import ChatResponse
from core.skill_router import SkillRouter
from security.audit_log import AuditLogger


class ComputerControlTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self._tmp.name) / "cc.db")
        self.audit = AuditLogger(self.db.db_path)
        self.launched: list[str] = []
        self.opened_urls: list[str] = []
        self.router = SkillRouter(db_path=self.db.db_path)
        register_computer_use_actions(
            self.router,
            process_launcher=lambda exe: self.launched.append(exe),
            url_opener=lambda u: self.opened_urls.append(u),
        )
        self.cfg = ProviderConfig("gemini", "Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.1-flash-lite", True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_app_allowlist_and_confirmation_gate(self) -> None:
        with self.assertRaises(ComputerControlError):
            resolve_allowed_app_executable("powershell")

        def _llm(**_kw):
            return ChatResponse(
                text=json.dumps({"status": "matched", "action_id": "apps.open", "params": {"app_name": "notepad"}}),
                provider="mock",
                model="m",
                mode="ONLINE",
            )

        decision = self.router.route("notepad khol do", config=self.cfg, llm_sender=_llm)
        self.assertEqual(decision.status, "matched")
        self.assertEqual(decision.permission, "CONFIRM")

        # Must NOT run without explicit confirmation
        denied = self.router.execute(decision, confirmed=False, audit=self.audit)
        self.assertFalse(denied.ok)
        self.assertEqual(denied.status, "permission_required")
        self.assertEqual(self.launched, [])

        # Runs safely once confirmed
        allowed = self.router.execute(decision, confirmed=True, audit=self.audit)
        self.assertTrue(allowed.ok)
        self.assertEqual(len(self.launched), 1)
        self.assertIn("notepad", self.launched[0].lower())

    def test_url_validation_blocks_dangerous_schemes(self) -> None:
        self.assertEqual(validate_safe_url("youtube.com"), "https://youtube.com")
        self.assertEqual(validate_safe_url("https://example.com/a"), "https://example.com/a")
        for bad in ("file:///C:/Windows/System32", "javascript:alert(1)", "data:text/html,hi", ""):
            with self.assertRaises(ComputerControlError):
                validate_safe_url(bad)

        def _llm_url(**_kw):
            return ChatResponse(
                text=json.dumps({"status": "matched", "action_id": "browser.open_url", "params": {"url": "youtube.com"}}),
                provider="mock",
                model="m",
                mode="ONLINE",
            )

        decision = self.router.route("youtube kholo", config=self.cfg, llm_sender=_llm_url)
        res = self.router.execute(decision, confirmed=True, audit=self.audit)
        self.assertTrue(res.ok)
        self.assertEqual(self.opened_urls, ["https://youtube.com"])

    def test_hardware_status_returns_real_metrics(self) -> None:
        txt = get_hardware_status_text()
        self.assertIn("RAM", txt)
        self.assertIn("%", txt)

    def test_youtube_best_result_google_search_and_unicode_typing(self) -> None:
        fake_html = (
            '{"videoRenderer":{"videoId":"dQw4w9WgXcQ","title":{"runs":[{"text":"Test Song Official"}]}}}'
        )
        with httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=fake_html))) as c:
            url, title = find_top_youtube_video("test song", http_client=c)
        self.assertEqual(url, "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertEqual(title, "Test Song Official")

        # Fallback to search results page on network error
        def _boom(_r):
            raise httpx.ConnectError("offline")

        with httpx.Client(transport=httpx.MockTransport(_boom)) as c:
            fb_url, fb_title = find_top_youtube_video("kesariya", http_client=c)
        self.assertIn("youtube.com/results?search_query=kesariya", fb_url)
        self.assertEqual(fb_title, "")

        # Google search URL encoding
        self.assertEqual(build_google_search_url("weather in delhi"), "https://www.google.com/search?q=weather+in+delhi")

        # Verify SendInput x64 struct size
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(_INPUT), 40)

        typed: list[str] = []
        opened: list[str] = []
        r = SkillRouter(db_path=self.db.db_path)
        register_computer_use_actions(
            r,
            url_opener=opened.append,
            youtube_finder=lambda q: ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", f"Top {q}"),
            text_typer=typed.append,
        )

        # YouTube requires confirmation
        d_yt = r.route(
            "yt khol kar kesariya play karo",
            config=self.cfg,
            llm_sender=lambda **_kw: ChatResponse(
                text=json.dumps({"status": "matched", "action_id": "browser.youtube_play", "params": {"query": "kesariya"}}),
                provider="m", model="m", mode="ONLINE",
            ),
        )
        self.assertFalse(r.execute(d_yt, confirmed=False).ok)
        res_yt = r.execute(d_yt, confirmed=True)
        self.assertTrue(res_yt.ok)
        self.assertEqual(opened[-1], "https://www.youtube.com/watch?v=dQw4w9WgXcQ")

        # Google Search
        d_g = r.route(
            "google par python tutorial search karo",
            config=self.cfg,
            llm_sender=lambda **_kw: ChatResponse(
                text=json.dumps({"status": "matched", "action_id": "browser.google_search", "params": {"query": "python tutorial"}}),
                provider="m", model="m", mode="ONLINE",
            ),
        )
        self.assertTrue(r.execute(d_g, confirmed=True).ok)
        self.assertIn("google.com/search?q=python+tutorial", opened[-1])

        # Safe Unicode typing + length limit
        d_type = r.route(
            "ye type kar de नमस्ते hello",
            config=self.cfg,
            llm_sender=lambda **_kw: ChatResponse(
                text=json.dumps({"status": "matched", "action_id": "input.type_text", "params": {"text": "नमस्ते hello"}}),
                provider="m", model="m", mode="ONLINE",
            ),
        )
        self.assertFalse(r.execute(d_type, confirmed=False).ok)
        self.assertTrue(r.execute(d_type, confirmed=True).ok)
        self.assertEqual(typed, ["नमस्ते hello"])

        d_big = r.route(
            "type huge",
            config=self.cfg,
            llm_sender=lambda **_kw: ChatResponse(
                text=json.dumps({"status": "matched", "action_id": "input.type_text", "params": {"text": "a" * (MAX_TYPE_CHARS + 5)}}),
                provider="m", model="m", mode="ONLINE",
            ),
        )
        self.assertFalse(r.execute(d_big, confirmed=True).ok)


if __name__ == "__main__":
    unittest.main()
