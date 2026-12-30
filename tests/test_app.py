# language: Python 3.12+, file: tests/test_app.py
# run: py tests/test_app.py   (or: python -m unittest discover -s tests -v)
# target: in-process smoke tests for Link Vault — fake Gemini verdicts, real Flask routes + file store

import base64
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TMP_DIR = tempfile.mkdtemp(prefix="linkvault-test-")
LINKS_FILE = str(Path(TMP_DIR) / "links.json")

os.environ.update(
    {
        "LINKS_FILE": LINKS_FILE,
        "ADMIN_TOKEN": "admin-test-token",
        "SECRET_KEY": "test-secret-key",
        "GEMINI_API_KEY": "test-key",
        "CHANNEL_NAME": "Test Channel",
        "CHANNEL_HANDLE": "@testchannel",
        "CHANNEL_URL": "https://www.youtube.com/@testchannel",
        "MIN_CONFIDENCE": "70",
        "REQUIRE_CHANNEL_MATCH": "1",
        "SESSION_HOURS": "1",
        "SITE_NAME": "Link Vault Test",
        "UPSTASH_REDIS_REST_URL": "",
        "UPSTASH_REDIS_REST_TOKEN": "",
        "KV_REST_API_URL": "",
        "KV_REST_API_TOKEN": "",
        "VERCEL": "",
    }
)

import app as vault  # noqa: E402

# smallest valid PNG (1x1)
PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

ADMIN = {"X-Admin-Token": "admin-test-token"}

GOOD_VERDICT = {
    "is_youtube_screenshot": True,
    "subscribed": True,
    "channel_matched": True,
    "confidence": 93,
    "visible_channel": "Test Channel",
    "evidence": "Button reads 'Subscribed' next to Test Channel.",
    "reason": "Subscription to Test Channel confirmed.",
}


class VaultTests(unittest.TestCase):
    def setUp(self):
        vault.COUNTER._events.clear()
        Path(LINKS_FILE).unlink(missing_ok=True)
        self.client = vault.app.test_client()

    # -- helpers -----------------------------------------------------------
    def upload(self, data=PNG_BYTES, filename="proof.png", content_type="image/png", slug=None):
        form = {"screenshot": (io.BytesIO(data), filename, content_type)}
        if slug:
            form["slug"] = slug
        return self.client.post(
            "/api/verify",
            data=form,
            content_type="multipart/form-data",
        )

    def seed_link(self, title="Secret", url="https://example.com/secret", video_url=None):
        payload = {"title": title, "url": url, "description": "seeded", "tag": "test"}
        if video_url is not None:
            payload["video_url"] = video_url
        res = self.client.post("/api/admin/links", json=payload, headers=ADMIN)
        self.assertEqual(res.status_code, 201)
        return res.get_json()["link"]

    # -- public config -----------------------------------------------------
    def test_config(self):
        res = self.client.get("/api/config")
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body["channel"]["name"], "Test Channel")
        self.assertEqual(body["channel"]["handle"], "@testchannel")
        self.assertTrue(body["ai_configured"])
        self.assertTrue(body["secret_configured"])
        self.assertTrue(body["admin_configured"])
        self.assertEqual(body["storage"], "file")
        self.assertEqual(body["min_confidence"], 70)
        self.assertTrue(body["require_channel_match"])

    def test_brand_icon_assets_and_default_site_name(self):
        with mock.patch.dict(os.environ, {"SITE_NAME": ""}):
            body = self.client.get("/api/config").get_json()
        self.assertEqual(body["site_name"], "Uzzal X Cheats")
        for path, mime in (
            ("/favicon.ico", "image/x-icon"),
            ("/favicon-32.png", "image/png"),
            ("/apple-touch-icon.png", "image/png"),
            ("/icon-192.png", "image/png"),
            ("/img/logo.png", "image/png"),
            ("/site.webmanifest", "json"),
        ):
            res = self.client.get(path)
            self.assertEqual(res.status_code, 200, path)
            self.assertIn(mime, res.headers["Content-Type"], path)
        html_text = self.client.get("/").get_data(as_text=True)
        self.assertIn("/img/logo.png", html_text)
        self.assertIn("/favicon.ico", html_text)
        self.assertIn("Uzzal X Cheats", html_text)

    def test_health_and_unknown_route(self):
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        res = self.client.get("/api/nope")
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.get_json()["error"], "not_found")

    def test_admin_redirect(self):
        res = self.client.get("/admin")
        self.assertEqual(res.status_code, 302)
        self.assertTrue(res.headers["Location"].endswith("/admin.html"))

    # -- verification gate -------------------------------------------------
    def test_links_locked_without_cookie(self):
        self.seed_link()
        res = self.client.get("/api/links")
        self.assertEqual(res.status_code, 401)
        self.assertEqual(res.get_json()["error"], "verification_required")

    def test_verify_rejects_non_image(self):
        res = self.upload(data=b"this is not an image", filename="x.txt", content_type="text/plain")
        self.assertEqual(res.status_code, 415)
        self.assertEqual(res.get_json()["error"], "bad_type")

    def test_verify_requires_file(self):
        res = self.client.post("/api/verify")
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.get_json()["error"], "no_file")

    def test_verify_pass_unlocks_links(self):
        self.seed_link()
        self.assertEqual(self.client.get("/api/links").status_code, 401)

        with mock.patch.object(vault, "call_gemini_verify", return_value=dict(GOOD_VERDICT)):
            res = self.upload()

        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertTrue(body["verified"])
        self.assertEqual(body["confidence"], 93)
        self.assertTrue(body["checks"]["subscribed"])
        self.assertIn("vault_pass", res.headers.get("Set-Cookie", ""))
        self.assertIn("HttpOnly", res.headers.get("Set-Cookie", ""))

        # session endpoint agrees
        self.assertTrue(self.client.get("/api/session").get_json()["verified"])

        # a plain channel token (no short-link slug) never lists any saved link
        res = self.client.get("/api/links")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["links"], [])
        self.assertEqual(res.get_json()["count"], 0)

        # tampered cookie is rejected
        self.client.set_cookie("vault_pass", "tampered.signature")
        self.assertEqual(self.client.get("/api/links").status_code, 401)

        # clear session locks again
        self.assertEqual(self.client.post("/api/session/clear").status_code, 200)
        self.assertEqual(self.client.get("/api/links").status_code, 401)

    def test_verify_fail_keeps_vault_locked(self):
        bad = dict(GOOD_VERDICT, subscribed=False, confidence=35, reason="The Subscribe button is still red.")
        with mock.patch.object(vault, "call_gemini_verify", return_value=bad):
            res = self.upload()

        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertFalse(body["verified"])
        self.assertFalse(body["checks"]["subscribed"])
        self.assertNotIn("vault_pass", res.headers.get("Set-Cookie", ""))
        self.assertEqual(self.client.get("/api/links").status_code, 401)

    def test_low_confidence_fails(self):
        with mock.patch.object(vault, "call_gemini_verify", return_value=dict(GOOD_VERDICT, confidence=55)):
            res = self.upload()
        self.assertFalse(res.get_json()["verified"])

    def test_channel_mismatch_fails(self):
        with mock.patch.object(vault, "call_gemini_verify", return_value=dict(GOOD_VERDICT, channel_matched=False)):
            res = self.upload()
        body = res.get_json()
        self.assertFalse(body["verified"])
        self.assertFalse(body["checks"]["channel_matched"])

    def test_other_channel_handle_forced_fail(self):
        verdict = dict(GOOD_VERDICT, visible_channel="Some Other Creator (@someoneelse)", channel_matched=True, subscribed=True)
        with mock.patch.object(vault, "call_gemini_verify", return_value=verdict):
            res = self.upload()
        body = res.get_json()
        self.assertFalse(body["verified"])
        self.assertFalse(body["checks"]["channel_matched"])
        self.assertFalse(body["checks"]["subscribed"])
        self.assertIn("@testchannel", body["reason"])
        self.assertIn("@someoneelse", body["evidence"])

    def test_target_handle_in_visible_channel_still_passes(self):
        verdict = dict(GOOD_VERDICT, visible_channel="Test Channel (@testchannel)")
        with mock.patch.object(vault, "call_gemini_verify", return_value=verdict):
            res = self.upload()
        self.assertTrue(res.get_json()["verified"])

    def test_default_channel_is_locked(self):
        with mock.patch.dict(os.environ, {"CHANNEL_NAME": "", "CHANNEL_HANDLE": "", "CHANNEL_URL": ""}):
            s = vault.get_settings()
        self.assertEqual(s["channel_name"], "Uzzal X Cheats")
        self.assertEqual(s["channel_handle"], "@uzzalxcheats")
        self.assertEqual(s["channel_url"], "https://www.youtube.com/@uzzalxcheats")
        self.assertTrue(s["require_channel_match"])

    def test_non_youtube_screenshot_fails(self):
        with mock.patch.object(vault, "call_gemini_verify", return_value=dict(GOOD_VERDICT, is_youtube_screenshot=False)):
            res = self.upload()
        body = res.get_json()
        self.assertFalse(body["verified"])
        self.assertFalse(body["checks"]["youtube_ui"])

    def test_channel_match_optional_when_disabled(self):
        with mock.patch.dict(os.environ, {"REQUIRE_CHANNEL_MATCH": "0"}):
            with mock.patch.object(vault, "call_gemini_verify", return_value=dict(GOOD_VERDICT, channel_matched=False)):
                res = self.upload()
        self.assertTrue(res.get_json()["verified"])

    # -- short links -------------------------------------------------------
    def test_short_link_goes_to_gate_then_redirects_after_verify(self):
        link = self.seed_link(title="Shorty", url="https://example.com/shorty")
        slug = link["slug"]
        self.assertRegex(slug, r"^[a-z0-9]{6}$")
        self.assertEqual(link["short_path"], f"/s/{slug}")
        self.assertTrue(link["short_url"].endswith(f"/s/{slug}"))

        # not verified → bounced to the gate with the slug remembered
        res = self.client.get(f"/s/{slug}")
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res.headers["Location"], f"/?s={slug}")

        # after a passing screenshot the unlock cookie exists → real redirect
        with mock.patch.object(vault, "call_gemini_verify", return_value=dict(GOOD_VERDICT)):
            self.upload()
        res = self.client.get(f"/s/{slug}")
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res.headers["Location"], "https://example.com/shorty")

    def test_short_link_unknown_is_404_page(self):
        res = self.client.get("/s/nosuch")
        self.assertEqual(res.status_code, 404)
        self.assertIn("text/html", res.headers["Content-Type"])
        self.assertIn("Link not found", res.get_data(as_text=True))

    def test_short_slugs_are_unique_and_not_listed_publicly(self):
        a = self.seed_link(title="A", url="https://example.com/a")
        b = self.seed_link(title="B", url="https://example.com/b")
        self.assertNotEqual(a["slug"], b["slug"])

        # admin sees both short links
        admin_links = self.client.get("/api/admin/links", headers=ADMIN).get_json()["links"]
        self.assertEqual({l["slug"] for l in admin_links}, {a["slug"], b["slug"]})
        for l in admin_links:
            self.assertTrue(l["short_url"].endswith(f"/s/{l['slug']}"))
            self.assertTrue(l["short_path"].startswith("/s/"))

        # direct visitor (even after a plain channel verify) gets no list at all
        with mock.patch.object(vault, "call_gemini_verify", return_value=dict(GOOD_VERDICT)):
            self.upload()
        res = self.client.get("/api/links")
        self.assertEqual(res.get_json()["links"], [])

    def test_legacy_links_without_slug_get_one_from_id(self):
        Path(LINKS_FILE).write_text(
            '[{"id":"abc123def0","title":"Old","url":"https://example.com/old","description":"","tag":"","added_at":""}]',
            encoding="utf-8",
        )
        res = self.client.get("/admin").headers  # touch nothing, just ensure app alive
        res = self.client.get("/s/abc123def0")
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res.headers["Location"], "/?s=abc123def0")

    def test_ai_failure_returns_502(self):
        with mock.patch.object(vault, "call_gemini_verify", side_effect=vault.AiUnavailable("boom")):
            res = self.upload()
        self.assertEqual(res.status_code, 502)
        self.assertEqual(res.get_json()["error"], "ai_unavailable")
        self.assertEqual(self.client.get("/api/links").status_code, 401)

    def test_missing_api_key_returns_503(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            res = self.upload()
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.get_json()["error"], "ai_not_configured")

    def test_vercel_without_secret_key_refuses_verify(self):
        with mock.patch.object(vault, "IS_VERCEL", True), mock.patch.dict(os.environ, {"SECRET_KEY": ""}):
            res = self.upload()
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.get_json()["error"], "server_not_configured")

    def test_verify_rate_limit(self):
        bad = dict(GOOD_VERDICT, subscribed=False)
        with mock.patch.object(vault, "call_gemini_verify", return_value=bad):
            for _ in range(8):
                self.assertEqual(self.upload().status_code, 200)
            ninth = self.upload()
        self.assertEqual(ninth.status_code, 429)
        self.assertEqual(ninth.get_json()["error"], "rate_limited")

    # -- token parsing -----------------------------------------------------
    def test_token_scope_and_expiry(self):
        token = vault.make_token("unlock", 60)
        self.assertIsNotNone(vault.read_token(token, "unlock"))
        self.assertIsNone(vault.read_token(token, "admin"))
        expired = vault.make_token("unlock", -10)
        self.assertIsNone(vault.read_token(expired, "unlock"))
        self.assertIsNone(vault.read_token("garbage", "unlock"))

    # -- admin CRUD --------------------------------------------------------
    def test_admin_requires_token(self):
        self.assertEqual(self.client.get("/api/admin/links").status_code, 401)
        res = self.client.get("/api/admin/links", headers={"X-Admin-Token": "wrong"})
        self.assertEqual(res.status_code, 401)
        # bearer form works too
        res = self.client.get("/api/admin/links", headers={"Authorization": "Bearer admin-test-token"})
        self.assertEqual(res.status_code, 200)

    def test_admin_not_configured(self):
        with mock.patch.dict(os.environ, {"ADMIN_TOKEN": ""}):
            res = self.client.get("/api/admin/links", headers=ADMIN)
        self.assertEqual(res.status_code, 503)
        self.assertEqual(res.get_json()["error"], "admin_not_configured")

    def test_admin_crud_cycle(self):
        created = self.seed_link(title="Docs", url="https://example.com/docs")
        link_id = created["id"]
        self.assertTrue(link_id)

        res = self.client.get("/api/admin/links", headers=ADMIN)
        self.assertEqual(res.get_json()["count"], 1)
        self.assertEqual(res.get_json()["backend"], "file")

        res = self.client.put(f"/api/admin/links/{link_id}", json={"title": "Docs v2"}, headers=ADMIN)
        self.assertEqual(res.status_code, 200)
        updated = res.get_json()["link"]
        self.assertEqual(updated["title"], "Docs v2")
        self.assertEqual(updated["url"], "https://example.com/docs")

        res = self.client.delete(f"/api/admin/links/{link_id}", headers=ADMIN)
        self.assertEqual(res.status_code, 200)
        res = self.client.delete(f"/api/admin/links/{link_id}", headers=ADMIN)
        self.assertEqual(res.status_code, 404)

        res = self.client.get("/api/admin/links", headers=ADMIN)
        self.assertEqual(res.get_json()["count"], 0)

    def test_admin_rejects_bad_payloads(self):
        cases = [
            {"title": "Bad scheme", "url": "javascript:alert(1)"},
            {"title": "No scheme", "url": "example.com/x"},
            {"title": "", "url": "https://example.com"},
            {"title": "x" * 141, "url": "https://example.com"},
            {"title": "ok", "url": "https://example.com", "tag": "t" * 31},
            {"title": "ok", "url": "https://example.com", "description": "d" * 601},
        ]
        for payload in cases:
            res = self.client.post("/api/admin/links", json=payload, headers=ADMIN)
            self.assertEqual(res.status_code, 400, msg=f"payload should fail: {payload!r}")

    def test_admin_update_unknown_id(self):
        res = self.client.put("/api/admin/links/doesnotexist", json={"title": "x"}, headers=ADMIN)
        self.assertEqual(res.status_code, 404)

    # -- content type sniffing ---------------------------------------------
    def test_sniff_image_mime(self):
        self.assertEqual(vault.sniff_image_mime(PNG_BYTES), "image/png")
        self.assertEqual(vault.sniff_image_mime(b"\xff\xd8\xff\xe0" + b"0" * 10), "image/jpeg")
        self.assertEqual(vault.sniff_image_mime(b"RIFF1234WEBP" + b"0" * 10), "image/webp")
        self.assertIsNone(vault.sniff_image_mime(b"GIF89a...."))

    # -- verdict coercion --------------------------------------------------
    def test_coerce_verdict_clamps(self):
        raw = {
            "is_youtube_screenshot": "true",
            "subscribed": 1,
            "channel_matched": True,
            "confidence": 999,
            "visible_channel": "X" * 300,
            "evidence": None,
            "reason": "ok",
        }
        out = vault.coerce_verdict(raw)
        self.assertTrue(out["is_youtube_screenshot"])
        self.assertTrue(out["subscribed"])
        self.assertEqual(out["confidence"], 100)
        self.assertEqual(len(out["visible_channel"]), 120)
        self.assertEqual(out["evidence"], "")
        self.assertEqual(out["channel_subscribe_state"], "not_visible")
        self.assertFalse(out["liked"])

    # -- per-link like + comment task (setup video) -------------------------
    TASK_VERDICT = {
        "is_youtube_screenshot": True,
        "subscribed": True,
        "channel_matched": True,
        "confidence": 91,
        "visible_channel": "Test Channel (@testchannel)",
        "video_matched": True,
        "liked": True,
        "commented": True,
        "channel_subscribe_state": "subscribed",
        "evidence": "Filled thumbs-up and posted comment visible on the target video.",
        "reason": "Like and comment confirmed.",
    }

    def test_parse_youtube_video_id_variants(self):
        cases = {
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ": "dQw4w9WgXcQ",
            "https://youtu.be/dQw4w9WgXcQ?t=5": "dQw4w9WgXcQ",
            "https://www.youtube.com/shorts/dQw4w9WgXcQ": "dQw4w9WgXcQ",
            "https://www.youtube.com/live/dQw4w9WgXcQ": "dQw4w9WgXcQ",
            "https://www.youtube.com/embed/dQw4w9WgXcQ": "dQw4w9WgXcQ",
            "https://m.youtube.com/watch?app=desktop&v=dQw4w9WgXcQ": "dQw4w9WgXcQ",
        }
        for url, vid in cases.items():
            self.assertEqual(vault.parse_youtube_video_id(url), vid, url)
        for bad in ("", "https://example.com/watch?v=dQw4w9WgXcQ", "https://www.youtube.com/", "nope"):
            self.assertIsNone(vault.parse_youtube_video_id(bad), bad)

    def test_admin_add_link_with_video_canonicalizes_it(self):
        with mock.patch.object(vault, "resolve_video", wraps=vault.resolve_video), mock.patch.object(
            vault.urllib.request, "urlopen", side_effect=OSError("offline")
        ):
            link = self.seed_link(video_url="https://youtu.be/dQw4w9WgXcQ")
        self.assertEqual(link["video_id"], "dQw4w9WgXcQ")
        self.assertEqual(link["video_url"], "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertIn("i.ytimg.com/vi/dQw4w9WgXcQ", link["video_thumbnail"])

    def test_admin_rejects_non_youtube_video_url(self):
        for bad in ("https://vimeo.com/12345", "javascript:alert(1)", "not a url", "https://youtu.be/short"):
            res = self.client.post(
                "/api/admin/links",
                json={"title": "Bad", "url": "https://example.com/x", "video_url": bad},
                headers=ADMIN,
            )
            self.assertEqual(res.status_code, 400, msg=bad)

    def test_admin_can_edit_and_clear_video_url(self):
        link = self.seed_link(video_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        with mock.patch.object(vault.urllib.request, "urlopen", side_effect=OSError("offline")):
            res = self.client.put(
                f"/api/admin/links/{link['id']}",
                json={"video_url": "https://www.youtube.com/shorts/abcdefghijk"},
                headers=ADMIN,
            )
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.get_json()["link"]["video_id"], "abcdefghijk")
            res = self.client.put(f"/api/admin/links/{link['id']}", json={"video_url": ""}, headers=ADMIN)
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.get_json()["link"]["video_id"], "")

    def test_gate_endpoint_returns_task_video_not_destination(self):
        link = self.seed_link(
            title="Task link",
            url="https://example.com/hidden-dest",
            video_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        res = self.client.get(f"/api/gate/{link['slug']}")
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body["mode"], "task")
        self.assertFalse(body["already_verified"])
        self.assertEqual(body["video"]["id"], "dQw4w9WgXcQ")
        self.assertEqual(body["video"]["url"], "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertNotIn("hidden-dest", res.get_data(as_text=True))
        self.assertEqual(self.client.get("/api/gate/nosuch").status_code, 404)

    def test_task_link_requires_like_and_comment_then_redirects(self):
        link = self.seed_link(url="https://example.com/reward", video_url="https://youtu.be/dQw4w9WgXcQ")
        slug = link["slug"]

        # click short link → gate
        res = self.client.get(f"/s/{slug}")
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res.headers["Location"], f"/?s={slug}")

        # missing like → fails, no cookie, and the destination URL never appears in the failure
        with mock.patch.object(vault, "call_gemini_verify", return_value=dict(self.TASK_VERDICT, liked=False)) as gem:
            res = self.upload(slug=slug)
        self.assertFalse(res.get_json()["verified"])
        self.assertEqual(res.get_json()["mode"], "task")
        self.assertNotIn("target_url", res.get_json())
        self.assertNotIn("details", res.get_json())
        self.assertNotIn("https://example.com/reward", res.get_data(as_text=True))
        self.assertNotIn("vault_pass", res.headers.get("Set-Cookie", ""))
        self.assertIsNotNone(gem.call_args.args[2])  # target link passed to the AI checker

        # missing comment → fails
        with mock.patch.object(vault, "call_gemini_verify", return_value=dict(self.TASK_VERDICT, commented=False)):
            self.assertFalse(self.upload(slug=slug).get_json()["verified"])

        # wrong video → fails
        with mock.patch.object(vault, "call_gemini_verify", return_value=dict(self.TASK_VERDICT, video_matched=False)):
            self.assertFalse(self.upload(slug=slug).get_json()["verified"])

        # subscribe button visibly red → fails
        with mock.patch.object(
            vault, "call_gemini_verify", return_value=dict(self.TASK_VERDICT, channel_subscribe_state="not_subscribed")
        ):
            self.assertFalse(self.upload(slug=slug).get_json()["verified"])

        # the task is not complete yet: gate stays locked, no destination URL in the brief
        brief = self.client.get(f"/api/gate/{slug}").get_json()
        self.assertFalse(brief["already_verified"])
        self.assertNotIn("target_url", brief)

        # all good → token bound to this slug; verify response reveals ONLY this link
        with mock.patch.object(vault, "call_gemini_verify", return_value=dict(self.TASK_VERDICT)):
            res = self.upload(slug=slug)
        body = res.get_json()
        self.assertTrue(body["verified"])
        self.assertEqual(body["checks"]["liked"], True)
        self.assertEqual(body["checks"]["commented"], True)
        self.assertEqual(body["target_url"], "https://example.com/reward")

        # gate brief now reveals the destination + link details; /api/links shows only this link
        brief = self.client.get(f"/api/gate/{slug}").get_json()
        self.assertTrue(brief["already_verified"])
        self.assertEqual(brief["target_url"], "https://example.com/reward")
        self.assertEqual(brief["details"]["description"], "seeded")
        self.assertEqual(brief["details"]["url"], "https://example.com/reward")
        self.assertEqual(brief["details"]["video"]["id"], "dQw4w9WgXcQ")
        self.assertEqual(body["details"]["description"], "seeded")
        self.assertEqual(body["details"]["video"]["id"], "dQw4w9WgXcQ")
        listed = self.client.get("/api/links").get_json()["links"]
        self.assertEqual([l["slug"] for l in listed], [slug])

        # short link itself still redirects
        res = self.client.get(f"/s/{slug}")
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res.headers["Location"], "https://example.com/reward")

    def test_task_token_does_not_unlock_other_task_links(self):
        a = self.seed_link(title="A", url="https://example.com/a", video_url="https://youtu.be/dQw4w9WgXcQ")
        b = self.seed_link(title="B", url="https://example.com/b", video_url="https://youtu.be/abcdefghijk")
        with mock.patch.object(vault, "call_gemini_verify", return_value=dict(self.TASK_VERDICT)):
            self.assertTrue(self.upload(slug=a["slug"]).get_json()["verified"])
        # A opens…
        res = self.client.get(f"/s/{a['slug']}")
        self.assertEqual(res.headers["Location"], "https://example.com/a")
        # …B still needs its own like + comment task
        res = self.client.get(f"/s/{b['slug']}")
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res.headers["Location"], f"/?s={b['slug']}")
        self.assertFalse(self.client.get(f"/api/gate/{b['slug']}").get_json()["already_verified"])

    def test_task_prompt_names_target_video(self):
        s = vault.get_settings()
        link = {
            "video_id": "dQw4w9WgXcQ",
            "video_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "video_title": "Setup Guide",
            "video_author": "Test Channel",
        }
        system_text, user_text = vault.build_verify_prompts(s, link)
        self.assertIn("LIKED and COMMENTED", user_text)
        self.assertIn("Setup Guide", user_text)
        self.assertIn("dQw4w9WgXcQ", user_text)
        self.assertIn("commented", system_text.lower())

    def test_legacy_link_without_video_still_uses_channel_gate(self):
        link = self.seed_link(url="https://example.com/legacy")
        body = self.client.get(f"/api/gate/{link['slug']}").get_json()
        self.assertEqual(body["mode"], "channel")
        self.assertIsNone(body["video"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
