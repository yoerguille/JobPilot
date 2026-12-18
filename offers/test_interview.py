from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .applications import record_application
from .cv_ai import candidate_evidence
from .matching import posting_identity
from .models import (
    ApplicationStatus, CVProfile, Evidence, InterviewAnswer, LatestPostingFit, OfferFitReview,
    ProfileDraft, ProfileProposal, ProfileQuestion, SearchSnapshot,
)
from .recommendations import profile_signals


def requirement(excerpt="Excel avanzado", **values):
    return {"excerpt": excerpt, "status": "missing", "kind": "required", "importance": "core",
            "area": "technology", **values}


def posting(name):
    return {"offer": {"title": "Analista", "company": name, "location": "Sevilla", "source": "Greenhouse",
                      "url": f"https://example.org/{name}", "description": "Excel avanzado"}}


def review(match, *requirements, verdict="check"):
    key = posting_identity(match["offer"]["url"])
    cached = OfferFitReview.objects.create(fingerprint=key, review={
        "verdict": verdict, "requirements": list(requirements),
        "clarification": {"answer": "PRIVATE OFFER REPLY"}, "question": "PRIVATE QUESTION",
    })
    LatestPostingFit.objects.create(posting_key=key, review=cached)
    return cached


class InterviewTests(TestCase):
    def setUp(self):
        self.editor = get_user_model().objects.create_user("editor")
        self.client.force_login(self.editor)
        self.profile = CVProfile.objects.create(pk=1, full_name="Ana", skills="Python", headline="Dev", languages="ES")
        self.url = reverse("interview")

    def page(self, **params):
        return self.client.get(self.url, params)

    def post(self, page, operation, text="", **data):
        return self.client.post(self.url, {
            "question": page.context["current"].pk, "version": page.context["version"],
            "operation": operation, "text": text, **data,
        })

    def test_blank_profile_diagnosis_and_private_staging(self):
        self.profile.delete()
        page = self.page()
        self.assertContains(page, "Diagnóstico del perfil")
        self.assertEqual(len(page.context["diagnosis"]), 8)
        self.assertEqual(page.context["current"].target, "headline")
        self.assertRedirects(self.post(page, "prepare", "Analista junior"), self.url)
        self.assertFalse(CVProfile.objects.exists())
        self.assertEqual(ProfileDraft.objects.get().sections["professional"]["headline"], "Analista junior")
        self.assertEqual(InterviewAnswer.objects.get().proposal.state, "accepted")
        self.assertNotContains(self.client.get(reverse("cv_preview")), "Analista junior")
        self.assertEqual(self.page().context["current"].target, "languages")

    @patch("offers.cv_ai.request_cv_response")
    def test_consolidates_primary_requirements_across_active_reviews_only(self, remote):
        one, two, excluded = posting("One"), posting("Two"), posting("Excluded")
        one["links"] = [("Greenhouse", one["offer"]["url"]), ("Other", "https://example.org/duplicate")]
        record_application(one, interested=True)
        record_application(excluded)
        SearchSnapshot.objects.create(pk=1, data={"matches": [one, two, excluded]})
        review(one, requirement(), requirement("Manejo de Excel", status="partial"),
               requirement("Docker", kind="preferred"), requirement("SQL", kind="learnable"),
               requirement("Power BI", status="not_met"), requirement("Jira", importance="supporting"),
               requirement("Python o Java"), requirement("Python", status="supported"))
        review(two, requirement("Advanced Excel"))
        review(excluded, requirement("Jira"))
        page = self.page()
        question = page.context["current"]
        self.assertEqual(question.target, "Excel")
        self.assertEqual(len(question.posting_keys), 2)
        self.assertContains(page, "Ver 2 ofertas relacionadas")
        self.assertNotContains(page, "PRIVATE OFFER REPLY")
        self.assertNotContains(page, "PRIVATE QUESTION")
        self.assertEqual(set(ProfileQuestion.objects.values_list("target", flat=True)), {"Excel", "Python"})
        self.page()
        self.assertEqual(ProfileQuestion.objects.count(), 2)
        remote.assert_not_called()

    def test_synonyms_and_tasks_across_vacancies(self):
        one, two = posting("One"), posting("Two")
        SearchSnapshot.objects.create(pk=1, data={"matches": [one, two]})
        review(one, requirement("CI/CD systems"), requirement("Django REST Framework"))
        review(two, requirement("Maintain continuous integration", area="duty"), requirement("DRF"))
        pending = self.page().context["pending"]
        self.assertEqual(len(pending), 3)
        self.assertEqual({q.target for q in pending[:2]}, {"CI/CD", "Django REST Framework"})
        self.assertEqual([len(q.posting_keys) for q in pending[:2]], [2, 2])

    def test_recurring_duty_beats_one_gate_and_disappears_after_a_specific_example(self):
        one, two = posting("One"), posting("Two")
        self.profile.summary = "Trabajo con pruebas de software."
        self.profile.save()
        SearchSnapshot.objects.create(pk=1, data={"matches": [one, two]})
        review(one, requirement("Preparar pruebas de software", area="duty"), requirement(kind="gate"))
        review(two, requirement("Write tests", area="duty", status="partial"))
        page = self.page()
        self.assertEqual(page.context["current"].target, "Pruebas de software")
        self.assertContains(page, "qué resultado esperabas")
        self.profile.projects.create(name="Agenda", contribution="Comprobé que se rechazaban los pedidos duplicados.")
        self.assertEqual(self.page().context["current"].target, "Excel")

    def test_no_question_for_explicit_absence_or_detailed_skill(self):
        self.profile.skills = "No conozco Docker\nCon Python automaticé la generación de informes."
        self.profile.save()
        self.assertFalse(self.page().context["pending"])

    def test_correction_invalidates_an_older_example_form(self):
        page = self.page()
        result = self.post(page, "prepare", "Automaticé los informes.")
        old = self.client.get(result.url).context["version"]
        edit = self.page(question=page.context["current"].pk)
        self.post(edit, "answer", "Solo preparé una plantilla.")
        self.assertEqual(self.client.post(result.url, {"version": old, "operation": "confirm"}).status_code, 409)
        self.assertFalse(Evidence.objects.exists())

    def test_separate_interview_history_and_corrections_never_publish(self):
        before = candidate_evidence(self.profile), profile_signals(self.profile)
        page = self.page()
        question = page.context["current"]
        self.assertContains(self.post(page, "answer", "  "), "obligatorio")
        self.assertRedirects(self.post(page, "answer", "Private answer"), self.url)
        self.assertContains(self.page(), "Estás al día")
        self.assertEqual(self.post(page, "answer", "Old tab").status_code, 409)
        edit = self.page(question=question.pk)
        self.assertContains(edit, "Private answer")
        self.assertRedirects(self.post(edit, "answer", "Corrected answer"), self.url)
        self.assertEqual(InterviewAnswer.objects.get().text, "Corrected answer")
        self.assertFalse(ProfileDraft.objects.exists())
        self.assertFalse(Evidence.objects.exists())
        self.assertEqual(before, (candidate_evidence(self.profile), profile_signals(self.profile)))
        other = get_user_model().objects.create_user("other")
        self.client.force_login(other)
        self.assertNotContains(self.page(), "Corrected answer")
        self.assertEqual(self.page(question=question.pk).status_code, 404)
        self.assertEqual(self.post(edit, "answer", "Other").status_code, 404)
        self.assertEqual(self.client.get(reverse("new_example"), {"interview": InterviewAnswer.objects.get().pk}).status_code, 404)
        self.client.logout()
        self.assertEqual(self.page().status_code, 302)

    def test_skip_resume_and_snooze_are_neutral(self):
        original = candidate_evidence(self.profile)
        page = self.page()
        self.assertRedirects(self.post(page, "skip"), self.url)
        self.assertIsNone(self.page().context["current"])
        question = self.page().context["waiting"][0]
        self.assertEqual(question.state, "skipped")
        resumed = self.client.post(self.url, {
            "operation": "resume", "question": question.pk, "version": question.version,
        }, follow=True)
        self.assertEqual(resumed.context["current"], question)
        self.assertRedirects(self.post(resumed, "later"), self.url)
        self.assertIsNone(self.page().context["current"])
        ProfileQuestion.objects.update(snooze_until=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.page().context["current"], question)
        self.assertFalse(InterviewAnswer.objects.exists())
        self.assertEqual(original, candidate_evidence(self.profile))

    def test_obsolete_on_profile_change_and_reactivate_when_missing(self):
        page = self.page()
        self.profile.summary = "Implementé en Python un sistema de validaciones."
        self.profile.save()
        self.assertEqual(self.post(page, "answer", "too late").status_code, 409)
        self.assertEqual(ProfileQuestion.objects.get().state, "obsolete")
        self.assertIsNone(self.page().context["current"])
        self.profile.summary = ""
        self.profile.save()
        self.assertEqual(self.page().context["current"].state, "open")
        self.assertEqual(ProfileQuestion.objects.count(), 1)

    def test_submitted_offer_stops_triggering_and_profile_answers_not_repeated(self):
        one = posting("One")
        app = record_application(one, interested=True, fit_review={"requirements": [requirement()]})
        self.assertEqual(self.page().context["current"].target, "Excel")
        app.status = ApplicationStatus.APPLIED
        app.save()
        self.assertEqual(self.page().context["current"].target, "Python")
        self.assertEqual(ProfileQuestion.objects.get(target="Excel").state, "obsolete")

    def test_project_field_answer_goes_to_correct_draft_row_and_preserves_manual_edits(self):
        project = self.profile.projects.create(name="Agenda")
        path = reverse("cv_profile")
        version = self.client.get(path).context["version"]
        self.assertRedirects(self.client.post(path, {"version": version, "action": "interview",
                                                       "summary": "Private notes"}), self.url)
        page = self.page()
        self.assertContains(page, "Agenda")
        self.assertRedirects(self.post(page, "prepare", "Diseñé el servicio."), self.url)
        draft = ProfileDraft.objects.get()
        self.assertEqual(draft.sections["professional"]["summary"], "Private notes")
        self.assertEqual(draft.sections["projects"]["projects-0-contribution"], "Diseñé el servicio.")
        self.assertEqual(ProfileProposal.objects.get().target_id, project.pk)
        project.refresh_from_db()
        self.assertFalse(project.contribution)
        version = self.client.get(path).context["version"]
        self.client.post(path, {"version": version, "section": "projects"})
        project.refresh_from_db()
        self.assertEqual(project.contribution, "Diseñé el servicio.")
        self.assertEqual(ProfileDraft.objects.get().sections["professional"]["summary"], "Private notes")

    def test_draft_conflict_keeps_manual_input(self):
        self.profile.headline = ""
        self.profile.save()
        path = reverse("cv_profile")
        self.client.post(path, {"version": self.client.get(path).context["version"], "action": "draft",
                                "headline": "Manual"})
        self.assertRedirects(self.post(self.page(), "prepare", "Interview"), self.url)
        self.assertEqual(ProfileDraft.objects.get().sections["professional"]["headline"], "Manual")
        self.assertFalse(ProfileProposal.objects.exists())
        self.assertEqual(InterviewAnswer.objects.get().text, "Interview")

    def test_prepare_example_requires_confirmation_and_links_answer(self):
        project = self.profile.projects.create(name="Agenda", technologies="Python", contribution="Preparé la agenda.")
        page = self.page()
        self.assertContains(page, "En «Agenda» aparece Python")
        result = self.post(page, "prepare", "Validé los datos del calendario.")
        answer = InterviewAnswer.objects.get()
        edit = self.client.get(result.url)
        self.assertFalse(Evidence.objects.exists())
        self.assertEqual(edit.context["form"]["action"].value(), answer.text)
        self.assertEqual(edit.context["form"]["origin"].value(), f"projects:{project.pk}")
        self.assertEqual(edit.context["skills"][0]["name"].value(), "Python")
        submit = {"version": edit.context["version"], "operation": "confirm", "action": answer.text,
                  "origin": f"projects:{project.pk}", "visibility": "assessment",
                  "skills-TOTAL_FORMS": 1, "skills-INITIAL_FORMS": 1, "skills-0-name": "Python",
                  "skills-0-kind": "technology", "skills-0-practice": "independent"}
        self.assertRedirects(self.client.post(result.url, submit), self.url)
        answer.refresh_from_db()
        self.assertEqual(answer.evidence, Evidence.objects.get())
        self.assertIn(answer.text, str(candidate_evidence(self.profile)))
        self.assertNotIn(answer.text, str(candidate_evidence(self.profile, for_cv=True)))
        self.assertEqual(self.client.get(result.url).status_code, 404)
        self.assertIsNone(self.page().context["current"])
