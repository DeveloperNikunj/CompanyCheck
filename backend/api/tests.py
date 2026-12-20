import json
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, override_settings

from . import services
from .openrouter import _provider_error_message, verify_company
from .security import safe_web_url


class CompanyCheckApiTests(SimpleTestCase):
    def test_health_reports_database_disabled(self):
        response = self.client.get("/api/health")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["database"])

    def test_local_company_list_is_available_without_live_services(self):
        response = self.client.get("/api/companies")

        self.assertEqual(response.status_code, 200)
        self.assertGreater(response.json()["count"], 0)
        self.assertTrue(response.json()["companies"])

    def test_director_name_returns_local_company_associations(self):
        response = self.client.get(
            "/api/director/companies",
            {"name": "ANANTHARAMAN RADHAKRISHNAN", "live": "false"},
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["found"])
        self.assertEqual(data["companies"][0]["company_name"], "INFOSYS BPM LIMITED")

    @patch("api.views.services.validate_startup")
    def test_startup_certificate_can_be_checked_without_entity_name(self, validate):
        validate.return_value = {"ok": True, "found": False}
        response = self.client.post(
            "/api/startup/validate",
            data=json.dumps({"certificate_number": "DIPP260"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        validate.assert_called_once_with("", "DIPP260", "recognition")

    @patch("api.views.services.check_company_certificates")
    def test_company_certificates_endpoint_returns_both_statuses(self, check_certificates):
        check_certificates.return_value = {
            "company_name": "Example Pvt Ltd",
            "certificates": {
                "recognition": {"ok": True, "found": True},
                "eighty_iac": {"ok": True, "found": False},
            },
        }
        response = self.client.post(
            "/api/company/certificates",
            data=json.dumps({"company_name": "Example Pvt Ltd"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()["certificates"]
        self.assertTrue(data["recognition"]["found"])
        self.assertFalse(data["eighty_iac"]["found"])
        check_certificates.assert_called_once_with("Example Pvt Ltd")

    @patch("api.services.validate_startup")
    def test_company_certificate_check_covers_recognition_and_eighty_iac(self, validate):
        validate.side_effect = lambda name, number, cert_type: {
            "ok": True,
            "found": cert_type == "recognition",
            "certificate_type_label": cert_type,
        }

        result = services.check_company_certificates("Example Pvt Ltd")

        self.assertTrue(result["certificates"]["recognition"]["found"])
        self.assertFalse(result["certificates"]["eighty_iac"]["found"])
        self.assertEqual(validate.call_count, 2)

    def test_web_sources_only_allow_https_urls(self):
        self.assertEqual(
            safe_web_url("https://example.com/company"),
            "https://example.com/company",
        )
        self.assertIsNone(safe_web_url("javascript:alert(1)"))
        self.assertIsNone(safe_web_url("http://example.com/company"))

    def test_openrouter_rate_limit_error_is_explained(self):
        message = _provider_error_message(
            429, {"error": {"message": "private provider detail"}},
        )

        self.assertIn("free-model quota or rate limit", message)
        self.assertNotIn("private provider detail", message)

    @override_settings(OPENROUTER_API_KEY="")
    def test_openrouter_returns_actionable_error_when_key_is_missing(self):
        response = self.client.post(
            "/api/company/verify",
            data=json.dumps({"company_name": "Example Pvt Ltd"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["available"])
        self.assertIn("OPENROUTER_API_KEY", response.json()["error"])

    @patch("api.services.openrouter.verify_company")
    def test_failed_openrouter_verification_is_not_cached(self, verify):
        verify.side_effect = services.openrouter.OpenRouterUnavailableError("quota exceeded")
        services.VERIFY_CACHE.clear()
        try:
            services.verify_company_openrouter("Retry Example Ltd")
            services.verify_company_openrouter("Retry Example Ltd")
        finally:
            services.VERIFY_CACHE.clear()

        self.assertEqual(verify.call_count, 2)

    @override_settings(
        OPENROUTER_API_KEY="test-openrouter-key",
        OPENROUTER_MODEL="openrouter/free",
        OPENROUTER_TIMEOUT=40,
    )
    @patch("api.openrouter.requests.post")
    def test_openrouter_uses_free_router_web_search_and_parses_citations(self, post):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "model": "provider/model:free",
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "verdict": "confirmed",
                        "registered_name": "Example Pvt Ltd",
                        "business_nature": "Software services.",
                        "summary": "The company is listed in official records.",
                        "evidence": "Official company registry.",
                    }),
                    "annotations": [{
                        "type": "url_citation",
                        "url_citation": {
                            "url": "https://example.com/registry",
                            "title": "Company registry",
                        },
                    }],
                },
            }],
        }
        post.return_value = response

        result = verify_company("Example Pvt Ltd")

        self.assertTrue(result["verified"])
        self.assertEqual(result["model"], "provider/model:free")
        self.assertEqual(result["sources"][0]["url"], "https://example.com/registry")
        request = post.call_args
        self.assertEqual(request.args[0], "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(request.kwargs["headers"]["Authorization"], "Bearer test-openrouter-key")
        self.assertEqual(request.kwargs["json"]["model"], "openrouter/free")
        self.assertEqual(request.kwargs["json"]["plugins"], [{"id": "web", "max_results": 5}])
