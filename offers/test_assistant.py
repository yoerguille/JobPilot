import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse

from .applications import record_application
from .assistant import HISTORY_LIMIT, SHORTCUTS
from .cv_ai import CVGenerationError
from .matching import posting_identity
from .models import (
    ApplicationStatus, CVProfile, LatestPostingFit, OfferExchange, OfferFitReview, SearchSnapshot, TechnologyNote,
)
from .offer_fit import offer_fit_payload
from .tests import AuthenticatedTestCase


@override_settings(OPENAI_API_KEY="test-key")
class OfferAssistantTests(AuthenticatedTestCase):
    def setUp(self):
        super().setUp()
        self.profile = CVProfile.objects.create(
            pk=1, full_name="Private Name", skills="Python", email="private@example.org", phone="555555555",
        )
        self.offer = {
            "title": "Backend Developer", "description": "Python y NATS. Contrato indefinido.",
            "company": "Example", "url": "https://example.org/job/42", "source": "Example", "location": "Sevilla",
        }
        self.match = {"offer": self.offer}
        self.key = posting_identity(self.offer["url"])
        self.snapshot = SearchSnapshot.objects.create(pk=1, data={"matches": [self.match]})
        self.url = reverse("search_offer_fit", args=[self.key], query={"resultados": "nuevas"})
        self.data = {"action": "ask_assistant", "question": "¿Qué es NATS?"}
        self.review = {"verdict": "check", "rationale": "Falta conocer tu autonomía.", "question": "¿Has usado colas?"}
        provider = patch("offers.assistant.request_cv_response", return_value={"answer": "NATS permite enviar mensajes."})
        self.provider = provider.start()
        self.addCleanup(provider.stop)

    def assess(self):
        fingerprint, _ = offer_fit_payload(self.profile, self.match)
        review = OfferFitReview.objects.create(fingerprint=fingerprint, review=self.review)
        return LatestPostingFit.objects.create(posting_key=self.key, review=review)

    @patch("offers.offer_fit.request_cv_response")
    def test_unreviewed_chat_uses_the_posting_without_a_profile_or_assessment(self, assess):
        page = self.client.get(self.url)
        self.assertContains(page, "Estoy aquí para resolver cualquier duda sobre esta oferta")
        self.assertContains(page, 'name="posting_only"')
        self.assertNotContains(page, "Analizar brechas")
        self.provider.assert_not_called()
        self.assertFalse(OfferExchange.objects.exists())
        self.assertEqual(self.client.post(self.url, self.data).status_code, 302)
        application = record_application(self.match, interested=True)
        detail = reverse("application_detail", args=[application.pk])
        self.assess()
        response = self.client.post(detail, self.data | {"posting_only": "1"}, HTTP_X_JOBPILOT_PANEL="assistant")
        self.assertNotContains(response, "Analizar brechas")
        self.assertContains(response, "NATS permite enviar mensajes.")
        self.assertEqual(self.provider.call_count, 2)
        for call in self.provider.call_args_list:
            data = json.loads(call.args[0]["input"])
            self.assertEqual(data["candidate"], {})
            self.assertIsNone(data["assessment"])
            self.assertEqual(data["vacancy"]["description"], self.offer["description"])
        self.client.logout()
        self.assertEqual(self.client.post(self.url, self.data).status_code, 302)
        assess.assert_not_called()
        self.assertEqual(self.provider.call_count, 2)

    @patch("offers.offer_fit.request_cv_response")
    def test_context_and_chat_leave_the_verdict_and_pending_question_unchanged(self, assess):
        TechnologyNote.objects.create(name="NATS", tasks="Mensajería entre servicios", published=True)
        self.review["context_warning"] = "Falta información sobre una herramienta."
        latest = self.assess()
        updated = latest.updated_at
        self.assertContains(self.client.get(self.url), "Pregunta sobre esta oferta")
        self.provider.assert_not_called()
        result = self.client.post(self.url, self.data | {"answer": "forged", "verdict": "apply"})
        self.assertEqual(result.url, self.url + "#asistente")
        payload = self.provider.call_args.args[0]
        self.assertFalse(payload["store"])
        self.assertNotIn("tools", payload)
        data = json.loads(payload["input"])
        self.assertEqual(data["question"], self.data["question"])
        self.assertEqual(data["history"], [])
        self.assertEqual(data["vacancy"]["description"], self.offer["description"])
        self.assertEqual(data["candidate"]["skills"], "Python")
        for value in (self.profile.full_name, self.profile.email, self.profile.phone, "forged"):
            self.assertNotIn(value, payload["input"])
        self.assertIn("Mensajería entre servicios", payload["input"])
        self.assertEqual(data["assessment"]["context_warning"], self.review["context_warning"])
        self.assertEqual(data["assessment"]["verdict"], "Tienes opciones")
        latest.refresh_from_db()
        self.assertEqual(latest.updated_at, updated)
        self.assertEqual(latest.review.review, self.review)
        page = self.client.get(self.url)
        self.assertContains(page, self.review["question"])
        self.assertContains(page, "NATS permite enviar mensajes.")
        self.provider.assert_called_once()
        assess.assert_not_called()

    def test_history_is_shared_with_saved_detail_and_uses_latest_clarification(self):
        latest = self.assess()
        self.client.post(self.url, self.data)
        app = record_application(self.match, interested=True, fit_review=self.review)
        detail = reverse("application_detail", args=[app.pk])
        revised = {"verdict": "apply", "rationale": "Ya has integrado servicios.",
                   "clarification": {"answer": "Publiqué eventos en mi proyecto.", "question": self.review["question"]}}
        latest.review.review = revised
        latest.review.save()
        self.snapshot.delete()
        pending = self.client.get(reverse("application_offer_fit", args=[app.pk]))
        self.assertContains(pending, "NATS permite enviar mensajes.")
        result = self.client.post(detail, self.data | {"question": "¿Es obligatorio?"}, HTTP_X_JOBPILOT_PANEL="assistant")
        self.assertContains(result, "¿Es obligatorio?")
        self.assertNotContains(result, "Adaptar CV")
        data = json.loads(self.provider.call_args.args[0]["input"])
        self.assertEqual(data["assessment"]["clarification"], revised["clarification"])
        self.assertEqual(data["assessment"]["verdict"], "Yo aplicaría")
        self.assertEqual(data["history"], [{"question": self.data["question"], "answer": "NATS permite enviar mensajes."}])
        page = self.client.get(detail)
        self.assertContains(page, self.review["rationale"])
        self.assertContains(page, revised["rationale"])
        self.client.post(detail, {"action": "mark_applied"})
        self.assertContains(self.client.get(detail), "¿Es obligatorio?")
        self.client.post(detail, self.data | {"status": ApplicationStatus.REJECTED})
        app.refresh_from_db()
        self.assertEqual(app.status, ApplicationStatus.APPLIED)
        self.assertEqual(app.fit_review, self.review)

    def test_only_recent_turns_for_this_user_and_posting_are_sent(self):
        self.assess()
        other = get_user_model().objects.create_user("other")
        for user, key in [(other, self.key), (self.user, posting_identity("https://example.org/job/43"))]:
            OfferExchange.objects.create(user=user, posting_key=key, question="Private", answer="Private")
        for index in range(HISTORY_LIMIT + 1):
            OfferExchange.objects.create(user=self.user, posting_key=self.key, question=f"Turn {index}", answer="OK")
        self.client.post(self.url, self.data)
        history = json.loads(self.provider.call_args.args[0]["input"])["history"]
        self.assertEqual([turn["question"] for turn in history], [f"Turn {i}" for i in range(1, HISTORY_LIMIT + 1)])
        page = self.client.get(self.url)
        self.assertContains(page, "Turn 0")
        self.assertNotContains(page, "Private")

    def test_grouped_links_keep_the_same_history(self):
        alternate = "https://example.net/another-link"
        self.match["links"] = [("Example", self.offer["url"]), ("Portal", alternate)]
        app = record_application(self.match, interested=True, fit_review=self.review)
        OfferExchange.objects.create(user=self.user, posting_key=posting_identity(alternate),
                                     question="¿Hay guardias?", answer="No se indica.")
        self.assertContains(self.client.get(reverse("application_detail", args=[app.pk])), "¿Hay guardias?")
        self.assess()
        self.assertContains(self.client.get(self.url), "¿Hay guardias?")

    def test_shortcuts_are_resolved_server_side(self):
        self.assess()
        for key, (_, question) in SHORTCUTS.items():
            response = self.client.post(self.url, {"action": "ask_assistant", "shortcut": key}, HTTP_X_JOBPILOT_PANEL="assistant")
            self.assertContains(response, question)
            self.assertEqual(json.loads(self.provider.call_args.args[0]["input"])["question"], question)
        self.assertEqual(OfferExchange.objects.count(), 4)

    def test_conflicting_saved_applications_do_not_share_history(self):
        self.assess()
        other = self.offer | {"url": "https://example.net/job/123"}
        record_application(self.match, interested=True)
        record_application({"offer": other}, interested=True)
        OfferExchange.objects.create(user=self.user, posting_key=posting_identity(other["url"]),
                                     question="Otra oferta", answer="Otra respuesta")
        self.match["links"] = [("Example", self.offer["url"]), ("Portal", other["url"])]
        self.snapshot.data = {"matches": [self.match]}
        self.snapshot.save()
        self.assertNotContains(self.client.get(self.url), "Otra oferta")
        self.client.post(self.url, self.data)
        self.assertEqual(json.loads(self.provider.call_args.args[0]["input"])["history"], [])

    def test_invalid_input_and_errors_preserve_draft_and_do_not_create_turns(self):
        self.assess()
        for invalid in [{"question": "  "}, {"question": "a" * 2001}, {"shortcut": "unknown"}]:
            self.assertContains(self.client.post(self.url, self.data | invalid), 'role="alert"')
        with override_settings(OPENAI_API_KEY=""):
            self.assertContains(self.client.post(self.url, self.data), "Configura OPENAI_API_KEY")
        self.provider.assert_not_called()
        self.provider.side_effect = [CVGenerationError("Servicio temporalmente no disponible."), {"answer": " "}, None]
        for _ in range(3):
            response = self.client.post(self.url, self.data, HTTP_X_JOBPILOT_PANEL="assistant")
            self.assertContains(response, self.data["question"])
            self.assertContains(response, 'role="alert"')
        self.assertFalse(OfferExchange.objects.exists())

    def test_user_and_model_text_are_escaped(self):
        self.assess()
        self.provider.return_value = {"answer": "<script>alert(1)</script>"}
        response = self.client.post(self.url, self.data | {"question": "<b>Hola</b>"}, HTTP_X_JOBPILOT_PANEL="assistant")
        self.assertContains(response, "&lt;b&gt;Hola&lt;/b&gt;")
        self.assertContains(response, "&lt;script&gt;")
        self.assertNotContains(response, "<script>")
