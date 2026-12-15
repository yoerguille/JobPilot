import io
import json
from unittest.mock import patch
from urllib.error import HTTPError

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from .applications import record_application
from .connectors.common import BoardError
from .connectors.greenhouse import fetch_board
from .assessment import rate_fit
from .cv_ai import SECTION_TITLES, project_targets, validate_adaptation, verify_cv_claims
from .experience import experience_of
from .matching import normalize, posting_identity
from .models import Application, Criteria, CVProfile, CVVersion, JobBoard, SearchSnapshot, SeenPosting, TechnologyNote
from .offer import Offer


class CVFitRatingTests(TestCase):
    def test_rating_levels(self):
        for verdict, kind, status, gap, expected, stars in [
            ("apply", "gate", "not_met", "large", "low_priority", 1),
            ("low_priority", "required", "missing", "unknown", "low_priority", 2),
            ("apply", "gate", "missing", "unknown", "check", 3),
            ("check", "required", "partial", "medium", "check", 3),
            ("apply", "required", "partial", "small", "apply", 4),
            ("apply", "required", "supported", "none", "apply", 5),
        ]:
            with self.subTest(kind=kind, status=status):
                item = {"kind": kind, "status": status, "gap": gap, "importance": "core", "area": "duty"}
                self.assertEqual(rate_fit(verdict, [item])[:2], (expected, stars))


class CVProjectSelectionTests(TestCase):
    candidate = {
        "projects.1.name": "Ledger",
        "projects.1.contribution.1": "Closed follow-ups when balances reached zero.",
        "projects.1.contribution.2": "Built payment endpoints.",
        "projects.2.name": "Reports",
        "projects.2.contribution": "Exported data to CSV.",
        "summary": "Developer",
    }

    def setUp(self):
        self.ledger = {
            "heading": {"text": "Ledger", "evidence": ["projects.1.name"]},
            "highlights": [
                {"target": "task_2", "text": "Built payment endpoints.", "evidence": ["projects.1.contribution.2"]},
                {"target": "task_1", "text": "Closed follow-ups at zero balance.",
                 "evidence": ["projects.1.contribution.1"]},
            ],
        }
        self.reports = {
            "heading": {"text": "Reports", "evidence": ["projects.2.name"]},
            "highlights": [{"target": "task_3", "text": "Exported CSV.", "evidence": ["projects.2.contribution"]}],
        }

    def adapt(self, projects, *, backend=False, sparse=False):
        requirements = [
            {"excerpt": "Payment rules", "area": "duty", "kind": "required",
             "importance": "supporting" if backend else "core"},
            {"excerpt": "Payment APIs", "area": "technology", "kind": "required",
             "importance": "core" if backend else "supporting"},
            {"excerpt": "CSV reports", "area": "duty", "kind": "preferred", "importance": "core"},
        ]
        assessment = {} if sparse else {"requirements": requirements}
        targets = project_targets({"title": "Backend" if backend else "Analyst"}, assessment)
        sections = dict.fromkeys(SECTION_TITLES, []) | {
            "summary": [{"text": "Developer", "evidence": ["summary"]}], "projects": projects,
        }
        return validate_adaptation({"sections": sections}, self.candidate, "en", assessment, targets)

    def test_same_contributions_follow_the_responsibilities_of_each_role(self):
        for backend, first in [(False, "Closed follow-ups at zero balance."), (True, "Built payment endpoints.")]:
            with self.subTest(backend=backend):
                draft, review = self.adapt([self.reports, self.ledger], backend=backend)
                self.assertEqual(draft["projects"].splitlines()[:2], ["Ledger", f"- {first}"])
                self.assertTrue(draft["projects"].endswith("Reports\n- Exported CSV."))
                self.assertEqual(review["claims"][2]["target"], "Payment APIs" if backend else "Payment rules")
                self.assertNotIn("task_", draft["projects"])

    def test_sparse_assessment_and_free_text_project(self):
        self.candidate = self.candidate | {"additional_context": "Created Reports and exported CSV."}
        project = {
            "heading": {"text": "Reports", "evidence": ["additional_context"]},
            "highlights": [{"target": "role", "text": "- Exported CSV.", "evidence": ["additional_context"]}],
        }
        draft, review = self.adapt([project], sparse=True)
        self.assertEqual(review["claims"][-1]["target"], "Analyst")
        self.assertEqual(draft["projects"], "Reports\n- Exported CSV.")

    def test_invalid_project_groups_fail_closed(self):
        highlight = self.ledger["highlights"][0]
        for highlights in ([], [highlight] * 4, self.reports["highlights"], [highlight | {"target": "unknown"}]):
            with self.subTest(highlights=highlights), self.assertRaises((ValueError, KeyError)):
                self.adapt([self.ledger | {"highlights": highlights}])

    @patch("offers.cv_ai.request_cv_response")
    def test_verification_never_leaves_orphaned_project_lines(self, request):
        draft, review = self.adapt([self.ledger, self.reports])
        for rejected in ("Reports", "- Exported CSV.", "- Built payment endpoints."):
            with self.subTest(rejected=rejected):
                request.return_value = {"decisions": [
                    {"id": index, "supported": claim["line"] != rejected}
                    for index, claim in enumerate(review["claims"], 1)
                ]}
                verified, _ = verify_cv_claims(draft, review, None)
                self.assertIn("Ledger\n- Closed follow-ups", verified["projects"])
                if rejected == "- Built payment endpoints.":
                    self.assertNotIn(rejected, verified["projects"])
                    self.assertIn("Reports\n- Exported CSV.", verified["projects"])
                else:
                    self.assertNotIn("Reports", verified["projects"])
                    self.assertNotIn("CSV", verified["projects"])


class OpenAIResponseTests(TestCase):
    @override_settings(OPENAI_CV_MODEL="gpt-6.1-terra")
    def test_fit_uses_low_reasoning_for_terra_and_respects_model_overrides(self):
        from .offer_fit import build_fit_payload

        match = {"offer": {"title": "Developer", "company": "Example", "location": "Spain"}}
        payload = build_fit_payload({}, match, {})
        self.assertEqual(payload["model"], "gpt-6.1-terra")
        self.assertEqual(payload["reasoning"], {"effort": "low"})
        with override_settings(OPENAI_CV_MODEL="other-model"):
            custom = build_fit_payload({}, match, {})
            self.assertEqual(custom["model"], "other-model")
            self.assertNotIn("reasoning", custom)

    @patch("offers.cv_ai.urlopen")
    def test_http_errors_are_safe_and_specific_to_the_fit_request(self, fetch):
        from .cv_ai import CVGenerationError
        from .offer_fit import request_fit_review

        for status, body, expected in (
            (404, b'{"error":{"code":"model_not_found","message":"private"}}', "El modelo retired no está disponible"),
            (401, b"private", "rechazó la clave"),
            (429, b"{}", "limitado las solicitudes"),
            (503, b"<html>private</html>", "problema temporal (HTTP 503)"),
            (400, b'{"error":null}', "rechazó la solicitud (HTTP 400)"),
        ):
            with self.subTest(status=status):
                fetch.side_effect = HTTPError("https://api.openai.com/v1/responses", status, "", {}, io.BytesIO(body))
                with self.assertRaises(CVGenerationError) as raised:
                    request_fit_review({"model": "retired"})
                message = str(raised.exception)
                self.assertIn("encaje", message)
                self.assertIn(expected, message)
                self.assertNotIn("borrador", message)
                self.assertNotIn("private", message)


class AuthenticatedTestCase(TestCase):
    def setUp(self):
        super().setUp()
        research = patch("offers.learning.enrich_learning")
        research.start()
        self.addCleanup(research.stop)
        self.user = get_user_model().objects.create_user("test-candidate")
        self.client.force_login(self.user)

    def new_signed_in_client(self):
        client = self.client_class()
        client.force_login(self.user)
        return client


class CVProfileTests(AuthenticatedTestCase):
    def test_preview_skips_empty_sections_and_prompts_for_a_missing_profile(self):
        url = reverse("cv_preview")
        self.assertContains(self.client.get(url), "Guarda tu perfil de CV")
        CVProfile.objects.create(pk=1, full_name="Example Name")
        response = self.client.get(url)
        self.assertContains(response, "Example Name")
        self.assertNotContains(response, "<h3>")

    def test_creates_and_edits_profile_with_repeatable_entries(self):
        url = reverse("cv_profile")
        self.assertContains(self.client.get(reverse("search")), url)
        empty_profile = self.client.get(url)
        self.assertContains(empty_profile, "Guardar perfil")
        formsets = dict(empty_profile.context["sections"])
        self.assertEqual(formsets["Experiencia"].total_form_count(), 1)
        self.assertEqual(formsets["Proyectos"].total_form_count(), 1)
        self.assertEqual(formsets["Formación"].total_form_count(), 1)
        self.assertContains(empty_profile, 'experience-__prefix__-role')
        self.assertContains(empty_profile, 'projects-__prefix__-name')
        self.assertContains(empty_profile, 'education-__prefix__-qualification')
        self.assertContains(empty_profile, "Añadir proyecto")
        self.assertContains(empty_profile, "Eliminar bloque")
        data = {
            "full_name": "Example Name",
            "email": "example@example.org",
            "skills": "Python\nDjango",
            "linkedin_url": "https://www.linkedin.com/in/example",
            "github_url": "https://github.com/example",
            "languages": "Español nativo\nInglés B2",
            "additional_context": "Include mentoring and cross-team collaboration.",
            "experience-TOTAL_FORMS": "1",
            "experience-INITIAL_FORMS": "0",
            "experience-0-role": "Backend Developer",
            "experience-0-company": "Example",
            "projects-TOTAL_FORMS": "1",
            "projects-INITIAL_FORMS": "0",
            "projects-0-name": "Example API",
            "projects-0-period": "2026",
            "projects-0-contribution": "Implemented the permissions endpoints.",
            "projects-0-technologies": "Python and Django",
            "education-TOTAL_FORMS": "1",
            "education-INITIAL_FORMS": "0",
            "education-0-qualification": "Software Development",
            "education-0-institution": "Example School",
        }
        response = self.client.post(url, data, follow=True)
        self.assertContains(response, "Perfil guardado.")
        preview_url = reverse("cv_preview")
        self.assertContains(response, preview_url)
        preview = self.client.get(preview_url)
        for text in ("Example Name", "Backend Developer", "Example API", "Example School", "<li>Django</li>"):
            self.assertContains(preview, text)
        profile = CVProfile.objects.get()
        for field in ("linkedin_url", "github_url", "languages", "additional_context"):
            self.assertEqual(getattr(profile, field), data[field])
            self.assertEqual(response.context["form"][field].value(), data[field])
        self.assertEqual(profile.experience.get().role, "Backend Developer")
        project = profile.projects.get()
        self.assertEqual(project.name, "Example API")
        self.assertEqual(project.period, data["projects-0-period"])
        self.assertEqual(project.contribution, data["projects-0-contribution"])
        self.assertEqual(project.technologies, data["projects-0-technologies"])
        self.assertEqual(profile.education.get().institution, "Example School")
        update = data | {
            "full_name": "Updated Name",
            "experience-TOTAL_FORMS": "2",
            "experience-INITIAL_FORMS": "1",
            "experience-0-id": profile.experience.get().pk,
            "experience-0-role": "Python Developer",
            "experience-1-role": "API Developer",
            "experience-1-company": "Second Example",
            "projects-INITIAL_FORMS": "1",
            "projects-TOTAL_FORMS": "3",
            "projects-0-id": profile.projects.get().pk,
            "projects-0-DELETE": "on",
            "projects-1-name": "New project",
            "projects-2-DELETE": "on",
            "education-INITIAL_FORMS": "1",
            "education-TOTAL_FORMS": "2",
            "education-0-id": profile.education.get().pk,
            "education-1-qualification": "Databases",
            "education-1-institution": "Second School",
        }
        self.client.post(url, update | {"education-0-institution": ""})
        profile.refresh_from_db()
        self.assertEqual(profile.full_name, "Example Name")
        self.assertEqual(profile.projects.count(), 1)
        self.assertRedirects(self.client.post(url, update), f"{url}?guardado=1")
        profile.refresh_from_db()
        self.assertEqual(profile.full_name, "Updated Name")
        self.assertEqual(CVProfile.objects.count(), 1)
        self.assertEqual(list(profile.experience.order_by("pk").values_list("role", flat=True)), [
            "Python Developer", "API Developer",
        ])
        self.assertEqual(list(profile.education.order_by("pk").values_list("institution", flat=True)), [
            "Example School", "Second School",
        ])
        self.assertEqual(profile.projects.get().name, "New project")
        preview = self.client.get(preview_url)
        self.assertContains(preview, "Updated Name")
        self.assertNotContains(preview, "Example API")

        experience = list(profile.experience.order_by("pk"))
        education = list(profile.education.order_by("pk"))
        delete = update | {
            "experience-INITIAL_FORMS": "2",
            "experience-0-id": experience[0].pk,
            "experience-0-role": "",
            "experience-0-DELETE": "on",
            "experience-1-id": experience[1].pk,
            "education-INITIAL_FORMS": "2",
            "education-0-id": education[0].pk,
            "education-1-id": education[1].pk,
            "education-1-institution": "",
            "education-1-DELETE": "on",
            "projects-TOTAL_FORMS": "1",
            "projects-0-id": profile.projects.get().pk,
        }
        self.assertRedirects(self.client.post(url, delete), f"{url}?guardado=1")
        self.assertEqual(profile.experience.get().role, "API Developer")
        self.assertEqual(profile.education.get().institution, "Example School")
        self.assertFalse(profile.projects.exists())
        self.assertEqual(dict(self.client.get(url).context["sections"])["Proyectos"].total_form_count(), 1)


class ApplicationTrackingTests(AuthenticatedTestCase):
    @override_settings(OPENAI_API_KEY="test-key", OPENAI_CV_MODEL="test-model")
    @patch("offers.cv_ai.urlopen")
    def test_ai_cv_is_editable_and_only_saves_after_review(self, openai_request):
        application = record_application({"offer": {
            "title": "Backend Developer", "company": "Example", "location": "España",
            "source": "Greenhouse", "url": "https://example.com/jobs/backend",
            "description": "Build Python APIs.",
        }}, interested=True)
        profile = CVProfile.objects.create(
            pk=1, full_name="Private Candidate", email="private@example.org",
            linkedin_url="https://www.linkedin.com/in/private", skills="Python",
            additional_context="Hands-on integrations", languages="English B2",
        )
        detail_url = reverse("application_detail", args=[application.pk])
        profile.projects.create(
            name="API project", contribution="Implemented authentication.", technologies="Django",
        )
        initial = self.client.get(detail_url)
        self.assertContains(initial, "Adaptar CV a la oferta")
        self.assertNotContains(initial, "Descargar PDF")
        self.assertEqual(initial.context["generation_form"]["language"].value(), "es")
        generated = dict.fromkeys(SECTION_TITLES, "") | {
            "headline": "Python Developer", "summary": "Generated summary", "languages": "English B2",
        }
        python_evidence = ["skills"]
        response = {
            "sections": dict.fromkeys(SECTION_TITLES, []) | {
                "headline": [{"text": generated["headline"], "evidence": python_evidence}],
                "summary": [{"text": generated["summary"], "evidence": ["additional_context"]}],
                "projects": [{
                    "heading": {"text": "API project", "evidence": ["projects.1.name"]},
                    "highlights": [{"target": "task_1", "text": "Implemented authentication.",
                                    "evidence": ["projects.1.contribution"]}],
                }],
                "languages": [{"text": "English B2", "evidence": ["languages"]}],
            },
            "unknown_technologies": [], "verdict": "check", "rationale": "Hay evidencia de Python.",
            "question": "¿Qué endpoints implementaste tú?",
            "strategy": {"focus": "Destacar las integraciones.", "evidence": ["additional_context"]},
            "requirements": [{
                "excerpt": "Build Python APIs.", "kind": "required", "status": "partial",
                "area": "duty", "importance": "core", "gap": "medium",
                "explanation": "Hay evidencia de Python, falta concretar la API.", "evidence": python_evidence,
            }],
        }

        def api_response(value):
            return io.BytesIO(json.dumps({
                "status": "completed",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(value)}]}],
            }).encode())

        draft_response = response

        def respond(request, **kwargs):
            payload = json.loads(request.data)
            if payload["text"]["format"]["name"] == "offer_fit":
                return api_response(response)
            if payload["text"]["format"]["name"] == "cv_fact_check":
                return api_response({"decisions": [
                    {"id": item["id"], "supported": item["section"] != "Título profesional"}
                    for item in json.loads(payload["input"])
                ]})
            return api_response(draft_response)

        openai_request.side_effect = respond

        invalid = self.client.post(detail_url, {"action": "generate_ai_cv", "language": "invalid"})
        self.assertIsNone(invalid.context["text_form"])
        openai_request.assert_not_called()
        result = self.client.post(detail_url, {"action": "generate_ai_cv", "language": "en"})
        self.assertContains(result, "Generated summary")
        self.assertEqual(result.context["text_form"]["headline"].value(), "")
        self.assertEqual(result.context["adaptation_review"]["excluded_claims"][0]["line"], "Python Developer")
        self.assertContains(result, "La revisión descartó afirmaciones")
        self.assertContains(result, "Evidencia parcial")
        self.assertContains(result, response["question"])
        self.assertFalse(CVVersion.objects.exists())
        request = openai_request.call_args_list[1].args[0]
        request_data = json.loads(request.data)
        self.assertEqual(request.full_url, "https://api.openai.com/v1/responses")
        self.assertFalse(request_data["store"])
        self.assertTrue(request_data["text"]["format"]["strict"])
        source_data = json.loads(request_data["input"])
        self.assertNotIn("verdict", request_data["text"]["format"]["schema"]["properties"])
        self.assertEqual(source_data["assessment"]["strategy"]["focus"], "Destacar las integraciones.")
        self.assertEqual(source_data["language"], "Inglés")
        self.assertEqual(source_data["vacancy"]["description"], "Build Python APIs.")
        self.assertEqual(source_data["candidate"]["additional_context"], "Hands-on integrations")
        self.assertEqual(source_data["candidate"]["projects.1.contribution"], "Implemented authentication.")
        self.assertEqual(source_data["project_targets"]["task_1"]["work"], "Build Python APIs.")
        self.assertContains(result, "Relacionado con la oferta · Build Python APIs.")
        self.assertEqual(result.context["text_form"]["projects"].value(), "API project\n- Implemented authentication.")
        for contact in (profile.full_name, profile.email, profile.linkedin_url):
            self.assertNotIn(contact, request_data["input"])

        edited = generated | {
            "summary": "Reviewed & edited text", "cv_language": "en", "language": "en",
            "review_token": result.context["review_token"],
        }
        clarification = edited | {"action": "clarify_ai_cv", "answer": "Built the permissions endpoint."}
        fake = self.client.post(detail_url, clarification | {"review_token": "unsigned"})
        self.assertContains(fake, "Vuelve a adaptar el CV para recuperar la pregunta.")
        self.assertEqual(openai_request.call_count, 3)

        unsupported = response["sections"] | {"headline": [{"text": generated["headline"], "evidence": []}]}
        draft_response = response | {"sections": unsupported}
        invalid_review = self.client.post(detail_url, edited | {"action": "generate_ai_cv"})
        self.assertContains(invalid_review, "OpenAI no devolvió un borrador completo y válido.")
        self.assertContains(invalid_review, "Reviewed &amp; edited text")

        # A draft cannot issue a competing assessment, even if a provider returns extra fields.
        draft_response = response | {"verdict": "apply", "question": "Pregunta inventada."}
        repeated = self.client.post(detail_url, edited | {"action": "generate_ai_cv"})
        self.assertContains(repeated, "Tienes opciones")
        self.assertNotContains(repeated, "Pregunta inventada.")
        self.assertEqual(sum(json.loads(call.args[0].data)["text"]["format"]["name"] == "offer_fit"
                             for call in openai_request.call_args_list), 1)
        draft_response = response | {"question": ""}
        clarified = self.client.post(detail_url, clarification)
        self.assertContains(clarified, "Encaje con la oferta")
        self.assertNotContains(clarified, "Revisar encaje y actualizar borrador")
        self.assertContains(clarified, clarification["answer"])
        clarification_data = json.loads(json.loads(openai_request.call_args_list[-2].args[0].data)["input"])
        self.assertEqual(clarification_data["clarification_question"], response["question"])
        self.assertEqual(clarification_data["candidate"]["offer_clarification"], clarification["answer"])
        profile.refresh_from_db()
        self.assertEqual(profile.additional_context, "Hands-on integrations")

        preview = self.client.post(detail_url, edited | {"action": "preview_ai_cv"})
        self.assertContains(preview, "Reviewed &amp; edited text", count=2)
        self.assertContains(preview, "Evidencia parcial")
        self.assertContains(preview, "<h3>Professional summary</h3>", html=True)
        self.assertFalse(CVVersion.objects.exists())
        self.assertRedirects(
            self.client.post(detail_url, edited | {"action": "save_ai_cv"}), f"{detail_url}#cv",
        )
        application.refresh_from_db()
        version = application.prepared_cv_version
        self.assertEqual(version.content["text_sections"]["summary"], edited["summary"])
        self.assertEqual(version.content["profile"]["email"], profile.email)
        self.assertNotIn("requirements", version.content)
        self.assertTrue(version.pdf.startswith(b"%PDF"))
        self.assertContains(self.client.get(reverse("cv_version", args=[version.pk])), "Reviewed &amp; edited text")
        self.assertContains(self.client.get(detail_url), "Reviewed &amp; edited text")

        openai_request.side_effect = TimeoutError
        failed = self.client.post(detail_url, edited | {
            "action": "generate_ai_cv", "summary": "Unsaved edit", "language": "es",
        })
        self.assertContains(failed, "No se pudo conectar con OpenAI.")
        self.assertContains(failed, "Unsaved edit")
        self.assertEqual(CVVersion.objects.count(), 1)
        self.assertRedirects(self.client.post(detail_url, {"action": "mark_applied"}), detail_url)
        application.refresh_from_db()
        self.assertEqual(application.sent_cv_version_id, version.pk)
        self.assertEqual(self.client.get(reverse("download_cv_version", args=[version.pk])).content, version.pdf)

    def test_links_the_selected_cv_from_a_grouped_posting(self):
        original = "https://example.com/jobs/original"
        alias = "https://example.com/jobs/alias"
        application = record_application({
            "offer": {
                "title": "Backend Developer", "company": "Example", "location": "España",
                "source": "Greenhouse", "url": original,
            },
            "links": [("Greenhouse", original), ("Lever", alias)],
        })
        detail_url = reverse("application_detail", args=[application.pk])
        self.assertContains(self.client.get(detail_url), "Guarda una versión del CV para esta oferta")

        sent = CVVersion.objects.create(
            posting_key=posting_identity(alias), fingerprint="sent",
            offer_title=application.title, company=application.company, content={}, pdf=b"%PDF-sent",
        )
        self.assertRedirects(self.client.post(detail_url, {
            "action": "save_cv_version", "sent_cv_version": sent.pk,
        }), detail_url)

        CVVersion.objects.create(
            posting_key=posting_identity(alias), fingerprint="newer",
            offer_title=application.title, company=application.company, content={}, pdf=b"%PDF-newer",
        )
        unrelated = CVVersion.objects.create(
            posting_key=posting_identity("https://example.com/jobs/other"), fingerprint="other",
            offer_title="Other role", company="Example", content={}, pdf=b"%PDF-other",
        )
        invalid = self.client.post(detail_url, {
            "action": "save_cv_version", "sent_cv_version": unrelated.pk,
        })
        self.assertContains(invalid, "Selecciona una versión guardada para esta oferta.")
        self.assertNotContains(invalid, f"CV-{unrelated.pk} ·")
        self.assertRedirects(self.client.post(detail_url, {"status": "interview"}), detail_url)

        application.refresh_from_db()
        self.assertEqual(application.sent_cv_version, sent)
        self.assertEqual(application.status, "interview")
        pdf_url = reverse("download_cv_version", args=[sent.pk])
        detail = self.client.get(detail_url)
        self.assertContains(detail, reverse("cv_version", args=[sent.pk]))
        self.assertContains(detail, pdf_url)
        self.assertEqual(self.client.get(pdf_url).content, b"%PDF-sent")

        self.assertRedirects(self.client.post(detail_url, {
            "action": "save_cv_version", "sent_cv_version": "",
        }), detail_url)
        application.refresh_from_db()
        self.assertIsNone(application.sent_cv_version_id)
        self.assertNotContains(self.client.get(detail_url), pdf_url)

    def test_application_detail_updates_status_and_keeps_chronological_history(self):
        application = record_application({"offer": {
            "title": "Backend Developer", "company": "Example", "location": "Madrid",
            "source": "Greenhouse", "url": "https://careers.example.org/jobs/42",
        }})
        detail_url = reverse("application_detail", args=[application.pk])
        self.assertContains(self.client.get(detail_url), 'value="applied" selected')
        for status in ("interview", "rejected", "rejected"):
            self.assertRedirects(self.client.post(detail_url, {"status": status}), detail_url)

        invalid = self.client.post(detail_url, {"status": "unknown"})
        self.assertContains(invalid, "Selecciona un estado válido.")
        application.refresh_from_db()
        events = list(application.status_history.all())
        self.assertEqual(application.status, "rejected")
        self.assertEqual([event.status for event in events], ["applied", "interview", "rejected"])
        self.assertEqual(events[0].occurred_at, application.applied_at)
        self.assertEqual([event.occurred_at for event in events], sorted(event.occurred_at for event in events))
        detail = self.client.get(detail_url)
        self.assertContains(detail, "Historial de estados")
        self.assertContains(detail, "<time datetime=", count=3)
        self.assertContains(self.client.get(reverse("application_list"), {"estado": "rejected"}), application.title)

    def test_application_list_filters_and_links_to_saved_details(self):
        list_url = reverse("application_list")
        self.assertContains(self.client.get(reverse("search")), list_url)
        self.assertContains(self.client.get(list_url), "Todavía no has guardado ninguna candidatura.")
        applied = Application.objects.create(title="Backend Python", company="Example", original_links=[])
        interview = Application.objects.create(
            title="API Developer", company="Another", original_links=[], status="interview",
        )

        response = self.client.get(list_url)
        self.assertEqual(list(response.context["applications"]), [interview, applied])
        detail_url = reverse("application_detail", args=[interview.pk])
        self.assertContains(response, detail_url)
        self.assertContains(self.client.get(detail_url), list_url)

        filtered = self.client.get(list_url, {"estado": "interview"})
        self.assertContains(filtered, "API Developer")
        self.assertNotContains(filtered, "Backend Python")
        self.assertContains(filtered, 'value="interview" selected')
        empty = self.client.get(list_url, {"estado": "rejected"})
        self.assertContains(empty, "No tienes candidaturas en este estado.")
        invalid = self.client.get(list_url, {"estado": "invalid"})
        self.assertEqual(list(invalid.context["applications"]), [interview, applied])

    def test_status_update_from_list_returns_to_same_filter_and_records_change(self):
        application = record_application({"offer": {
            "title": "Backend Developer", "company": "Example", "location": "Madrid",
            "source": "Greenhouse", "url": "https://careers.example.org/jobs/42",
        }})
        list_url = reverse("application_list")
        detail_url = reverse("application_detail", args=[application.pk])
        self.assertContains(self.client.get(list_url), "Ver candidatura")
        self.assertContains(self.client.get(list_url), f'action="{detail_url}"')
        response = self.client.post(detail_url, {
            "status": "interview", "return_to": "application_list", "estado": "applied",
        }, follow=True)
        self.assertRedirects(response, f"{list_url}?estado=applied")
        self.assertContains(response, "No tienes candidaturas en este estado.")
        self.assertContains(self.client.get(list_url, {"estado": "interview"}), application.title)
        self.assertEqual(
            list(application.status_history.values_list("status", flat=True)), ["applied", "interview"],
        )

    def test_records_application_and_recognizes_grouped_posting_links(self):
        original = "https://careers.example.org/jobs/42"
        alternative = "https://jobs.lever.co/example/backend"
        offer = {
            "title": "Backend Developer", "company": "Example", "location": "Madrid",
            "source": "Greenhouse", "url": original,
        }
        application = record_application({"offer": offer})
        grouped = record_application({
            "offer": offer,
            "links": [["Greenhouse", original], ["Lever", alternative]],
        })
        alias = record_application({
            "offer": offer | {"source": "Lever", "url": alternative + "?utm_source=feed"},
        })

        self.assertEqual(grouped.pk, application.pk)
        self.assertEqual(alias.pk, application.pk)
        application.refresh_from_db()
        self.assertIn(["Lever", alternative], application.original_links)
        event = application.status_history.get()
        self.assertEqual(application.status, "applied")
        self.assertEqual(event.status, application.status)
        self.assertEqual(event.occurred_at, application.applied_at)


class JobBoardTests(AuthenticatedTestCase):
    def test_staff_can_manage_boards_and_disable_search(self):
        url = reverse("admin:offers_jobboard_add")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.user.is_staff = self.user.is_superuser = True
        self.user.save()
        self.assertContains(self.client.get(reverse("technology_dashboard")), "Gestionar bolsas de empleo")
        fields = {"company": "Ejemplo", "source": "Ashby", "token": "example", "region": "eu", "enabled": "on"}
        self.assertContains(self.client.post(url, fields), "El servidor europeo solo se aplica a Lever.")
        fields["region"] = "global"
        self.assertEqual(self.client.post(url, fields).status_code, 302)
        board = JobBoard.objects.get(token="example")
        self.assertTrue(board.enabled)
        self.assertEqual(self.client.post(url, fields).status_code, 200)
        fields.pop("enabled")
        self.client.post(reverse("admin:offers_jobboard_change", args=[board.pk]), fields)
        board.refresh_from_db()
        self.assertFalse(board.enabled)
        self.assertNotContains(self.client.get(reverse("search")), "Ejemplo")

    def test_ashby_public_postings_and_statistics_survive_catalog_changes(self):
        JobBoard.objects.all().update(enabled=False)
        board = JobBoard.objects.create(company="Ejemplo", token="example", source="Ashby")
        job = {
            "title": "Python Developer", "jobUrl": "https://jobs.ashbyhq.com/example/1",
            "location": "Germany", "workplaceType": "Hybrid", "isRemote": True, "isListed": True,
            "secondaryLocations": [{"location": "Toledo", "address": {"postalAddress": {"addressCountry": "ES"}}}],
            "descriptionPlain": "Build APIs.",
        }
        jobs = [job, dict(job, isListed=False, jobUrl=job["jobUrl"] + "2"),
                dict(job, title="Senior Python Developer", jobUrl=job["jobUrl"] + "3")]
        search_url = reverse("search")
        criteria = {"keywords": "Python", "location": "España", "modality": "hybrid", "action": "search"}
        with patch("offers.connectors.common.urlopen", return_value=io.BytesIO(json.dumps({"jobs": jobs}).encode())) as fetch:
            response = self.client.post(search_url, criteria, follow=True)
            self.assertEqual(fetch.call_args.args[0].full_url, "https://api.ashbyhq.com/posting-api/job-board/example")
            self.assertEqual(response.context["total_count"], 1)
            self.assertEqual(response.context["matches"][0]["offer"]["description"], "Build APIs.")
            self.assertContains(response, "Toledo, Spain")
            self.assertContains(response, 'href="https://jobs.ashbyhq.com/example/1"')
            self.assertEqual(response.context["matches"][0]["sources"], ["Ashby"])
            self.assertContains(response, "Cobertura de la última búsqueda")
            board.enabled = False
            board.save()
            cached = self.client.get(search_url)
            self.assertEqual(cached.context["source_stats"]["Ashby"],
                             {"boards": 1, "succeeded": 1, "offers": 2, "matches": 1})
            self.assertContains(cached, "Activa al menos una bolsa")
            fetch.assert_called_once()


class SearchTests(AuthenticatedTestCase):
    def setUp(self):
        super().setUp()
        JobBoard.objects.all().delete()
        JobBoard.objects.create(source="Greenhouse", token="example", company="Ejemplo")
        JobBoard.objects.create(source="Greenhouse", token="unavailable", company="Sin conexión")
        self.url = reverse("search")
        self.criteria = {"keywords": "Python, API", "location": "España", "modality": "all"}

    def test_default_form_and_saved_criteria_survive_new_client(self):
        response = self.client.get(self.url)
        self.assertEqual(response.context["form"].initial["location"], "España")
        self.assertEqual(response.context["form"].initial["modality"], "all")
        criteria = self.criteria | {"location": "Bilbao", "modality": "hybrid"}
        with patch("offers.views.greenhouse.fetch_board") as fetch:
            self.assertRedirects(self.client.post(self.url, criteria | {"action": "save"}), self.url)
            fetch.assert_not_called()
        self.assertEqual(Criteria.objects.count(), 1)
        self.assertEqual(self.new_signed_in_client().get(self.url).context["form"].initial, criteria)

    def test_search_normalizes_matches_and_keeps_results_on_partial_failure(self):
        url = "https://job-boards.greenhouse.io/example/jobs/42"
        jobs = [
            {"title": "Backend Junior", "location": {"name": "Madrid"}, "absolute_url": url,
             "content": "&lt;p&gt;Python y &lt;b&gt;API&lt;/b&gt;&lt;/p&gt;"},
            {"title": "Python Developer", "location": {"name": "Spain (Remote)"}, "absolute_url": url},
            {"title": "Python Engineer", "location": {"name": "Remote – EMEA"}, "absolute_url": url},
            {"title": "Python Specialist", "location": {"name": "Remote"}, "absolute_url": url,
             "content": "You can work from Spain."},
            {"title": "Python Developer Germany", "location": {"name": "Germany (Remote)"}, "absolute_url": url,
             "content": "A separate opening is remote in Spain."},
            {"title": "Python Engineer No Spain", "location": {"name": "Remote – Europe"}, "absolute_url": url,
             "content": "Candidates are eligible throughout Europe, excluding Spain."},
        ]

        for job_id, job in enumerate(jobs[1:], start=43):
            job["absolute_url"] = f"https://job-boards.greenhouse.io/example/jobs/{job_id}"

        def get_board(token, company, timeout):
            if token == "unavailable":
                raise BoardError("Se agotó el tiempo de espera.")
            return fetch_board(token, company, timeout)

        with (
            patch("offers.views.greenhouse.fetch_board", side_effect=get_board),
            patch("offers.connectors.common.urlopen", return_value=io.BytesIO(json.dumps({"jobs": jobs}).encode())) as request,
        ):
            response = self.client.post(self.url, self.criteria | {"action": "search"}, follow=True)

        request.assert_called_once_with(
            "https://boards-api.greenhouse.io/v1/boards/example/jobs?content=true", timeout=5
        )
        matches = response.context["matches"]
        self.assertEqual(len(matches), 4)
        self.assertEqual(matches[0]["offer"]["title"], "Backend Junior")
        self.assertEqual(matches[0]["reason"], "Python, API")
        self.assertTrue(matches[-1]["pending"])
        self.assertContains(response, f'href="{url}" target="_blank" rel="noopener"')
        self.assertContains(response, "Sin conexión")
        self.assertContains(response, "Pendiente de confirmar")
        self.assertEqual(Criteria.objects.get().keywords, "Python, API")

    def test_specific_modality_and_no_matches(self):
        with patch("offers.views.greenhouse.fetch_board", return_value=[
            Offer("Python Developer", "Ejemplo", "Madrid", "Greenhouse", "https://example.org/jobs/1"),
        ]):
            response = self.client.post(self.url, self.criteria | {"modality": "remote", "action": "search"}, follow=True)
        self.assertContains(response, "Ninguna oferta")

    def test_all_boards_fail(self):
        with patch("offers.views.greenhouse.fetch_board", side_effect=BoardError("Servicio no disponible.")):
            response = self.client.post(self.url, self.criteria | {"action": "search"}, follow=True)
        self.assertContains(response, "Vuelve a buscar")
        self.assertNotContains(response, "Ninguna oferta")

    def test_invalid_keywords_do_not_trigger_search(self):
        with patch("offers.views.greenhouse.fetch_board") as fetch:
            response = self.client.post(self.url, self.criteria | {"keywords": ", ,", "action": "search"})
        fetch.assert_not_called()
        self.assertContains(response, "Introduce al menos un término")

class MultiSourceSearchTests(AuthenticatedTestCase):
    greenhouse_url = "https://boards-api.greenhouse.io/v1/boards/example/jobs?content=true"
    lever_url = "https://api.eu.lever.co/v0/postings/example?mode=json"
    posting_url = "https://careers.example.org/jobs?id=42"

    def setUp(self):
        super().setUp()
        JobBoard.objects.all().delete()
        JobBoard.objects.create(source="Greenhouse", token="example", company="Company A")
        JobBoard.objects.create(source="Lever", token="example", company="Company B", region="eu")
        self.criteria = {"keywords": "Python", "location": "España", "modality": "remote", "action": "search"}
        self.greenhouse_job = {
            "title": "Python Engineer",
            "absolute_url": self.posting_url + "&utm_source=greenhouse",
            "location": {"name": "Madrid (Remote)"},
        }
        self.lever_job = {
            "text": "Backend Engineer",
            "hostedUrl": self.posting_url + "&lever-source=careers#description",
            "categories": {"location": "Milan", "allLocations": ["Milan", "Madrid"]},
            "workplaceType": "remote",
            "country": "IT",
            "lists": [{"text": "Skills", "content": "<li>Python</li>"}],
        }

    def run_search(self, *, greenhouse=None, lever=None, failed_url=None):
        payloads = {
            self.greenhouse_url: {"jobs": [self.greenhouse_job] if greenhouse is None else greenhouse},
            self.lever_url: [self.lever_job] if lever is None else lever,
        }

        def request(url, *, timeout):
            self.assertEqual(timeout, 5)
            if url == failed_url:
                raise HTTPError(url, 503, "Service unavailable", None, None)
            return io.BytesIO(json.dumps(payloads[url]).encode())

        with patch("offers.connectors.common.urlopen", side_effect=request) as fetch:
            response = self.client.post(reverse("search"), self.criteria, follow=True)
        self.assertEqual({call.args[0] for call in fetch.call_args_list}, {self.greenhouse_url, self.lever_url})
        return response

    def test_saved_lever_description_keeps_headings_with_their_sections(self):
        job = self.lever_job | {
            "descriptionPlain": "Join our team.",
            "lists": [
                {"text": "Requirements:", "content": "<li>Python</li>"},
                {"text": "What you will learn", "content": "<li>Docker</li><li>Kubernetes</li>"},
                {"content": "<li>Mentorship provided</li>"},
            ],
            "additionalPlain": "Apply online.",
        }
        response = self.run_search(greenhouse=[], lever=[job])
        application = record_application(response.context["matches"][0], interested=True)
        self.assertEqual(application.offer_snapshot["description"], (
            "Join our team.\n\nRequirements: Python\n\nWhat you will learn: Docker Kubernetes"
            "\n\nMentorship provided\n\nApply online."
        ))

    def test_shared_filters_and_clear_duplicate(self):
        distinct_job = self.lever_job | {
            "text": self.greenhouse_job["title"],
            "hostedUrl": self.posting_url.replace("42", "43"),
        }
        excluded_job = self.lever_job | {
            "hostedUrl": self.posting_url.replace("42", "44"),
            "workplaceType": "hybrid",
        }
        response = self.run_search(lever=[self.lever_job, distinct_job, excluded_job])
        matches = response.context["matches"]
        self.assertEqual(len(matches), 2)
        self.assertEqual(matches[0]["sources"], ["Greenhouse", "Lever"])
        self.assertEqual(response.context["source_stats"]["Greenhouse"]["matches"], 1)
        self.assertEqual(response.context["source_stats"]["Lever"]["matches"], 2)
        self.assertEqual(matches[1]["sources"], ["Lever"])
        self.assertEqual(matches[1]["offer"]["location"], "Milan / Madrid")
        self.assertContains(response, "Greenhouse / Lever")

    def test_existing_offer_draft_route_preserves_approved_versions(self):
        profile = CVProfile.objects.create(pk=1, full_name="Example Name", summary="Base summary", skills="Python\nDesign")
        relevant = profile.projects.create(name="Payments integration", description="Connect banking providers.")
        other = profile.projects.create(name="Illustration", description="Create editorial illustrations.")
        offer = self.greenhouse_job | {"content": "Work on payments integration with banking providers."}
        self.run_search(greenhouse=[offer], lever=[])
        url = reverse("cv_offer_draft", args=[posting_identity(offer["absolute_url"])])
        draft = self.client.get(url)
        self.assertEqual(draft.context["draft_form"].initial["projects"], [str(relevant.pk)])
        self.assertEqual(draft.context["skills"], ["Python"])
        data = {"summary": "Edited summary", "projects": [other.pk], "skills": ["Design"]}
        preview = self.client.post(url, data | {"action": "preview"})
        self.assertEqual(preview.context["profile"]["summary"], "Edited summary")
        self.assertEqual([entry["id"] for entry in preview.context["projects"]], [other.pk])
        self.assertRedirects(self.client.post(url, data | {"action": "approve"}), url)
        save_url = reverse("save_cv_version", args=[posting_identity(offer["absolute_url"])])
        first_fingerprint = self.client.get(url).context["draft_fingerprint"]
        first = self.client.post(save_url, {"fingerprint": first_fingerprint})
        version = CVVersion.objects.defer("pdf").get()
        version_url = reverse("cv_version", args=[version.pk])
        pdf_url = reverse("download_cv_version", args=[version.pk])
        self.assertRedirects(first, version_url)
        pdf = self.client.get(pdf_url)
        self.assertEqual(pdf.headers["Content-Type"], "application/pdf")
        self.assertTrue(pdf.content.startswith(b"%PDF-"))
        self.assertRedirects(self.client.post(save_url, {"fingerprint": first_fingerprint}), version_url)
        self.assertEqual(CVVersion.objects.count(), 1)
        self.assertRedirects(self.client.post(url, data | {"action": "approve", "summary": "New draft"}), url)
        self.assertEqual(self.client.post(save_url, {"fingerprint": first_fingerprint}).status_code, 409)
        second_fingerprint = self.client.get(url).context["draft_fingerprint"]
        self.assertEqual(self.client.post(save_url, {"fingerprint": second_fingerprint}).status_code, 302)
        self.assertEqual(CVVersion.objects.count(), 2)
        profile.summary = "Changed base profile"
        profile.save(update_fields=["summary"])
        self.run_search(greenhouse=[], lever=[])
        approved = self.client.get(url)
        self.assertContains(approved, "Borrador aprobado")
        self.assertContains(approved, "New draft")
        self.assertNotContains(approved, "Changed base profile")
        self.assertContains(approved, "Illustration")
        self.assertContains(self.client.get(version_url), "Edited summary")
        self.assertEqual(self.client.get(pdf_url).content, pdf.content)
        self.assertContains(self.client.get(reverse("cv_versions")), version_url)

    def test_one_provider_can_fail_without_losing_the_other(self):
        for failed_url, provider, company, remaining in [
            (self.lever_url, "Lever", "Company B", "Greenhouse"),
            (self.greenhouse_url, "Greenhouse", "Company A", "Lever"),
        ]:
            with self.subTest(provider=provider):
                response = self.run_search(failed_url=failed_url)
                self.assertEqual(response.context["consulted"], 1)
                self.assertEqual(response.context["matches"][0]["sources"], [remaining])
                self.assertContains(response, f"{provider} · {company}. El servicio respondió con HTTP 503.")

    @override_settings(OPENAI_API_KEY="test-key")
    @patch("offers.offer_fit.request_cv_response")
    def test_pending_list_tracks_analysis_and_answer_after_saving(self, request_fit):
        CVProfile.objects.create(pk=1, skills="Python")
        self.run_search()
        posting = posting_identity(self.posting_url)
        url = reverse("search_offer_fit", args=[posting])
        pending = reverse("pending_applications")
        self.client.post(reverse("save_interested_offer", args=[posting]))
        first = self.client.get(pending)
        self.assertContains(first, "Sin valorar")
        self.assertNotContains(first, "Pregunta pendiente")
        question = "¿Qué parte de la API mantuviste?"
        request_fit.return_value = {"verdict": "check", "rationale": "Falta confirmar autonomía.", "question": question}
        self.client.post(url)
        second = self.client.get(pending)
        self.assertContains(second, "Tienes opciones")
        self.assertContains(second, "Pregunta pendiente")
        self.assertContains(second, question)
        baseline = self.client.get(url).context["review"]
        request_fit.return_value = {"verdict": "apply", "rationale": "Mantuviste una API de pedidos."}
        self.client.post(url, {"question_id": baseline["question_id"], "answer": "Mantuve la API de pedidos."})
        final = self.client.get(pending)
        self.assertContains(final, "Yo aplicaría")
        self.assertNotContains(final, "Pregunta pendiente")
        self.assertEqual(request_fit.call_count, 2)

    @override_settings(OPENAI_API_KEY="test-key")
    @patch("offers.offer_fit.request_cv_response")
    def test_clarify_fit_once_and_keep_original_verdict(self, request_fit):
        CVProfile.objects.create(pk=1, skills="Python")
        self.run_search()
        posting = posting_identity(self.posting_url)
        url = reverse("search_offer_fit", args=[posting])
        request_fit.return_value = {"verdict": "check", "rationale": "Falta conocer tu autonomía.",
                                    "question": "¿Has mantenido una API en producción?"}
        self.client.post(url)
        baseline = self.client.get(url).context["review"]
        response = {"question_id": baseline["question_id"], "answer": "Mantuve una API de pedidos."}
        self.assertContains(self.client.post(url, dict(response, answer=" ")), "2000 caracteres")
        request_fit.assert_called_once()
        request_fit.return_value = {"verdict": "apply", "rationale": "Tu respuesta acredita mantenimiento de APIs.",
                                    "question": ""}
        self.assertRedirects(self.client.post(url, response), url)
        detail = self.client.get(url)
        self.assertContains(detail, "Veredicto anterior · Tienes opciones")
        self.assertContains(detail, "Yo aplicaría")
        self.assertContains(detail, response["answer"])
        self.assertNotContains(detail, "Revisar encaje con mi respuesta")
        self.assertEqual(json.loads(request_fit.call_args.args[0]["input"])["clarification"]["answer"],
                         response["answer"])
        self.client.post(url, response)
        self.assertEqual(request_fit.call_count, 2)
        self.client.post(reverse("save_interested_offer", args=[posting]))
        self.assertContains(self.client.get(reverse("application_detail", args=[Application.objects.get().pk])),
                            "Veredicto anterior · Tienes opciones")

    @override_settings(OPENAI_API_KEY="test-key")
    @patch("offers.offer_fit.request_cv_response")
    def test_search_fit_is_reused_and_saved_with_the_application(self, request_fit):
        profile = CVProfile.objects.create(pk=1, full_name="Candidate", skills="Python")
        posting = posting_identity(self.posting_url)
        fit_url = reverse("search_offer_fit", args=[posting], query={"resultados": "nuevas"})
        interest_url = reverse("save_interested_offer", args=[posting])
        recommendation = {
            "verdict": "apply",
            "rationale": "Mantendrías APIs en Python. Tu proyecto demuestra experiencia relevante.",
        }
        request_fit.return_value = recommendation

        self.assertContains(self.run_search(), "Ver encaje")
        self.assertContains(self.client.get(fit_url), "Analizar encaje")
        request_fit.assert_not_called()
        self.assertRedirects(self.client.post(fit_url), fit_url)
        result = self.client.get(fit_url)
        self.assertContains(result, "Yo aplicaría")
        self.assertContains(result, recommendation["rationale"])
        self.assertContains(result, interest_url)
        self.assertContains(result, reverse("search", query={"resultados": "nuevas"}))
        schema = request_fit.call_args.args[0]["text"]["format"]["schema"]
        self.assertEqual(set(schema["properties"]), {
            "core_duty_evidence", "verdict", "rationale", "question", "optional_tools", "question_duty",
            "requirements", "strategy",
        })
        self.assertFalse(Application.objects.exists())
        self.assertFalse(CVVersion.objects.exists())

        self.run_search()
        self.assertRedirects(self.client.post(fit_url), fit_url)
        request_fit.assert_called_once()

        profile.skills = "Python and REST"
        profile.save(update_fields=["skills"])
        self.assertContains(self.client.get(fit_url), "Analizar encaje")
        self.assertRedirects(self.client.post(fit_url), fit_url)
        self.assertEqual(request_fit.call_count, 2)

        snapshot = SearchSnapshot.objects.get(pk=1)
        snapshot.data["matches"][0]["offer"]["description"] += " Updated requirements."
        snapshot.save(update_fields=["data"])
        self.assertRedirects(self.client.post(fit_url), fit_url)
        self.assertEqual(request_fit.call_count, 3)

        TechnologyNote.objects.create(
            name="Python", tasks="Maintain backend integrations.", published=True,
        )
        self.assertRedirects(self.client.post(fit_url), fit_url)
        self.assertEqual(request_fit.call_count, 4)

        self.assertRedirects(self.client.post(interest_url), reverse("pending_applications"))
        application = Application.objects.get()
        self.assertEqual(application.fit_review, recommendation)
        saved_match = SearchSnapshot.objects.get(pk=1).data["matches"][0]
        record_application(saved_match, interested=True, fit_review={
            "verdict": "check", "rationale": "Una valoración posterior.",
        })
        application.refresh_from_db()
        self.assertEqual(application.fit_review, recommendation)
        self.assertEqual(request_fit.call_count, 4)

        self.run_search(greenhouse=[], lever=[])
        self.assertEqual(self.client.get(fit_url).status_code, 404)
        detail = self.client.get(reverse("application_detail", args=[application.pk]))
        self.assertContains(detail, "Encaje al guardar la oferta")
        self.assertContains(detail, recommendation["rationale"])

    @override_settings(OPENAI_API_KEY="test-key")
    @patch("offers.offer_fit.request_cv_response")
    def test_long_fit_rationale_is_shortened_and_cached_on_first_submit(self, request_fit):
        self.run_search()
        CVProfile.objects.create(pk=1, skills="Python")
        url = reverse("search_offer_fit", args=[posting_identity(self.posting_url)])
        question = "¿Qué parte de la API mantuviste?"
        request_fit.side_effect = [
            {"verdict": "apply", "core_duty_evidence": "transferable",
             "rationale": " ".join(["evidencia"] * 46), "question": question},
            {"rationale": "Tu proyecto demuestra experiencia con APIs. Falta confirmar la autonomía."},
        ]
        result = self.client.post(url, follow=True)
        self.assertContains(result, "Tienes opciones")
        self.assertContains(result, question)
        self.assertContains(result, "Falta confirmar la autonomía.")
        editor_input = json.loads(request_fit.call_args.args[0]["input"])
        self.assertEqual(editor_input["verdict"], "Tienes opciones")
        self.client.get(url)
        self.assertEqual(request_fit.call_count, 2)

    @override_settings(OPENAI_API_KEY="test-key")
    @patch("offers.offer_fit.request_cv_response")
    def test_fit_failure_leaves_the_offer_available_to_save_and_retry(self, request_fit):
        self.run_search()
        posting = posting_identity(self.posting_url)
        fit_url = reverse("search_offer_fit", args=[posting])
        response = self.client.post(fit_url)
        self.assertContains(response, "Añade algún proyecto")
        request_fit.assert_not_called()

        CVProfile.objects.create(pk=1, full_name="Candidate", skills="Python")
        request_fit.return_value = {"verdict": "unknown", "rationale": "Resultado inválido."}
        response = self.client.post(fit_url)
        self.assertContains(response, "no devolvió un análisis de encaje válido")
        self.assertContains(response, "Reintentar análisis")
        self.assertContains(response, reverse("save_interested_offer", args=[posting]))
        self.assertFalse(Application.objects.exists())
        self.assertContains(self.client.get(fit_url), "Analizar encaje")

    def test_prepare_and_submit_a_saved_offer(self):
        response = self.run_search()
        interest_url = reverse("save_interested_offer", args=[posting_identity(self.posting_url)])
        pending_url = reverse("pending_applications")
        submitted_url = reverse("application_list")
        self.assertContains(response, "Me interesa")
        self.assertContains(response, interest_url)
        self.assertEqual(self.client.get(interest_url).status_code, 405)

        self.assertRedirects(self.client.post(interest_url), pending_url)
        self.assertRedirects(self.client.post(interest_url), pending_url)
        application = Application.objects.get()
        detail_url = reverse("application_detail", args=[application.pk])
        self.assertIsNone(application.applied_at)
        self.assertFalse(application.status_history.exists())
        self.assertContains(self.client.get(pending_url), detail_url)
        self.assertNotContains(self.client.get(submitted_url), detail_url)
        self.assertContains(self.run_search(greenhouse=[]), detail_url)
        self.run_search(greenhouse=[], lever=[])
        self.assertEqual(self.client.post(interest_url).status_code, 404)

        detail = self.client.get(detail_url)
        self.assertContains(detail, "Python Engineer")
        self.assertContains(detail, "Ver anuncio original en Greenhouse")
        self.assertContains(detail, "Ver anuncio original en Lever")
        self.assertContains(detail, application.offer_snapshot["modality"])
        self.assertContains(detail, "Completa tu perfil de CV")
        profile = CVProfile.objects.create(pk=1, full_name="Example Candidate", skills="Python\nSQL")
        self.assertNotContains(self.client.get(detail_url), "Adaptar CV manualmente")
        prepared_data = {"summary": "CV for this vacancy", "skills": "Python", "cv_language": "es"}
        generated = dict.fromkeys(SECTION_TITLES, "") | prepared_data
        with patch("offers.views.generate_cv_text", return_value=(generated, {})) as generate:
            preview = self.client.post(detail_url, {"action": "generate_ai_cv", "language": "es"})
            generate.assert_called_once_with(profile, application, "es", clarification=None)
        self.assertContains(preview, '<article class="cv-sheet mt-3">')
        self.assertFalse(CVVersion.objects.exists())
        self.assertRedirects(self.client.post(detail_url, {
            "action": "save_ai_cv", **prepared_data,
        }), detail_url + "#cv")
        application.refresh_from_db()
        prepared = application.prepared_cv_version
        self.assertEqual(prepared.content["text_sections"]["summary"], "CV for this vacancy")
        self.assertEqual(prepared.content["text_sections"]["skills"], "Python")
        self.assertIsNone(application.sent_cv_version_id)
        pdf_url = reverse("download_cv_version", args=[prepared.pk])
        self.assertContains(self.client.get(detail_url), pdf_url)
        pdf = self.client.get(pdf_url).content
        self.assertTrue(pdf.startswith(b"%PDF"))

        self.assertRedirects(self.client.post(detail_url, {"action": "mark_applied"}), detail_url)
        self.assertRedirects(self.client.post(detail_url, {"action": "mark_applied"}), detail_url)
        self.assertNotContains(self.client.get(pending_url), detail_url)
        self.assertContains(self.client.get(submitted_url), detail_url)
        application.refresh_from_db()
        self.assertEqual(application.sent_cv_version_id, prepared.pk)
        event = application.status_history.get()
        self.assertEqual(event.status, "applied")
        self.assertEqual(event.occurred_at, application.applied_at)
        self.assertContains(self.client.get(detail_url), "Aplicada · Pendiente de respuesta")
        self.assertContains(self.client.get(detail_url), pdf_url)
        profile.summary = "Updated base profile"
        profile.save(update_fields=["summary"])
        self.assertEqual(self.client.get(pdf_url).content, pdf)

    def test_cross_source_duplicate_keeps_both_links_and_history(self):
        JobBoard.objects.filter(source="Lever").update(company="Company A")
        description = (
            "Build Python APIs for our payments platform. Maintain integrations with banking providers "
            "and improve the reliability of transaction processing. Work with the backend team to "
            "review changes and monitor production performance during weekly releases."
        )
        greenhouse = self.greenhouse_job | {"content": description}
        lever = self.lever_job | {
            "text": greenhouse["title"],
            "hostedUrl": "https://jobs.lever.co/example/payments",
            "categories": {"location": "Madrid (Remote)"},
            "country": "ES",
            "descriptionPlain": description.replace("improve", "increase"),
            "lists": [],
        }
        distinct = lever | {
            "hostedUrl": "https://jobs.lever.co/example/analytics",
            "descriptionPlain": description.replace("payments platform", "analytics suite").replace(
                "banking providers", "advertising partners"
            ),
        }
        first = self.run_search(greenhouse=[greenhouse], lever=[])
        self.assertEqual(first.context["new_count"], 1)
        grouped = self.run_search(greenhouse=[greenhouse], lever=[lever, distinct])
        self.assertEqual(grouped.context["total_count"], 2)
        self.assertEqual(grouped.context["previous_count"], 1)
        self.assertContains(grouped, "Ver anuncio original en Greenhouse")
        self.assertContains(grouped, "Ver anuncio original en Lever")
        self.assertContains(grouped, lever["hostedUrl"])

        grouped_match = next(match for match in grouped.context["matches"] if len(match["links"]) == 2)
        mark_url = reverse("mark_application", args=[posting_identity(grouped_match["offer"]["url"])])
        self.client.post(mark_url)
        application = Application.objects.get()
        detail_url = reverse("application_detail", args=[application.pk])
        self.assertRedirects(self.client.post(detail_url, {"status": "interview"}), detail_url)

        lever_only = self.run_search(greenhouse=[], lever=[lever])
        self.assertEqual(lever_only.context["previous_count"], 1)
        self.assertContains(lever_only, detail_url)
        alias_url = reverse("mark_application", args=[posting_identity(lever["hostedUrl"])])
        self.assertRedirects(self.client.post(alias_url), detail_url)
        self.assertEqual(Application.objects.count(), 1)

        self.run_search(greenhouse=[], lever=[])
        next_visit = self.new_signed_in_client()
        applications = next_visit.get(reverse("application_list"), {"estado": "interview"})
        self.assertContains(applications, detail_url)
        detail = next_visit.get(detail_url)
        self.assertContains(detail, greenhouse["absolute_url"].replace("&", "&amp;"))
        self.assertContains(detail, lever["hostedUrl"])
        self.assertContains(detail, "<time datetime=", count=2)
        self.assertEqual(
            list(application.status_history.values_list("status", flat=True)),
            ["applied", "interview"],
        )

    def test_matching_vacancy_references_group_distinct_posting_urls(self):
        first = self.greenhouse_job | {"requisition_id": "PAY-42"}
        duplicate = first | {"absolute_url": self.posting_url.replace("42", "43")}
        distinct = first | {"absolute_url": self.posting_url.replace("42", "44"), "requisition_id": "PAY-44"}
        response = self.run_search(greenhouse=[first, duplicate, distinct], lever=[])
        self.assertEqual(response.context["total_count"], 2)
        self.assertEqual(response.context["matches"][0]["links"], [
            ["Greenhouse", first["absolute_url"]],
            ["Greenhouse", duplicate["absolute_url"]],
        ])

    def test_history_survives_partial_failure_and_refresh_does_not_search(self):
        extra = self.lever_job | {"hostedUrl": self.posting_url.replace("42", "99"), "text": "Python Developer"}
        first_response = self.run_search(lever=[self.lever_job, extra])
        self.assertEqual(first_response.context["new_count"], 2)
        first_seen = dict(SeenPosting.objects.values_list("key", "first_seen_at"))

        partial = self.run_search(failed_url=self.lever_url)
        self.assertEqual(partial.context["new_count"], 0)
        self.assertEqual(partial.context["previous_count"], 1)
        self.assertEqual(dict(SeenPosting.objects.values_list("key", "first_seen_at")), first_seen)

        added = self.greenhouse_job | {"absolute_url": self.posting_url.replace("42", "100")}
        resumed = self.run_search(greenhouse=[self.greenhouse_job, added], lever=[self.lever_job, extra])
        self.assertEqual(resumed.context["new_count"], 1)
        self.assertContains(resumed, "Vista por primera vez")

        with patch("offers.connectors.common.urlopen") as fetch:
            fresh_client = self.new_signed_in_client()
            new = fresh_client.get(reverse("search"), {"resultados": "nuevas"})
            previous = fresh_client.get(reverse("search"), {"resultados": "anteriores"})
            refreshed = fresh_client.get(reverse("search"))
            fetch.assert_not_called()
        self.assertEqual(len(new.context["matches"]), 1)
        self.assertTrue(new.context["matches"][0]["is_new"])
        self.assertEqual(len(previous.context["matches"]), 2)
        self.assertTrue(all(not item["is_new"] for item in previous.context["matches"]))
        self.assertEqual(refreshed.context["matches"], resumed.context["matches"])
        self.assertEqual(SeenPosting.objects.count(), 3)

    def test_graduates_title_receives_junior_priority(self):
        graduate_job = self.lever_job | {
            "text": "Math, Physics & Engineering Graduates",
            "hostedUrl": self.posting_url.replace("42", "43"),
        }
        response = self.run_search(lever=[graduate_job])
        matches = response.context["matches"]
        self.assertEqual(matches[0]["offer"]["title"], graduate_job["text"])
        self.assertEqual(matches[0]["ranking_reason"], "perfil junior en el título")
        self.assertGreater(matches[0]["priority"], matches[1]["priority"])

    def test_experience_labels_junior_ranking_and_senior_exclusion(self):
        senior = self.greenhouse_job | {
            "title": "Senior Backend Python Engineer",
            "absolute_url": self.posting_url.replace("42", "43"),
            "content": "5 years of professional experience with APIs.",
        }
        ambiguous = self.greenhouse_job | {
            "title": "Python Developer",
            "absolute_url": self.posting_url.replace("42", "44"),
            "content": "Ideally 2–3 years of experience.",
        }
        junior = self.greenhouse_job | {
            "title": "Junior Python Developer",
            "absolute_url": self.posting_url.replace("42", "45"),
            "content": "2–3 years of experience with APIs.",
        }
        response = self.run_search(greenhouse=[senior, ambiguous, junior], lever=[])
        self.assertEqual(response.context["matches"][0]["offer"]["title"], "Junior Python Developer")
        self.assertContains(response, "Experiencia indicada: 2–3 años")
        self.assertNotContains(response, senior["title"])
        self.assertContains(response, "Experiencia en años por confirmar")
        self.assertContains(response, "perfil junior en el título")

    def test_experience_wording(self):
        for description, expected, preferred in [
            ("At least 3 years of experience.", "Experiencia indicada: 3 años o más", True),
            ("Dos años de experiencia.", "Experiencia indicada: 2 años", True),
            ("3–5 years of experience.", "Experiencia indicada: 3–5 años", False),
            ("Python experience is a plus.", "Experiencia en años sin indicar", False),
            ("No 2 years of experience required.", "Experiencia en años por confirmar", False),
            ("Preferred qualifications: 3 years of experience.", "Experiencia en años por confirmar", False),
            ("2.5 years of experience.", "Experiencia en años por confirmar", False),
            ("2 years of experience. 5 years of professional experience with Python.", "Experiencia en años por confirmar", False),
        ]:
            with self.subTest(description=description):
                result = experience_of(normalize(description))
                self.assertEqual((result.label, result.preferred_range), (expected, preferred))

class TechnologyReviewTests(TestCase):
    def test_staff_can_publish_a_detected_technology(self):
        from django.contrib.auth import get_user_model
        from .models import TechnologyNote
        from .role_context import record_unknown_technologies, vacancy_context

        description = "Deliver events with NATS and Python."
        record_unknown_technologies(["NATS", "Python", "Redis", "Java"], "Backend", description)
        record_unknown_technologies(["NATS"], "Backend", description)
        note = TechnologyNote.objects.get()
        self.assertEqual(note.name, "NATS")
        def context_names():
            return [item["name"] for item in vacancy_context("Backend", description)["technologies"]]

        self.assertNotIn("NATS", context_names())
        url = reverse("admin:offers_technologynote_change", args=[note.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(get_user_model().objects.create_superuser("reviewer"))
        fields = {"name": "NATS", "tasks": "Consume events.", "published": "on"}
        self.assertContains(self.client.post(url, fields), "Añade el contexto")
        response = self.client.post(url, fields | {"source": "https://docs.nats.io/"})
        self.assertEqual(response.status_code, 302)
        self.assertIn("NATS", context_names())


class LoginTests(TestCase):
    def test_login_redirect_and_logout(self):
        from django.contrib.auth import get_user_model

        get_user_model().objects.create_user("candidate", password="test-only-password")
        login = reverse("login")
        self.assertContains(self.client.get(login), "Iniciar sesión")
        self.assertTrue(self.client.post(login, {"username": "candidate", "password": "wrong"}).context["form"].errors)
        signed_in = self.client.post(login, {
            "username": "candidate", "password": "test-only-password", "next": reverse("cv_profile"),
        })
        self.assertRedirects(signed_in, reverse("cv_profile"))
        self.assertContains(self.client.get(reverse("search")), "Cerrar sesión")
        self.assertRedirects(self.client.post(reverse("logout")), login)
        for url in (reverse("search"), reverse("cv_profile"), reverse("application_list"),
                    reverse("download_cv_version", args=[1])):
            with self.subTest(url=url):
                self.assertRedirects(self.client.get(url), f"{login}?next={url}")
        write_url = reverse("mark_application", args=["example"])
        self.assertRedirects(self.client.post(write_url), f"{login}?next={write_url}")
        self.assertEqual(self.client.get(reverse("admin:login")).status_code, 200)


class TechnologyDashboardTests(AuthenticatedTestCase):
    def test_staff_queue_publication_badge_and_clear(self):
        from .models import TechnologyNote

        url = reverse("technology_dashboard")
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(get_user_model().objects.create_superuser("staff-reviewer"))
        first = TechnologyNote.objects.create(name="Kafka")
        second = TechnologyNote.objects.create(name="RabbitMQ")
        self.assertContains(self.client.get(reverse("search")), "2 tecnologías pendientes")
        self.assertContains(self.client.get(url), "Copiar lista")
        self.client.post(reverse("technology_edit", args=[first.pk]), {
            "tasks": "Consumir eventos.", "source": "https://kafka.apache.org/", "published": "on",
        })
        self.client.post(url, {"pending_id": [first.pk, second.pk]})
        self.assertTrue(TechnologyNote.objects.filter(pk=second.pk).exists())
        self.client.post(url, {"confirm": "clear", "pending_id": [first.pk, second.pk]})
        self.assertTrue(TechnologyNote.objects.get(pk=first.pk).published)
        self.assertNotContains(self.client.get(url), "Copiar lista")
        self.assertNotContains(self.client.get(reverse("search")), "🔔")


class TaskLearningTests(AuthenticatedTestCase):
    def test_relevant_enabled_cards_change_fit_cache(self):
        from .models import TechnologyTask
        from .offer_fit import offer_fit_payload
        from .role_context import vacancy_context

        profile = CVProfile.objects.create(pk=1, full_name="Candidate", skills="Python")
        match = {"offer": {
            "title": "Backend engineer", "description": "Deploy using K8s.",
            "company": "Example", "location": "Spain", "url": "https://example.com/job",
        }}
        card = TechnologyTask.objects.get(technology="Kubernetes")
        context = vacancy_context("Backend engineer", "Deploy using K8s.")
        self.assertEqual([task["technology"] for task in context["learning_tasks"]], ["Kubernetes"])
        first, payload = offer_fit_payload(profile, match)
        self.assertIn("learning_tasks", json.loads(payload["input"])["backend_task_notes"])
        card.transferable_experience = "Container deployment with monitoring."
        card.save()
        changed, _ = offer_fit_payload(profile, match)
        self.assertNotEqual(first, changed)
        card.enabled = False
        card.save()
        disabled, _ = offer_fit_payload(profile, match)
        self.assertNotEqual(changed, disabled)
        self.assertEqual(vacancy_context("Backend", "Deploy using K8s.")["learning_tasks"], [])
        self.assertEqual(vacancy_context("Backend", "Python APIs.")["learning_tasks"], [])

    def test_staff_can_edit_learning_cards_in_admin(self):
        from .models import TechnologyTask
        self.user.is_staff = True
        self.user.is_superuser = True
        self.user.save()
        card = TechnologyTask.objects.get(technology="Agile")
        url = reverse("admin:offers_technologytask_change", args=[card.pk])
        self.assertContains(self.client.get(url), "Dificultad base")
        fields = {
            field: getattr(card, field)
            for field in ("technology", "aliases", "task", "ecosystem", "difficulty",
                          "prerequisites", "transferable_experience", "rationale", "source")
        }
        fields.update(difficulty="medium", enabled="on", _save="Guardar")
        self.assertEqual(self.client.post(url, fields).status_code, 302)
        card.refresh_from_db()
        self.assertEqual(card.difficulty, "medium")
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)


@override_settings(OPENAI_API_KEY="test-key")
class AutomaticLearningTests(TestCase):
    @patch("offers.offer_fit.request_cv_response")
    def test_fit_summary_boundary_and_fallback(self, request):
        from .cv_ai import CVGenerationError
        from .offer_fit import shorten_fit_rationale

        payload = {"model": "test", "max_output_tokens": 2000}
        limit = " ".join(["palabra"] * 45)
        self.assertEqual(shorten_fit_rationale(payload, "apply", limit), limit)
        request.assert_not_called()
        original = limit + " adicional"
        request.side_effect = [CVGenerationError("Sin conexión"), {"rationale": original}]
        for _ in range(2):
            self.assertEqual(shorten_fit_rationale(payload, "apply", original), limit + "…")

    @patch("offers.offer_fit.request_cv_response")
    def test_clarification_uses_required_duty_when_draft_mentions_optional_tool(self, request):
        from .offer_fit import build_fit_payload, request_fit_review

        match = {"offer": {"title": "Engineer", "company": "Example", "location": "Spain",
                          "description": "Operate APIs. Kubernetes is nice to have."}}
        payload = build_fit_payload({}, match, {})
        request.return_value = {"verdict": "check", "rationale": "Falta confirmar autonomía.",
                                "question": "¿Operaste APIs con K8s?", "optional_tools": ["Kubernetes", "K8s"],
                                "question_duty": "Operate APIs"}
        review = request_fit_review(payload)
        self.assertIn("Operate APIs", review["question"])
        self.assertNotIn("K8s", review["question"])
        self.assertEqual(review["verdict"], "check")
        request.return_value["question"] = "¿Cómo mantuviste la API?"
        self.assertEqual(request_fit_review(payload)["question"], "¿Cómo mantuviste la API?")

    def setUp(self):
        self.card = {
            "technology": "NATS", "task": "Consume events",
            "ecosystem": "Backend", "difficulty": "medium",
            "prerequisites": "Messaging and retries",
            "transferable_experience": "Operating message consumers helps.",
            "rationale": "Editorial estimate for reliable consumers.",
            "source": "https://docs.nats.io/",
        }

    @patch("offers.cv_ai.request_cv_response")
    def test_publishes_reuses_and_retries_without_overwriting_edits(self, request):
        from datetime import timedelta
        from django.utils import timezone
        from .learning import enrich_learning
        from .models import LearningResearch, TechnologyTask
        from .role_context import vacancy_context

        request.return_value = ({"cards": [self.card], "missing": []}, {self.card["source"]})
        enrich_learning("Backend", "Consume NATS events.")
        card = TechnologyTask.objects.get(technology="NATS")
        self.assertTrue(card.enabled)
        self.assertEqual(LearningResearch.objects.get().status, "complete")
        self.assertEqual(vacancy_context("Backend", "Consume NATS events.")["learning_tasks"][0]["task"],
                         "Consume events")
        enrich_learning("Backend", "Consume NATS events.")
        request.assert_called_once()
        card.difficulty = "hard"
        card.save()
        LearningResearch.objects.update(retry_at=timezone.now() - timedelta(seconds=1))
        enrich_learning("Backend", "Consume NATS events.")
        card.refresh_from_db()
        self.assertEqual(card.difficulty, "hard")
        self.assertEqual(TechnologyTask.objects.filter(technology="NATS").count(), 1)

    @patch("offers.cv_ai.request_cv_response")
    def test_partial_research_keeps_valid_cards_and_identifies_rejection(self, request):
        from .learning import enrich_learning
        from .models import LearningResearch, TechnologyTask

        cards = [self.card, dict(self.card, technology="NATS JetStream"), dict(self.card, task="Retry events")]
        request.return_value = ({"cards": cards, "missing": []}, {self.card["source"]})
        enrich_learning("Backend", "Consume NATS events.")
        research = LearningResearch.objects.get()
        self.assertEqual(research.status, "partial")
        self.assertIn("Ficha 2", research.error)
        self.assertIn("NATS JetStream", research.error)
        self.assertEqual(TechnologyTask.objects.filter(technology="NATS").count(), 2)

    @patch("offers.cv_ai.request_cv_response")
    def test_unverified_source_leaves_retryable_uncertainty(self, request):
        from .learning import enrich_learning
        from .models import LearningResearch, TechnologyTask
        from .role_context import vacancy_context

        request.return_value = ({"cards": [self.card], "missing": []}, set())
        enrich_learning("Backend", "Consume NATS events.")
        self.assertFalse(TechnologyTask.objects.filter(technology="NATS").exists())
        self.assertEqual(LearningResearch.objects.get().status, "failed")
        self.assertTrue(vacancy_context("Backend", "Consume NATS events.")["learning_uncertainty"])
        enrich_learning("Backend", "Consume NATS events.")
        request.assert_called_once()

    @patch("offers.cv_ai.request_cv_response")
    @patch("offers.offer_fit.request_cv_response")
    def test_fit_snapshots_rejected_card_warning(self, fit_request, research_request):
        from .offer_fit import get_offer_fit

        research_request.return_value = ({"cards": [self.card], "missing": []}, set())
        fit_request.return_value = {"verdict": "check", "rationale": "Conviene revisar las tareas."}
        profile = CVProfile.objects.create(skills="Python")
        match = {"offer": {"title": "Backend", "description": "Consume NATS events.",
                           "location": "Spain", "company": "Example", "url": "https://example.com/nats"}}
        review = get_offer_fit(profile, match, generate=True)
        self.assertIn("Contexto técnico incompleto", review["context_warning"])
        self.assertEqual(get_offer_fit(profile, match), review)

    @patch("offers.cv_ai.request_cv_response")
    @patch("offers.offer_fit.request_cv_response")
    def test_fit_entry_point_uses_new_cards_without_candidate_in_research(self, fit_request, research_request):
        from .offer_fit import get_offer_fit

        research_request.return_value = ({"cards": [self.card], "missing": []}, {self.card["source"]})
        fit_request.return_value = {"verdict": "check", "rationale": "Experiencia transferible por confirmar."}
        profile = CVProfile.objects.create(pk=1, full_name="Private name", skills="Private skills")
        match = {"offer": {"title": "Backend", "description": "Consume NATS events.",
                          "location": "Spain", "company": "Example", "url": "https://example.com/nats"}}
        self.assertNotIn("context_warning", get_offer_fit(profile, match, generate=True))
        research_payload = research_request.call_args.args[0]
        self.assertNotIn("Private", research_payload["input"])
        fit_payload = json.loads(fit_request.call_args.args[0]["input"])
        self.assertEqual(fit_payload["backend_task_notes"]["learning_tasks"][0]["technology"], "NATS")
        get_offer_fit(profile, match, generate=True)
        research_request.assert_called_once()
        fit_request.assert_called_once()

    @patch("offers.learning.enrich_learning")
    @patch("offers.offer_fit.request_cv_response")
    def test_cv_entry_point_starts_research(self, request, enrich):
        from .cv_ai import CVGenerationError, generate_cv_text

        profile = CVProfile.objects.create(pk=1, full_name="Candidate", skills="Python")
        application = record_application({"offer": {
            "title": "Backend", "company": "Example", "location": "Spain", "source": "Example",
            "url": "https://example.com/nats", "description": "Consume NATS events.",
        }}, interested=True)
        request.side_effect = CVGenerationError("Simulated CV failure")
        with self.assertRaises(CVGenerationError):
            generate_cv_text(profile, application, "es")
        enrich.assert_called_once_with("Backend", "Consume NATS events.")
