import io
import json
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from .connectors import jobicy, remotive, tecnoempleo
from .connectors.common import BoardError
from .matching import find_matches, posting_identity
from .models import Application, ApplicationStatus, Criteria, CVProfile, JobBoard, SearchSnapshot
from .tests import AuthenticatedTestCase


JOBICY_JOB = {
    "jobTitle": "Backend Engineer", "companyName": "Acme", "url": "https://jobicy.com/jobs/1",
    "jobGeo": "Spain", "jobDescription": "<p>Use Python &amp; Django.</p>",
}
REMOTIVE_JOB = {
    "title": "Python Engineer", "company_name": "Acme", "url": "https://remotive.com/remote-jobs/1",
    "candidate_required_location": "Worldwide", "description": "<p>Build APIs.</p>",
}
RSS_ITEM = """
<item><title>Python Junior</title><link>https://www.tecnoempleo.com/rf-123</link>
<description><![CDATA[<b>Empresa:</b>&nbsp;Ejemplo<br /><b>Provincia:</b>&nbsp;Bizkaia<br />
<b>Población:</b>&nbsp;Bilbao<br /><b>Descripción:</b>&nbsp;Crear APIs.<br />
<b>Tecnologías:</b>&nbsp;Python<br /><b>Experiencia:</b>&nbsp;2 años<br />
Descubre más: https://www.tecnoempleo.com/rf-123]]></description>
</item>"""


def rss(items):
    return io.BytesIO(f"<rss><channel>{items}</channel></rss>".encode())


class PortalFeedTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    @patch("offers.connectors.jobicy.fetch_json")
    def test_jobicy_pagination_preserves_scope_and_filters_locally(self, fetch):
        senior = dict(JOBICY_JOB, jobTitle="Senior Python", url="https://jobicy.com/jobs/2")
        expired = dict(JOBICY_JOB, url="https://jobicy.com/jobs/3", expiryDate="2020-01-01T10:00:00Z")
        fetch.side_effect = [
            {"jobs": [JOBICY_JOB, expired], "hasMore": True, "nextCursor": "abc+/="},
            {"jobs": [JOBICY_JOB, senior, dict(JOBICY_JOB, url="javascript:alert(1)")], "hasMore": False},
        ]
        jobs = jobicy.fetch_board(10)
        self.assertEqual(len(jobs), 2)
        params = parse_qs(urlsplit(fetch.call_args.args[0].full_url).query)
        self.assertEqual(params, {"cursor": ["abc+/="], "count": ["100"], "geo": ["spain"]})
        matches = find_matches(jobs, Criteria(keywords="Python", modality="remote"))
        self.assertEqual(len(matches), 1)
        self.assertIn("Python & Django", matches[0].offer.description)
        self.assertFalse(matches[0].pending)
        self.assertFalse(find_matches(jobs, Criteria(modality="hybrid")))

    @patch("offers.connectors.jobicy.fetch_json")
    def test_incomplete_pagination_is_reported_and_not_cached(self, fetch):
        fetch.return_value = {"jobs": [JOBICY_JOB], "hasMore": True, "nextCursor": "same"}
        with self.assertRaises(BoardError):
            jobicy.fetch_board(10)
        fetch.return_value = {"jobs": []}
        self.assertEqual(jobicy.fetch_board(10), [])
        self.assertEqual(fetch.call_count, 3)

    @patch("offers.connectors.remotive.fetch_json")
    def test_remotive_reuses_feed_across_searches_and_preserves_original_url(self, fetch):
        fetch.return_value = {"jobs": [REMOTIVE_JOB, dict(REMOTIVE_JOB, candidate_required_location="US only")]}
        jobs = remotive.fetch_board(10)
        self.assertEqual(remotive.fetch_board(10), jobs)
        fetch.assert_called_once()
        matches = find_matches(jobs, Criteria())
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].links, (("Remotive", REMOTIVE_JOB["url"]),))
        self.assertFalse(matches[0].pending)

    @patch("offers.connectors.common.urlopen")
    def test_rss_metadata_and_remote_eligibility(self, fetch):
        remote = RSS_ITEM.replace("Bizkaia", "100% En remoto").replace("Bilbao", "").replace("123", "124")
        abroad = remote.replace("100% En remoto", "Portugal").replace("124", "125")
        fetch.return_value = rss(RSS_ITEM + remote + abroad)
        jobs = tecnoempleo.fetch_board(10)
        self.assertEqual(jobs[0].company, "Ejemplo")
        self.assertEqual(jobs[0].location, "Bilbao, Bizkaia")
        self.assertEqual(jobs[0].country_code, "ES")
        self.assertNotIn("Descubre más", jobs[0].description)
        matches = find_matches(jobs, Criteria(keywords="Python"))
        self.assertEqual([m.pending for m in matches], [False, True])
        self.assertEqual(matches[1].modality, "Remota")
        self.assertIn("2 años", matches[1].experience)

    @patch("offers.connectors.common.urlopen")
    def test_invalid_rss(self, fetch):
        for data in (b"<broken", b"<html/>"):
            fetch.return_value = io.BytesIO(data)
            with self.assertRaises(BoardError):
                tecnoempleo.fetch_board(10)


class PortalSearchTests(AuthenticatedTestCase):
    @patch("offers.connectors.common.urlopen")
    def test_portals_in_catalog_search_coverage_and_partial_failure(self, fetch):
        cache.clear()
        self.addCleanup(cache.clear)
        JobBoard.objects.exclude(source__in=JobBoard.PORTALS).update(enabled=False)
        self.assertEqual(JobBoard.objects.filter(enabled=True).count(), 3)
        board = JobBoard.objects.get(source="Jobicy")
        board.token = "company"
        with self.assertRaises(ValidationError):
            board.full_clean()

        def response(request, timeout):
            if request.host == "jobicy.com":
                return io.BytesIO(json.dumps({"jobs": [JOBICY_JOB]}).encode())
            if request.host == "remotive.com":
                return io.BytesIO(b'{"jobs":null}')
            return rss(RSS_ITEM)

        fetch.side_effect = response
        data = {"action": "search", "keywords": "Python", "location": "España", "modality": "all"}
        result = self.client.post(reverse("search"), data, follow=True)
        self.assertEqual(result.context["consulted"], 2)
        self.assertEqual(result.context["new_count"], 2)
        self.assertEqual(result.context["failures"][0][0], "Remotive")
        self.assertEqual(result.context["source_stats"]["Tecnoempleo"]["matches"], 1)
        self.assertContains(result, JOBICY_JOB["url"])
        self.assertContains(result, reverse("import_offer"))
        again = self.client.post(reverse("search"), dict(data, modality="remote"), follow=True)
        self.assertEqual(again.context["previous_count"], 1)
        self.assertEqual(again.context["new_count"], 0)
        self.assertEqual(fetch.call_count, 4)


class ManualImportTests(AuthenticatedTestCase):
    data = {
        "url": "https://www.example.org/job/1", "title": "Junior Python", "company": "Ejemplo",
        "location": "Madrid · Híbrido", "description": "Desarrollar APIs. 2 años de experiencia.", "action": "save",
    }

    @patch("urllib.request.urlopen")
    def test_import_never_fetches_link_or_overwrites_existing_application_or_search(self, fetch):
        snapshot = SearchSnapshot.objects.create(pk=1, data={"matches": []})
        url = reverse("import_offer")
        self.assertContains(self.client.get(url), "Completar datos con IA")
        response = self.client.post(url, self.data, follow=True)
        application = Application.objects.get()
        self.assertEqual(application.status, ApplicationStatus.INTERESTED)
        self.assertEqual(application.original_links, [["example.org", self.data["url"]]])
        self.assertEqual(application.offer_snapshot["modality"], "Híbrida")
        self.assertIn("2 años", application.offer_snapshot["experience"])
        self.assertContains(response, reverse("application_offer_fit", args=[application.pk]))
        self.assertContains(self.client.get(reverse("pending_applications")), "Sin valorar")
        self.client.post(reverse("application_detail", args=[application.pk]), {"action": "mark_applied"})
        duplicate = dict(self.data, title="Otra", url=self.data["url"] + "?utm_source=test")
        self.assertContains(self.client.post(url, duplicate), "Ya tienes esta oferta guardada")
        self.assertEqual(Application.objects.get().status, ApplicationStatus.APPLIED)
        self.assertEqual(Application.objects.get().title, self.data["title"])
        self.assertEqual(SearchSnapshot.objects.get().data, snapshot.data)
        fetch.assert_not_called()

    @override_settings(OPENAI_API_KEY="")
    def test_invalid_fields_and_missing_ai_key(self):
        for changes in ({"url": "ftp://example.org/a"}, {"url": "https://secret@example.org/"},
                        {"description": " "}, {"title": ""}, {"company": ""}):
            response = self.client.post(reverse("import_offer"), self.data | changes)
            self.assertTrue(response.context["form"].errors)
        data = dict(self.data, action="detect", company="", title="")
        response = self.client.post(reverse("import_offer"), data)
        self.assertContains(response, "Puedes completar los datos a mano")
        self.assertContains(response, data["description"])
        self.assertFalse(Application.objects.exists())

    @override_settings(OPENAI_API_KEY="test-key")
    @patch("offers.manual_import.request_cv_response")
    def test_suggestions_require_review_preserve_edits_and_send_only_the_description(self, suggest):
        suggest.return_value = {"title": "Desarrollador", "company": "Empresa", "location": "España"}
        data = dict(self.data, action="detect", title="", location="")
        response = self.client.post(reverse("import_offer"), data)
        self.assertEqual(suggest.call_args.args[0]["input"], self.data["description"])
        self.assertEqual(response.context["form"].initial["company"], "Ejemplo")
        self.assertContains(response, "Desarrollador")
        self.assertFalse(Application.objects.exists())

    @override_settings(OPENAI_API_KEY="test-key")
    @patch("offers.offer_fit.request_cv_response")
    def test_fit_and_clarification_use_saved_text_after_a_new_search(self, request_fit):
        CVProfile.objects.create(pk=1, skills="Python")
        self.client.post(reverse("import_offer"), self.data)
        application = Application.objects.get()
        SearchSnapshot.objects.create(pk=1, data={"matches": []})
        url = reverse("application_offer_fit", args=[application.pk])
        request_fit.return_value = {"verdict": "check", "rationale": "Falta conocer tu autonomía.",
                                    "question": "¿Has mantenido una API en producción?"}
        response = self.client.post(url, follow=True)
        review = response.context["review"]
        vacancy = json.loads(request_fit.call_args.args[0]["input"])["vacancy"]
        self.assertEqual(vacancy["description"], self.data["description"])
        self.assertContains(self.client.get(reverse("pending_applications")), "Pregunta pendiente")
        request_fit.return_value = {"verdict": "apply", "rationale": "Tu respuesta acredita mantenimiento de APIs."}
        self.client.post(url, {"question_id": review["question_id"], "answer": "Mantuve una API de pedidos."})
        result = self.client.get(reverse("pending_applications"))
        self.assertContains(result, "Yo aplicaría")
        self.assertNotContains(result, "Pregunta pendiente")
        self.assertEqual(request_fit.call_count, 2)
        self.assertEqual(application.offer_snapshot["posting_key"], posting_identity(self.data["url"]))
