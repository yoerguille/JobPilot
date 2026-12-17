import io
import json
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .applications import record_application
from .automatic_fit import run_batch, schedule_fits
from .cv_ai import CVGenerationError, generate_cv_text, request_cv_response
from .matching import posting_identity
from .models import CVProfile, SearchSnapshot, TechnicalAnswer, TechnologyTask
from .offer_fit import get_offer_fit


@override_settings(OPENAI_API_KEY="test-key")
class OnDemandTests(TestCase):
    def setUp(self):
        self.profile = CVProfile.objects.create(skills="Private skills", full_name="Private name")
        self.duty = "Operate webhook retries with pg_net"
        self.match = {"offer": {
            "title": "Developer", "description": self.duty + ". Kubernetes is optional.",
            "company": "Example", "location": "Sevilla", "url": "https://example.org/dev", "source": "Example",
        }}
        self.question = "¿Incluye pg_net reintentos HTTP?"
        self.decision = {
            "needed": True, "technology": "pg_net", "duty_excerpt": self.duty,
            "technical_question": self.question, "reason": "La autonomía podría cambiar el veredicto.",
        }
        self.requirement = {
            "excerpt": self.duty, "area": "duty", "kind": "required", "importance": "core",
            "status": "missing", "gap": "unknown", "explanation": "", "evidence": [],
        }
        self.initial = {
            "verdict": "check", "rationale": "Falta confirmar autonomía.", "question": "¿Qué hiciste?",
            "requirements": [self.requirement], "strategy": {"focus": "", "evidence": []},
            "research_decision": self.decision, "optional_tools": ["Kubernetes"],
        }
        self.final = {"verdict": "low_priority", "rationale": "Falta experiencia operando reintentos."}
        self.source = "https://example.org/pg_net"
        self.fact = {"answer": "Requiere implementar reintentos.", "source": self.source,
                     "excerpt": "Custom retries"}
        fit = patch("offers.offer_fit.request_cv_response")
        self.fit = fit.start()
        self.addCleanup(fit.stop)
        research = patch("offers.fit_research.request_cv_response", return_value=(self.fact, {self.source}))
        self.research = research.start()
        self.addCleanup(research.stop)

    def generate(self):
        return get_offer_fit(self.profile, self.match, generate=True)

    def test_only_one_grounded_question_and_one_reassessment(self):
        self.fit.side_effect = [self.initial, self.final | {"research_decision": self.decision}]
        self.fact["answer"] += " ([example.org](https://example.org/pg_net?utm_source=openai))"
        review = self.generate()
        self.assertEqual(review["verdict"], "low_priority")
        self.assertEqual(review["research"]["answer"], "Requiere implementar reintentos.")
        self.assertEqual(review["research"]["origin"], "web")
        self.assertNotIn("question", review)
        self.assertNotIn("context_warning", review)
        self.assertEqual(self.generate(), review)
        self.assertEqual(get_offer_fit(self.profile, self.match), review)
        self.research.assert_called_once()
        payload = self.research.call_args.args[0]
        self.assertEqual(json.loads(payload["input"]), {"question": self.question, "references": []})
        self.assertEqual(payload["tool_choice"], "required")
        self.assertTrue(self.research.call_args.kwargs["include_sources"])
        first, second = [call.args[0] for call in self.fit.call_args_list]
        self.assertEqual(json.loads(first["input"])["backend_task_notes"], {})
        self.assertNotIn("tools", first)
        self.assertIn("research_decision", first["text"]["format"]["schema"]["required"])
        self.assertNotIn("research_decision", str(second["text"]))
        self.assertEqual(json.loads(second["input"])["backend_task_notes"],
                         {"verified_technical_answer": review["research"]})
        html = render_to_string("offers/assessment.html", {"review": review})
        self.assertIn(self.source, html)
        self.assertIn(self.question, html)

    def test_decision_must_be_material_grounded_and_impersonal(self):
        for change, requirement in [
            ({"needed": False}, {}), ({"duty_excerpt": "Made up"}, {}),
            ({"technical_question": "¿pg_net con Kubernetes?"}, {}),
            ({"technical_question": "¿pg_net para Example?"}, {}),
            ({"technical_question": "¿pg_net para Private skills?"}, {}),
            ({"technical_question": "¿pg_net para name@example.org?"}, {}),
            ({"technology": "Other", "technical_question": "¿Cómo funciona Other?"}, {}),
            ({}, {"kind": "preferred"}), ({}, {"kind": "learnable"}), ({}, {"importance": "supporting"}),
            ({}, {"kind": "gate", "area": "eligibility"}),
        ]:
            with self.subTest(change=change, requirement=requirement):
                self.match["offer"]["url"] += "x"
                self.fit.return_value = self.initial | {
                    "research_decision": self.decision | change,
                    "requirements": [self.requirement | requirement],
                }
                review = self.generate()
                self.assertNotIn("context_warning", review)
                self.assertEqual(review["question"], self.initial["question"])
                self.research.assert_not_called()

    def test_reuses_web_answer_between_postings_but_expires_it(self):
        self.fit.side_effect = [self.initial, self.final] * 3
        self.generate()
        self.match["offer"]["url"] += "2"
        self.assertEqual(self.generate()["research"]["origin"], "cache")
        self.research.assert_called_once()
        TechnicalAnswer.objects.update(updated_at=timezone.now() - timedelta(days=31))
        self.match["offer"]["url"] += "3"
        self.assertEqual(self.generate()["research"]["origin"], "web")
        self.assertEqual(self.research.call_count, 2)

    def test_reuse_only_grounded_local_references(self):
        TechnologyTask.objects.create(technology="Postgres extension", aliases="http, pg_net",
                                      task="Custom retries", source=self.source, enabled=True)
        self.research.return_value = self.fact, set()
        self.fit.side_effect = [self.initial, self.final, self.initial]
        review = self.generate()
        self.assertEqual(review["research"]["origin"], "local")
        payload = self.research.call_args.args[0]
        self.assertEqual(payload["tool_choice"], "auto")
        self.assertEqual(len(json.loads(payload["input"])["references"]), 1)
        self.assertFalse(TechnicalAnswer.objects.exists())
        self.match["offer"]["url"] += "2"
        self.fact["excerpt"] = "Not in the local reference"
        self.assertIn("context_warning", self.generate())

    def test_unverified_source_preserves_question_until_explicit_retry(self):
        self.fit.side_effect = [self.initial, self.final]
        self.research.side_effect = [(self.fact, set()), (self.fact, {self.source})]
        review = self.generate()
        self.assertIn(self.question, review["context_warning"])
        self.assertEqual(self.generate(), review)
        self.assertEqual(review["question"], self.initial["question"])
        self.assertFalse(TechnicalAnswer.objects.exists())
        self.fit.assert_called_once()
        self.research.assert_called_once()
        updated = get_offer_fit(self.profile, self.match, retry_research=True)
        self.assertEqual(updated["verdict"], "low_priority")
        self.assertNotIn("context_warning", updated)
        self.assertNotIn("pending_research", updated)
        self.assertEqual(self.generate(), updated)

    @patch("offers.cv_ai.request_cv_response", side_effect=CVGenerationError("Borrador interrumpido"))
    def test_worker_detail_retry_and_cv_share_one_assessment(self, draft):
        self.fit.side_effect = [self.initial, self.final]
        self.research.side_effect = [CVGenerationError("Error temporal"), (self.fact, {self.source})]
        with patch("offers.automatic_fit.executor.submit") as submit, patch("offers.automatic_fit.connections.close_all"):
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(schedule_fits([self.match], 1), 1)
            run_batch(submit.call_args.args[1])
        self.client.force_login(get_user_model().objects.create_user("test"))
        SearchSnapshot.objects.create(pk=1, data={"matches": [self.match]})
        url = reverse("search_offer_fit", args=[posting_identity(self.match["offer"]["url"])])
        self.assertContains(self.client.get(url), "Reintentar comprobación técnica")
        self.research.assert_called_once()
        page = self.client.post(url, {"action": "retry_research"}, follow=True)
        self.assertContains(page, self.source)
        self.assertNotContains(page, "Reintentar comprobación técnica")
        application = record_application(self.match, interested=True)
        with self.assertRaises(CVGenerationError):
            generate_cv_text(self.profile, application, "es")
        data = json.loads(draft.call_args.args[0]["input"])
        self.assertEqual(data["assessment"]["research"]["source"], self.source)
        self.assertNotIn("backend_task_notes", data)
        self.assertEqual(self.fit.call_count, 2)
        self.assertEqual(self.research.call_count, 2)

    def test_clarification_survives_a_failed_second_pass_and_retry(self):
        self.fit.side_effect = [
            self.initial | {"research_decision": {"needed": False}}, self.initial,
            CVGenerationError("Fallo temporal"), self.final,
        ]
        base = self.generate()
        revised = get_offer_fit(self.profile, self.match, answer="Private answer", question_id=base["question_id"])
        self.assertIn("context_warning", revised)
        self.assertEqual(revised["verdict"], "check")
        self.assertNotIn("question", revised)
        updated = get_offer_fit(self.profile, self.match, retry_research=True)
        self.assertEqual(updated["clarification"]["answer"], "Private answer")
        self.assertEqual(updated["verdict"], "low_priority")
        self.research.assert_called_once()
        self.assertNotIn("Private", self.research.call_args.args[0]["input"])
        for call in self.fit.call_args_list[1:]:
            self.assertEqual(json.loads(call.args[0]["input"])["candidate"]["offer_clarification"], "Private answer")

    def test_failed_or_unsafe_research_never_discards_the_first_review(self):
        self.fit.return_value = self.initial
        unsafe = "http://example.org/insecure"
        self.research.side_effect = [
            CVGenerationError("Servicio no disponible"), (self.fact | {"source": unsafe}, {unsafe}),
            ({}, set()), (self.fact | {"answer": ""}, {self.source}),
        ]
        for _ in range(4):
            self.match["offer"]["url"] += "x"
            review = self.generate()
            self.assertEqual(review["verdict"], "check")
            self.assertIn("context_warning", review)
            self.assertNotIn("research", review)
        self.assertEqual(self.fit.call_count, 4)
        self.assertFalse(TechnicalAnswer.objects.exists())

    @patch("offers.cv_ai.urlopen")
    def test_completed_open_page_is_a_source(self, open_url):
        open_url.return_value = io.BytesIO(json.dumps({"status": "completed", "output": [
            {"type": "web_search_call", "status": "completed", "action": {"type": "open_page", "url": self.source}},
            {"type": "web_search_call", "status": "failed", "action": {"type": "open_page", "url": "https://other.org"}},
            {"type": "message", "content": [{"type": "output_text", "text": "{}"}]},
        ]}).encode())
        self.assertEqual(request_cv_response({"model": "test"}, include_sources=True), ({}, {self.source}))
