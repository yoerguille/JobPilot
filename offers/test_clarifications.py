import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from .applications import record_application, saved_match
from .assessment import assess_requirements
from .clarification_facts import Use
from .cv_ai import CVGenerationError, candidate_evidence, generate_cv_text
from .matching import posting_identity
from .models import (
    CVProfile, ClarificationProposal, LatestPostingFit, OfferExchange, OfferFitReview, ProfileDraft,
)
from .offer_fit import offer_fit_payload
from .recommendations import profile_signals


class ClarificationTests(TestCase):
    def setUp(self):
        self.editor = get_user_model().objects.create_user("editor")
        self.client.force_login(self.editor)
        self.profile = CVProfile.objects.create(pk=1, summary="Gestión de pedidos.")
        self.app = record_application({"offer": {
            "url": "https://example.org/dev", "source": "Portal", "title": "Desarrollo",
            "description": "Uso de Python", "company": "Taller", "location": "Sevilla",
        }}, interested=True)
        self.match = saved_match(self.app)
        self.key = self.app.offer_snapshot["posting_key"]
        self.original = {
            "question": "¿Qué hiciste en el taller?", "answer": "Usé Python en un proyecto privado.",
            "previous_verdict": "Tienes opciones", "previous_rationale": "Falta información.",
        }
        self.review = OfferFitReview.objects.create(fingerprint=self.fingerprint(), review={
            "verdict": "check", "rationale": "Proyecto privado.", "clarification": self.original,
        })
        LatestPostingFit.objects.create(posting_key=self.key, review=self.review)
        self.index = reverse("clarifications")
        self.url = reverse("edit_clarification", args=[self.key])

    def fingerprint(self):
        return offer_fit_payload(self.profile, self.match)[0]

    def version(self):
        return self.client.get(self.url).context["version"]

    def post(self, action="confirm", **values):
        return self.client.post(self.url, {
            "version": self.version(), "topic": "Python", "statement": "Automaticé informes con Python.",
            "use": Use.ASSESSMENT, "action": action, **values,
        })

    def test_from_profile_or_fit_with_no_automatic_promotion(self):
        profile = reverse("cv_profile")
        response = self.client.post(profile, {"action": "clarifications", "headline": "Trabajo en curso",
                                              "version": self.client.get(profile).context["version"]})
        self.assertRedirects(response, self.index)
        self.assertEqual(ProfileDraft.objects.get().sections["professional"]["headline"], "Trabajo en curso")
        for route in ("application_detail", "application_offer_fit"):
            self.assertContains(self.client.get(reverse(route, args=[self.app.pk])), self.url)
        self.assertContains(self.client.get(self.index), "Desarrollo · Taller")
        self.assertContains(self.client.get(self.url), self.original["answer"])
        self.assertFalse(ClarificationProposal.objects.exists())
        self.assertEqual(candidate_evidence(self.profile), {"summary": self.profile.summary})

    def test_draft_is_private_even_with_a_shared_profile(self):
        self.assertRedirects(self.post("draft", statement="Borrador privado", use=Use.UNKNOWN), self.index)
        self.assertEqual(self.fingerprint(), self.review.pk)
        self.assertNotIn("python", profile_signals(self.profile))
        version = self.version()
        self.client.force_login(get_user_model().objects.create_user("second"))
        for path in (self.index, self.url):
            self.assertNotContains(self.client.get(path), "Borrador privado")
        self.assertEqual(self.post("remove", version=version).status_code, 409)
        self.client.force_login(self.editor)
        self.assertRedirects(self.post("remove"), self.index)
        self.assertFalse(ClarificationProposal.objects.exists())

    def test_unknown_stays_unconfirmed_and_negatives_cannot_be_exported(self):
        for use, statement in (
            (Use.UNKNOWN, "No lo sé."), (Use.ABSENCE, "No recuerdo si he usado Python."),
            (Use.CV, "Nunca he usado Python."), (Use.ASSESSMENT, "No tengo experiencia con Python."),
            (Use.CV, "I have not used Python."), (Use.CV, "No lo sé."), ("invalid", "Python"),
        ):
            with self.subTest(use=use, statement=statement):
                response = self.post(use=use, statement=statement)
                self.assertTrue(response.context["form"].errors)
                self.assertFalse(ClarificationProposal.objects.exists())
                self.assertEqual(self.fingerprint(), self.review.pk)

    def test_confirm_correct_limit_and_revoke_without_changing_original(self):
        self.post("draft", use=Use.UNKNOWN)
        version = self.version()
        self.assertRedirects(self.post(use=Use.ABSENCE, statement="Nunca usé Python."), self.index)
        fact = ClarificationProposal.objects.get()
        self.assertEqual((fact.review, fact.posting_key), (self.review, self.key))
        self.assertIn("Ausencia confirmada", candidate_evidence(self.profile)["absence.1"])
        self.assertNotIn("python", profile_signals(self.profile))
        self.assertEqual(candidate_evidence(self.profile, for_cv=True), {"summary": self.profile.summary})
        self.assertNotEqual(self.fingerprint(), self.review.pk)
        self.assertEqual(self.post("remove", version=version).status_code, 409)
        self.assertEqual(self.post("draft").status_code, 400)
        self.post()
        fingerprint = self.fingerprint()
        self.assertIn("python", profile_signals(self.profile))
        self.assertNotIn("clarification.1", candidate_evidence(self.profile, for_cv=True))
        self.post(use=Use.CV)
        self.assertEqual(self.fingerprint(), fingerprint)
        self.assertIn("Automaticé informes", candidate_evidence(self.profile, for_cv=True)["clarification.1"])
        self.assertEqual(ClarificationProposal.objects.count(), 1)
        self.assertRedirects(self.post("remove"), self.index)
        self.assertEqual(self.fingerprint(), self.review.pk)
        self.review.refresh_from_db()
        self.assertEqual(self.review.review["clarification"], self.original)

    def test_a_denied_skill_is_never_proof_of_experience(self):
        self.post(use=Use.ABSENCE, statement="Nunca usé Python.")
        data = {"candidate": candidate_evidence(self.profile), "vacancy": {"description": "Uso de Python"}}
        requirement = {
            "excerpt": "Uso de Python", "kind": "required", "area": "technology", "importance": "core",
            "explanation": "Python", "gap": "large", "evidence": ["absence.1"],
        }
        for status in ("supported", "partial", "not_met"):
            result = {"requirements": [dict(requirement, status=status)], "strategy": {"focus": "", "evidence": []}}
            checked = assess_requirements(result, data, "check")["requirements"][0]
            self.assertEqual(checked["status"], "not_met" if status == "not_met" else "missing")

    def test_shared_confirmation_read_only_for_another_editor(self):
        self.post()
        self.client.force_login(get_user_model().objects.create_user("second"))
        self.assertContains(self.client.get(self.url), "Automaticé informes")
        self.assertEqual(self.post("remove").status_code, 403)
        self.assertEqual(self.post(use=Use.CV).status_code, 403)
        self.assertEqual(ClarificationProposal.objects.get().use, Use.ASSESSMENT)

    def test_no_proposals_from_chat_or_unanswered_reviews(self):
        OfferExchange.objects.create(user=self.editor, posting_key=self.key, question="¿Python?", answer="Chat")
        self.review.review = {"question": "¿Python?", "verdict": "check"}
        self.review.save()
        self.assertNotContains(self.client.get(self.index), "Chat")
        self.assertEqual(self.client.post(self.url, {"action": "confirm", "answer": "Chat"}).status_code, 404)
        self.assertFalse(ClarificationProposal.objects.exists())

    def test_alias_and_new_assessment_reuse_original_source(self):
        alias = "https://example.org/other"
        record_application(dict(self.match, links=self.match["links"] + [["Portal", alias]]), interested=True)
        self.post()
        new_review = OfferFitReview.objects.create(fingerprint=self.fingerprint(), review=self.review.review)
        key = posting_identity(alias)
        LatestPostingFit.objects.create(posting_key=key, review=new_review)
        self.assertRedirects(self.client.get(reverse("edit_clarification", args=[key])), self.url)
        self.assertContains(self.client.get(self.index), "Desarrollo · Taller", count=1)
        self.post(use=Use.CV)
        self.assertEqual(ClarificationProposal.objects.get().review_id, self.review.pk)
        LatestPostingFit.objects.all().delete()
        self.assertRedirects(self.post("remove"), self.index)
        self.assertFalse(ClarificationProposal.objects.exists())

    @override_settings(OPENAI_API_KEY="test")
    @patch("offers.cv_ai.request_cv_response", side_effect=CVGenerationError("stop"))
    @patch("offers.offer_fit.get_offer_fit")
    def test_cv_request_only_uses_authorized_excerpt_even_on_original_posting(self, fit, draft):
        fit.return_value = self.review.review
        for use in (Use.ASSESSMENT, Use.CV):
            self.post(use=use)
            with self.assertRaisesMessage(CVGenerationError, "stop"):
                generate_cv_text(self.profile, self.app, "es")
            payload = json.loads(draft.call_args.args[0]["input"])
            self.assertNotIn("privado", str(payload))
            self.assertNotIn(self.original["question"], str(payload))
            self.assertEqual("Automaticé informes" in str(payload), use == Use.CV)
        other = dict(self.match, offer=dict(self.match["offer"], url="https://example.org/jobs"))
        _, payload = offer_fit_payload(self.profile, other)
        self.assertNotIn("privado", payload["input"])
        self.assertIn("Automaticé informes", json.loads(payload["input"])["candidate"]["clarification.1"])
