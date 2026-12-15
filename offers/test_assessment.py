import json
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from .applications import record_application, saved_match
from .assessment import assess_requirements, rate_fit
from .cv_ai import CVGenerationError, SECTION_TITLES, generate_cv_text
from .models import CVProfile, LatestPostingFit, OfferFitReview
from .offer_fit import get_offer_fit
from .tests import AuthenticatedTestCase


SECTOR = {
    "excerpt": "Conocimiento previo del sector sanitario", "kind": "required", "area": "sector",
    "importance": "core", "gap": "large", "status": "not_met",
    "explanation": "Confirmas que no conoces el sector.", "evidence": ["offer_clarification"],
}
ANSWER = "No tengo conocimientos sanitarios."
OFFER = {
    "title": "Analista funcional junior", "company": "Example", "url": "https://example.org/health",
    "description": "Conocimiento previo del sector sanitario. Excel avanzado. Deseable experiencia en proyectos sanitarios.",
    "location": "Sevilla", "source": "Portal",
}
RESPONSE = {
    "verdict": "check", "rationale": "El análisis de procesos es transferible.",
    "requirements": [SECTOR],
    "strategy": {"focus": "Destacar la gestión de pedidos.", "evidence": ["summary"]},
}


class RequirementTests(SimpleTestCase):
    def test_confirmed_sector_gap_outweighs_transferable_skills_without_becoming_a_gate(self):
        data = {"vacancy": OFFER, "candidate": {"summary": "Gestioné pedidos.", "offer_clarification": ANSWER}}
        review = assess_requirements(RESPONSE, data, "check")
        self.assertEqual((review["verdict"], review["fit_stars"]), ("low_priority", 2))
        self.assertEqual(review["requirements"][0]["evidence"][0]["excerpt"], ANSWER)
        self.assertEqual(review["strategy"]["evidence"][0]["excerpt"], "Gestioné pedidos.")

    def test_missing_evidence_cannot_be_a_confirmed_gap(self):
        data = {"vacancy": OFFER, "candidate": {"summary": "Gestioné pedidos."}}
        review = assess_requirements(RESPONSE | {"requirements": [SECTOR | {"evidence": []}]}, data, "apply")
        self.assertEqual(review["requirements"][0]["status"], "missing")
        self.assertEqual(review["requirements"][0]["gap"], "unknown")
        self.assertEqual(review["verdict"], "check")

    def test_preferences_do_not_lower_rating_and_overlapping_gaps_count_once(self):
        proven = SECTOR | {"status": "supported", "gap": "none"}
        self.assertEqual(rate_fit("apply", [proven, SECTOR | {"kind": "preferred"}])[:2], ("apply", 5))
        gap = SECTOR | {"area": "technology", "gap": "medium"}
        self.assertEqual(rate_fit("check", [gap, gap])[:2], ("check", 3))
        self.assertEqual(rate_fit("check", [gap, gap | {"excerpt": "Excel avanzado"}])[:2], ("low_priority", 2))

    def test_one_unknown_operation_does_not_cancel_proven_core_work(self):
        duty = SECTOR | {"area": "duty", "status": "supported", "gap": "none"}
        missing = duty | {"status": "missing", "gap": "unknown", "excerpt": "Reintentos"}
        self.assertEqual(rate_fit("low_priority", [duty, missing])[:2], ("check", 3))
        self.assertEqual(rate_fit("low_priority", [duty, missing, SECTOR])[:2], ("low_priority", 2))


@override_settings(OPENAI_API_KEY="test-key")
class SharedAssessmentTests(AuthenticatedTestCase):
    def setUp(self):
        super().setUp()
        self.profile = CVProfile.objects.create(pk=1, summary="Gestioné pedidos.")
        self.app = record_application({"offer": OFFER}, interested=True)
        self.match = saved_match(self.app)
        self.fit_url = reverse("application_offer_fit", args=[self.app.pk])
        self.detail = reverse("application_detail", args=[self.app.pk])
        self.initial = RESPONSE | {
            "question": "¿Qué conoces del sector sanitario?",
            "requirements": [SECTOR | {"status": "missing", "gap": "unknown", "evidence": []}],
        }

    @patch("offers.assistant.request_cv_response", return_value={"answer": "Falta conocimiento sanitario."})
    @patch("offers.cv_ai.request_cv_response")
    @patch("offers.offer_fit.request_cv_response")
    def test_fit_clarification_reaches_cv_and_chat_without_reassessment(self, fit, draft, chat):
        fit.side_effect = [self.initial, RESPONSE]
        self.client.post(self.fit_url)
        question = self.client.get(self.fit_url).context["review"]
        self.client.post(self.fit_url, {"question_id": question["question_id"], "answer": ANSWER})
        draft.side_effect = [
            {"sections": dict.fromkeys(SECTION_TITLES, []) | {
                "experience": [{"text": "Gestioné pedidos.", "evidence": ["summary"]}],
            }, "unknown_technologies": []},
            {"decisions": [{"id": 1, "supported": True}]},
        ]
        result = self.client.post(self.detail, {"action": "generate_ai_cv", "language": "es"})
        self.assertContains(result, "Poco probable")
        self.assertContains(result, "2 de 5 estrellas")
        self.assertContains(result, "Conocimiento del sector")
        self.assertContains(result, "Destacar la gestión de pedidos.")
        self.assertNotContains(result, "Revisar encaje y actualizar borrador")
        payload = json.loads(draft.call_args_list[0].args[0]["input"])
        self.assertEqual(payload["candidate"]["offer_clarification"], ANSWER)
        self.assertEqual(payload["assessment"]["verdict"], "low_priority")
        self.client.post(self.detail, {"action": "ask_assistant", "question": "¿Qué me falta?"})
        assistant = json.loads(chat.call_args.args[0]["input"])["assessment"]
        for field in ("requirements", "strategy", "fit_stars", "clarification"):
            self.assertEqual(assistant[field], payload["assessment"][field])
        self.assertEqual(fit.call_count, 2)
        self.assertContains(self.client.get(reverse("pending_applications")), "Poco probable")

    @patch("offers.offer_fit.request_cv_response", return_value=RESPONSE)
    def test_legacy_clarification_survives_an_assessment_upgrade(self, fit):
        clarification = {
            "answer": ANSWER, "question": self.initial["question"],
            "previous_verdict": "Tienes opciones", "previous_rationale": "Pendiente de confirmar.",
        }
        old = OfferFitReview.objects.create(fingerprint="a" * 64, review={
            "verdict": "check", "rationale": "Valoración anterior.", "clarification": clarification,
        })
        LatestPostingFit.objects.create(posting_key=self.app.offer_snapshot["posting_key"], review=old)
        review = get_offer_fit(self.profile, self.match, generate=True)
        self.assertEqual(review["clarification"], clarification)
        self.assertEqual(json.loads(fit.call_args.args[0]["input"])["candidate"]["offer_clarification"], ANSWER)
        self.assertEqual(review["verdict"], "low_priority")
        self.assertNotIn("question", review)
        self.assertEqual(get_offer_fit(self.profile, self.match), review)
        fit.assert_called_once()

    @patch("offers.offer_fit.request_cv_response", return_value=RESPONSE)
    def test_application_snapshot_can_restore_an_answer_without_a_latest_review(self, fit):
        self.app.fit_review = {
            "verdict": "check", "rationale": "Valoración anterior.",
            "clarification": {"answer": ANSWER, "question": self.initial["question"],
                              "previous_verdict": "Tienes opciones", "previous_rationale": "Por confirmar."},
        }
        self.app.save(update_fields=["fit_review"])
        review = get_offer_fit(self.profile, self.match, generate=True)
        self.assertEqual(review["clarification"]["answer"], ANSWER)
        self.assertEqual(review["fit_stars"], 2)
        self.app.refresh_from_db()
        self.assertEqual(self.app.fit_review["verdict"], "check")

    @patch("offers.offer_fit.request_cv_response")
    def test_returning_to_a_cached_profile_never_loses_the_answer(self, fit):
        fit.side_effect = [self.initial, self.initial, RESPONSE, RESPONSE]
        get_offer_fit(self.profile, self.match, generate=True)
        self.profile.skills = "SQL"
        baseline = get_offer_fit(self.profile, self.match, generate=True)
        get_offer_fit(self.profile, self.match, answer=ANSWER, question_id=baseline["question_id"])
        self.profile.skills = ""
        restored = get_offer_fit(self.profile, self.match, generate=True)
        self.assertEqual(restored["clarification"]["answer"], ANSWER)
        self.assertEqual(restored["fit_stars"], 2)
        self.assertNotIn("question", restored)

    @patch("offers.offer_fit.request_cv_response")
    def test_bad_evidence_or_invented_requirement_is_not_cached(self, fit):
        for changes in ({"excerpt": "Certificación obligatoria"}, {"evidence": ["unavailable"]}):
            fit.return_value = RESPONSE | {"requirements": [self.initial["requirements"][0] | changes]}
            with self.assertRaises(CVGenerationError):
                get_offer_fit(self.profile, self.match, generate=True)
        self.assertFalse(OfferFitReview.objects.exists())

    @patch("offers.cv_ai.request_cv_response")
    @patch("offers.offer_fit.request_cv_response")
    def test_cv_failure_does_not_lose_the_clarification_or_repeat_the_question(self, fit, draft):
        fit.side_effect = [self.initial, RESPONSE]
        original = get_offer_fit(self.profile, self.match, generate=True)
        draft.side_effect = CVGenerationError("No se pudo generar el CV.")
        with self.assertRaises(CVGenerationError):
            generate_cv_text(self.profile, self.app, "es", clarification={
                "question_id": original["question_id"], "answer": ANSWER,
            })
        revised = get_offer_fit(self.profile, self.match)
        self.assertEqual(revised["clarification"]["answer"], ANSWER)
        self.assertNotIn("question", revised)
        self.assertEqual(revised["fit_stars"], 2)
