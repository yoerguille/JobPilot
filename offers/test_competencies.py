import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import TestCase, override_settings
from django.urls import reverse

from .applications import record_application
from .cv_ai import SECTION_TITLES, candidate_evidence, generate_cv_text
from .evidence import competency_summary, examples
from .models import (
    Competency, CompetencyEvidence, Criteria, CVProfile, Evidence, ProfileCompetency, ProfileDraft,
)
from .offer_fit import fit_candidate, offer_fit_payload
from .recommendations import profile_signals


class CompetencyTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user("editor"))
        self.profile = CVProfile.objects.create(pk=1, full_name="Ana", skills="Python")
        self.project = self.profile.projects.create(name="Agenda")
        self.new = reverse("new_example")
        self.index = reverse("competencies")
        self.offer = {"offer": {"title": "Developer", "company": "Example", "location": "Sevilla",
                                "source": "Greenhouse", "url": "https://example.com/job", "description": "Build APIs."}}

    def fields(self, path=None, **changes):
        path = path or self.new
        page = self.client.get(path)
        return {
            "version": page.context["version"], "operation": "confirm", "action": "Creé una API.",
            "origin": f"projects:{self.project.pk}", "visibility": "assessment",
            "skills-TOTAL_FORMS": 1, "skills-INITIAL_FORMS": 0 if path == self.new else 1,
            "skills-0-name": "DRF", "skills-0-kind": "technology", "skills-0-practice": "assisted",
            "skills-0-limits": "No hice el despliegue.", "skills-0-confidence": "specific",
        } | changes

    def add(self, **changes):
        response = self.client.post(self.new, self.fields(**changes))
        self.assertRedirects(response, self.index)
        return Evidence.objects.latest("pk")

    def test_from_blank_profile_and_authentication(self):
        self.profile.delete()
        self.add(origin="personal")
        self.assertEqual(CVProfile.objects.count(), 1)
        self.assertContains(self.client.get(self.index), "Django REST Framework")
        self.client.logout()
        self.assertEqual(self.client.get(self.index).status_code, 302)
        self.assertEqual(self.client.get(self.new).status_code, 302)

    def test_profile_shortcut_preserves_an_unrelated_private_draft(self):
        path = reverse("cv_profile")
        page = self.client.get(path)
        self.assertContains(page, "Añadir ejemplo de competencia")
        origin = f"projects:{self.project.pk}"
        response = self.client.post(path, {
            "version": page.context["version"], "summary": "Borrador", "example_origin": origin,
        }, follow=True)
        self.assertEqual(response.context["form"]["origin"].value(), origin)
        self.add()
        self.assertEqual(ProfileDraft.objects.get().sections["professional"]["summary"], "Borrador")
        self.assertNotContains(self.client.get(path), "El perfil confirmado ha cambiado")
        self.assertNotIn("Borrador", candidate_evidence(self.profile).values())

    def test_multiple_skills_per_example_and_aliases_across_sources(self):
        self.add(**{"skills-TOTAL_FORMS": 2, "skills-1-kind": "activity", "skills-1-name": "Diseño de APIs",
                    "skills-1-practice": "independent", "skills-1-task": "Definí los recursos."})
        job = self.profile.experience.create(role="Programadora", company="Empresa")
        self.add(origin=f"experience:{job.pk}", **{"skills-0-name": " django REST  framework "})
        self.assertEqual(Competency.objects.count(), 2)
        self.assertEqual(ProfileCompetency.objects.count(), 2)
        self.assertEqual(CompetencyEvidence.objects.count(), 3)
        data = candidate_evidence(self.profile)
        excerpt = data["projects.1.example.1.1"]
        self.assertIn("Práctica con ayuda", excerpt)
        self.assertIn("No hice el despliegue.", excerpt)
        self.assertNotIn("Definí los recursos.", excerpt)
        self.assertIn("Definí los recursos.", data["projects.1.example.1.2"])
        self.assertIn("Empresa", data["experience.1.example.2.1"])
        self.assertEqual(profile_signals(self.profile)["drf"].name, "Django REST Framework")

    def test_study_does_not_count_as_independent_use(self):
        course = self.profile.education.create(qualification="Datos", institution="Centro")
        self.add(origin=f"education:{course.pk}", **{"skills-0-practice": "study", "skills-0-name": "AsterDB"})
        self.assertTrue(profile_signals(self.profile)["asterdb"].coursework)
        self.assertIn("Estudio o ejercicios", candidate_evidence(self.profile)["education.1.example.1.1"])

    def test_source_edit_removal_reconfirmation_and_stable_ids(self):
        other = self.profile.projects.create(name="Second")
        self.add(origin=f"projects:{other.pk}", visibility="cv")
        self.project.delete()
        self.assertIn("Second", candidate_evidence(self.profile)["projects.1.example.1.1"])
        other.description = "El alcance cambió"
        other.save()
        self.assertContains(self.client.get(self.index), "Revisar origen")
        self.assertNotIn("drf", profile_signals(self.profile))
        self.assertNotIn("projects.1.example.1.1", candidate_evidence(self.profile, for_cv=True))
        path = reverse("edit_example", args=[Evidence.objects.get().pk])
        self.assertRedirects(self.client.post(path, self.fields(path, origin=f"projects:{other.pk}")), self.index)
        self.assertIn("drf", profile_signals(self.profile))
        other.delete()
        self.assertNotIn("drf", profile_signals(self.profile))
        self.assertContains(self.client.get(path), "Elige un nuevo origen")

    def test_cross_profile_links_rejected(self):
        other = CVProfile.objects.create(pk=2, full_name="Otro")
        project = other.projects.create(name="Ajeno")
        page = self.client.post(self.new, self.fields(origin=f"projects:{project.pk}"))
        self.assertIn("origin", page.context["form"].errors)
        with self.assertRaises(ValidationError):
            Evidence.objects.create(profile=self.profile, project=project, action="Test")
        item = self.add()
        foreign = ProfileCompetency.objects.create(profile=other, competency=Competency.objects.get())
        with self.assertRaises(ValidationError):
            CompetencyEvidence.objects.create(profile_competency=foreign, evidence=item, practice="study")
        with self.assertRaises(ValidationError), transaction.atomic():
            foreign.evidence.add(item, through_defaults={"practice": "study"})
        foreign_item = Evidence.objects.create(profile=other, action="Other")
        self.assertEqual(self.client.get(reverse("edit_example", args=[foreign_item.pk])).status_code, 404)

    def test_invalid_or_duplicate_skills_and_dates_are_atomic(self):
        for changes in ({"started": "2023-13"}, {"ended": "2022", "started": "2023"},
                        {"ongoing": "on", "ended": "2024"}, {"skills-0-last_used": "9999"},
                        {"started": "2021-06", "skills-0-last_used": "2021-05"},
                        {"skills-0-DELETE": "on"}, {"skills-0-practice": ""},
                        {"skills-TOTAL_FORMS": 2, "skills-1-name": "Django REST Framework",
                         "skills-1-practice": "independent", "skills-1-kind": "technology"}):
            with self.subTest(changes=changes):
                page = self.client.post(self.new, self.fields(**changes))
                self.assertContains(page, "Revisa los campos")
                self.assertFalse(Evidence.objects.exists())
                self.assertFalse(Competency.objects.exists())

    def test_merge_month_ranges_and_preserve_unknown_precision(self):
        self.add(started="2021-03", ended="2021-07", period="Primavera y verano")
        self.add(started="2021-06", ended="2021-10")
        self.add(started="2019", ended="2020")
        self.assertEqual(competency_summary(examples(self.profile))[0]["months"], 8)
        self.assertIn("Primavera y verano", fit_candidate(self.profile)["projects.1.example.1.1"])

    def test_last_use_limits_an_ongoing_example_and_partial_dates_stay_unknown(self):
        self.add(started="2022", ended="2022-10")
        self.assertIsNone(competency_summary(examples(self.profile))[0]["months"])
        self.add(started="2023-01", ongoing="on", **{"skills-0-last_used": "2023-04"})
        summary = competency_summary(examples(self.profile))[0]
        self.assertEqual(summary["months"], 4)
        self.assertFalse(summary["ongoing"])
        self.assertEqual(summary["last"], "2023-04")

    @patch("offers.competencies.refresh_recommendations")
    def test_edit_pause_delete_and_stale_tabs(self, refresh):
        before = offer_fit_payload(self.profile, self.offer)[0]
        item = self.add()
        refresh.assert_not_called()
        self.assertNotEqual(before, offer_fit_payload(self.profile, self.offer)[0])
        path = reverse("edit_example", args=[item.pk])
        old = self.fields(path)
        Criteria.objects.create(pk=1, auto_fit_limit=1)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertRedirects(self.client.post(path, old | {"operation": "pause"}), self.index)
        refresh.assert_called_once()
        self.assertEqual(before, offer_fit_payload(self.profile, self.offer)[0])
        self.assertEqual(self.client.post(path, old).status_code, 409)
        self.assertRedirects(self.client.post(path, self.fields(path, action="Hice pruebas.")), self.index)
        self.assertEqual(Evidence.objects.get().action, "Hice pruebas.")
        self.assertRedirects(self.client.post(path, self.fields(path, operation="delete")), self.index)
        self.assertFalse(ProfileCompetency.objects.exists())
        self.assertFalse(Evidence.objects.exists())
        self.assertTrue(self.profile.projects.exists())

    @override_settings(OPENAI_API_KEY="test")
    @patch("offers.offer_fit.get_offer_fit")
    @patch("offers.cv_ai.request_cv_response")
    def test_assessment_only_examples_cannot_leak_through_strategy_or_fact_check(self, remote, fit):
        private = "PRIVATE ACTION"
        self.add(action=private)
        self.add(visibility="cv", action="Visible contribution")
        self.assertIn(private, str(fit_candidate(self.profile)))
        self.assertNotIn(private, str(candidate_evidence(self.profile, for_cv=True)))
        application = record_application(self.offer, interested=True)
        fit.return_value = {"strategy": {"focus": private}, "rationale": private,
                            "clarification": {"answer": private, "question": private},
                            "requirements": [{"area": "duty", "importance": "core", "kind": "required",
                                              "excerpt": "Build APIs.", "explanation": private}]}
        remote.side_effect = [
            {"sections": dict.fromkeys(SECTION_TITLES, []) | {
                "summary": [{"text": "Visible contribution", "evidence": ["projects.1.example.1.1"]}],
            }, "unknown_technologies": []},
            {"decisions": [{"id": 1, "supported": True}]},
        ]
        draft, _ = generate_cv_text(self.profile, application, "en")
        self.assertEqual(draft["summary"], "Visible contribution")
        self.assertEqual(remote.call_count, 2)
        for call in remote.call_args_list:
            self.assertNotIn(private, json.dumps(call.args[0]))
            self.assertIn("Visible contribution", call.args[0]["input"])
