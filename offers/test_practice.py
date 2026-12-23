import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse

from .applications import record_application
from .cv_ai import CVGenerationError
from .models import (
    ApplicationStatus, CVVersion, InterviewPractice, LatestPostingFit, OfferFitReview,
)
from .practice import practice_url
from .tests import AuthenticatedTestCase


@override_settings(OPENAI_API_KEY="")
class PracticeTests(AuthenticatedTestCase):
    def setUp(self):
        super().setUp()
        self.application = record_application({"offer": {
            "title": "Desarrollo backend", "company": "Ejemplo", "location": "Sevilla",
            "source": "Portal", "url": "https://example.org/dev",
            "description": "Valorable Docker. Desarrollar APIs en Python. Monitorización con Grafana.",
        }})
        self.url = reverse("practice", args=[self.application.pk])
        self.detail = reverse("application_detail", args=[self.application.pk])
        self.review = OfferFitReview.objects.create(fingerprint="test", review={
            "verdict": "apply", "requirements": [
                {"area": "technology", "kind": "preferred", "importance": "secondary", "excerpt": "Docker"},
                {"area": "duty", "importance": "core", "excerpt": "Desarrollar APIs en Python", "status": "supported"},
                {"area": "technology", "importance": "core", "excerpt": "Grafana", "status": "missing"},
                {"area": "duty", "importance": "core", "excerpt": "private text", "status": "missing"},
            ],
        })
        LatestPostingFit.objects.create(posting_key=self.application.offer_snapshot["posting_key"], review=self.review)
        provider = patch("offers.practice.request_cv_response", return_value={
            "strength": "Buena estructura.", "improvement": "Explica el impacto.", "follow_up": "¿Qué mediste?",
        })
        self.provider = provider.start()
        self.addCleanup(provider.stop)

    def step(self, number, mode="general"):
        return practice_url(self.application.pk, mode, number)

    def submit(self, url, answer="Ejemplo de respuesta", action="next", **extra):
        token = self.client.get(url).context["token"]
        return self.client.post(url, {"token": token, "answer": answer, "action": action, **extra})

    def test_entry_points_and_questions_do_not_change_application_or_call_provider(self):
        self.assertContains(self.client.get(self.detail), self.url)
        first = self.client.get(self.url)
        self.assertContains(first, "Desarrollar APIs en Python")
        self.assertNotContains(first, "Revisar con IA")
        self.assertEqual(self.client.get(self.step(4)).context["item"]["excerpt"], "Grafana")
        self.assertFalse(InterviewPractice.objects.exists())
        self.application.status = ApplicationStatus.TECHNICAL_INTERVIEW
        self.application.save()
        self.assertContains(self.client.get(reverse("application_list")), self.url)
        self.assertEqual(self.client.get(self.url).context["mode"], "tecnica")
        self.assertContains(self.client.get(self.step(1, "tecnica")), "Desarrollar APIs en Python")
        self.provider.assert_not_called()

    def test_resume_recap_and_rehearsal_flags_are_independent_per_mode(self):
        for i in range(1, 6):
            response = self.submit(self.url, answer=f"Respuesta {i}", revisit="on" if i == 2 else "")
            self.assertRedirects(response, self.step(i + 1 if i < 5 else "repaso"))
        recap = self.client.get(self.url)
        self.assertEqual(recap.context["answered"], 5)
        self.assertEqual(recap.context["flagged"], 1)
        self.assertContains(recap, "Respuesta 5")
        self.assertContains(recap, "Imprimir o guardar PDF")
        self.assertRedirects(self.submit(self.step(2), "Otra versión"), self.step("repaso"))
        self.assertEqual(self.client.get(self.url).context["flagged"], 0)
        self.assertEqual(self.client.get(self.step(1, "tecnica")).context["answered"], 0)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, ApplicationStatus.APPLIED)
        self.assertEqual(OfferFitReview.objects.count(), 1)
        self.assertFalse(CVVersion.objects.exists())
        self.provider.assert_not_called()

    def test_practical_case_prefers_core_work_and_has_a_generic_fallback(self):
        for description, expected in [
            ("SQL deseable. Desarrollar APIs en Python.", "dos pedidos"),
            ("Consultas SQL", "líneas de detalle"),
            ("Automatización con n8n", "enviar la confirmación"),
            ("Excel avanzado", "indicador"),
            ("Eventos en NATS", "consumidor"),
            ("Analista funcional", "cierra una solicitud"),
            ("", "aislarías la causa"),
        ]:
            with self.subTest(description=description):
                self.application.offer_snapshot["description"] = description
                self.application.save()
                self.assertContains(self.client.get(self.step(3, "tecnica")), expected)
        self.provider.assert_not_called()

    def test_only_visible_sent_cv_content_is_used_and_questions_remain_stable(self):
        version = CVVersion.objects.create(
            posting_key=self.application.offer_snapshot["posting_key"], fingerprint="test",
            offer_title="Dev", company="Ejemplo", pdf=b"PDF",
            content={"profile": {"email": "private@example.org"}, "layout": {"hidden_sections": ["experience"]},
                     "text_sections": {"projects": "Ledger | API\n- Implementé APIs en Python.",
                                       "experience": "Puesto\n- Oculto"}},
        )
        self.application.prepared_cv_version = version
        self.application.save()
        initial = self.client.get(self.step(2))
        self.assertNotContains(initial, "Implementé APIs")
        self.application.status = ApplicationStatus.INTERESTED
        self.application.save()
        self.assertContains(self.client.get(self.detail), self.url)
        self.assertContains(self.client.get(self.step(2)), "CV preparado")
        self.application.status = ApplicationStatus.APPLIED
        self.application.sent_cv_version = version
        self.application.save()
        self.submit(self.url)
        self.application.sent_cv_version = None
        self.application.save()
        page = self.client.get(self.step(2))
        self.assertContains(page, "CV enviado")
        self.assertContains(page, "Ledger · Implementé APIs en Python.")
        self.assertNotContains(page, "private@example.org")
        self.assertNotContains(page, "Oculto")

    def test_other_users_and_stale_tabs_cannot_overwrite_saved_answers(self):
        old = self.client.get(self.url).context["token"]
        self.submit(self.url, "Mi respuesta")
        stale = self.client.post(self.url, {"action": "save", "token": old, "answer": "Texto pendiente"})
        self.assertContains(stale, "Texto pendiente", status_code=409)
        self.assertContains(self.client.get(self.step(1)), "Mi respuesta")
        self.client.force_login(get_user_model().objects.create_user("other"))
        self.assertNotContains(self.client.get(self.step(1)), "Mi respuesta")
        self.submit(self.url, "Segunda persona")
        self.assertEqual(InterviewPractice.objects.count(), 2)
        self.assertEqual(self.submit(self.url, action="delete").status_code, 404)
        self.submit(self.url, action="delete", confirm="yes")
        self.assertEqual(InterviewPractice.objects.get().owner, self.user)
        self.client.logout()
        self.assertRedirects(self.client.get(self.url), reverse("login") + "?next=" + self.url, fetch_redirect_response=False)

    def test_invalid_steps_and_answers_do_not_create_practice(self):
        for url in [self.step(0), self.step(6), self.step(1, "unknown")]:
            self.assertEqual(self.client.get(url).status_code, 404)
        for text in ["  ", "x" * 3001]:
            self.assertTrue(self.submit(self.url, answer=text).context["form"].errors)
        self.assertFalse(InterviewPractice.objects.exists())

    @override_settings(OPENAI_API_KEY="test")
    def test_feedback_only_sends_visible_question_excerpt_and_current_answer(self):
        self.submit(self.url, "Private answer")
        response = self.submit(self.step(2), "Desarrollé un módulo.", "feedback")
        self.assertEqual(response.url, self.step(2) + "#revision")
        payload = self.provider.call_args.args[0]
        self.assertFalse(payload["store"])
        data = json.loads(payload["input"])
        self.assertEqual(set(data), {"answer", "prompt", "excerpt"})
        self.assertNotIn("Private answer", payload["input"])
        self.assertEqual(data["answer"], "Desarrollé un módulo.")
        self.assertContains(self.client.get(self.step(2)), "¿Qué mediste?")
        self.submit(self.step(2), "Desarrollé un módulo.", "feedback")
        self.provider.assert_called_once()
        self.submit(self.step(2), "Otra respuesta", "save")
        self.assertNotContains(self.client.get(self.step(2)), "¿Qué mediste?")

    @override_settings(OPENAI_API_KEY="test")
    def test_ai_failure_or_invalid_feedback_does_not_lose_the_answer(self):
        self.provider.side_effect = [CVGenerationError("private"), {"strength": "Incomplete"}]
        for text in ["Mi primera idea", "Mi segunda idea"]:
            result = self.submit(self.step(1), text, "feedback")
            page = self.client.get(result.url)
            self.assertContains(page, "Respuesta guardada.")
            self.assertContains(page, text)
            self.assertNotContains(page, "private")
            self.assertNotIn("feedback", page.context["item"])

    @override_settings(OPENAI_API_KEY="test")
    def test_late_feedback_cannot_replace_newer_edits(self):
        def answer_while_waiting(payload):
            self.submit(self.step(1), "Versión actual", "save")
            return {"strength": "Sí", "improvement": "Detalle", "follow_up": "¿Cómo?"}

        self.provider.side_effect = answer_while_waiting
        self.submit(self.step(1), "Versión anterior", "feedback")
        item = InterviewPractice.objects.get().questions[0]
        self.assertEqual(item["answer"], "Versión actual")
        self.assertNotIn("feedback", item)
