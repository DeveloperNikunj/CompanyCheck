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

    def test_live_llp_profile_keeps_llpin_and_uses_llp_url(self):
        profile = {
            "company_name": "ACME SERVICES LLP",
            "llpin": "ADF-0001",
            "incorporation_date": "2026-12-14",
            "directors": [],
            "gst_details": [],
        }

        result = services._live_profile(profile)

        self.assertEqual(result["llpin"], "ADF-0001")
        self.assertEqual(result["identifier"], "ADF-0001")
        self.assertEqual(
            result["profile_url"],
            "https://www.falconebiz.com/LLP/ACME-SERVICES-LLP-ADF-0001",
        )

    @patch("api.services.fc._request")
    @patch("api.services.fc.build_session")
    def test_live_director_companies_parses_llp_links(self, build_session, request):
        request.return_value = (
            '<a href="https://www.falconebiz.com/LLP/'
            'NIWASCARE-SERVICES-LLP-ADF-0439">NIWASCARE SERVICES LLP</a>'
        )

        cards = services._live_director_companies("12105608/MANJU")

        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["identifier"], "ADF-0439")
        self.assertEqual(cards[0]["llpin"], "ADF-0439")
        self.assertIsNone(cards[0]["cin"])

    @patch("api.services.sv.post_validation_request")
    @patch("api.services.sv.build_payload", return_value={"dippNumber": "", "entityName": "Retry Startup"})
    @patch("api.services.sv.create_session")
    def test_failed_startup_validation_is_not_cached(self, create_session, build_payload, post):
        post.side_effect = RuntimeError("service unavailable")
        services._STARTUP_CACHE.clear()
        try:
            first = services.validate_startup("Retry Startup", "", "recognition")
            second = services.validate_startup("Retry Startup", "", "recognition")
        finally:
            services._STARTUP_CACHE.clear()

        self.assertFalse(first["ok"])
        self.assertFalse(second["ok"])
        self.assertEqual(post.call_count, 2)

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

    @patch("api.services.fc.build_session")
    @patch("api.services.fc.fetch_company_profile")
    def test_failed_live_company_lookup_is_not_cached_and_reports_error(self, fetch_profile, build_session):
        fetch_profile.side_effect = services.fc.HttpError(403, "https://www.falconebiz.com/company/x")
        services.PROFILE_CACHE.clear()
        try:
            first = services.get_company("Unknown Example Pvt Ltd")
            second = services.get_company("Unknown Example Pvt Ltd")
        finally:
            services.PROFILE_CACHE.clear()

        self.assertEqual(fetch_profile.call_count, 2)
        self.assertFalse(first["found"])
        self.assertEqual(first["live_error"], "HttpError:403")
        self.assertIn("live lookup failed", first["error"])
        self.assertEqual(second["live_error"], "HttpError:403")

    @patch("api.services.fc.build_session")
    @patch("api.services.fc.fetch_company_profile")
    def test_local_company_fallback_is_not_cached_when_live_lookup_fails(self, fetch_profile, build_session):
        fetch_profile.side_effect = services.fc.HttpError(403, "https://www.falconebiz.com/company/x")
        services.PROFILE_CACHE.clear()
        try:
            first = services.get_company("INFOSYS BPM LIMITED")
            second = services.get_company("INFOSYS BPM LIMITED")
        finally:
            services.PROFILE_CACHE.clear()

        self.assertEqual(fetch_profile.call_count, 2)
        self.assertTrue(first["found"])
        self.assertEqual(first["source"], "local")
        self.assertEqual(first["live_error"], "HttpError:403")
        self.assertTrue(second["found"])

    @patch("api.services._live_director_companies")
    def test_failed_live_director_lookup_is_not_cached(self, live_companies):
        live_companies.side_effect = services.fc.HttpError(403, "https://www.falconebiz.com/director/x")
        services.VERIFY_CACHE.clear()
        try:
            first = services.get_director_companies(name="MANJU", din="12105608")
            second = services.get_director_companies(name="MANJU", din="12105608")
        finally:
            services.VERIFY_CACHE.clear()

        self.assertEqual(live_companies.call_count, 2)
        self.assertFalse(first["found"])
        self.assertEqual(first["live_error"], "HttpError:403")
        self.assertEqual(second["live_error"], "HttpError:403")

    def test_falconebiz_proxy_is_configurable_from_environment(self):
        with patch.dict("os.environ", {"FALCONEBIZ_PROXY_URL": "http://proxy.example:8080"}):
            session = services.fc.build_session()
        self.assertEqual(session.proxies.get("https"), "http://proxy.example:8080")
        self.assertEqual(session.proxies.get("http"), "http://proxy.example:8080")

        with patch.dict("os.environ", {"FALCONEBIZ_PROXY_URL": "file:///etc/passwd"}):
            session = services.fc.build_session()
        self.assertNotIn("https", session.proxies)
