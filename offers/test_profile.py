from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .cv_ai import candidate_evidence
from .models import CVProfile, Criteria, ProfileDraft
from .recommendations import profile_signals


class ProfileEditingTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("editor")
        self.client.force_login(self.user)
        self.url = reverse("cv_profile")
        self.preview = reverse("cv_preview")
        self.profile = CVProfile.objects.create(pk=1, full_name="Ana Pérez", skills="Python", languages="Español")
        self.task = {"projects-TOTAL_FORMS": "1", "projects-INITIAL_FORMS": "0",
                     "projects-0-description": "Automatizar el calendario"}

    def version(self):
        return self.client.get(self.url).context["version"]

    def post(self, **fields):
        return self.client.post(self.url, {"version": self.version(), **fields})

    def test_incomplete_draft_survives_reload_without_creating_a_profile(self):
        self.profile.delete()
        response = self.post(action="autosave", **self.task, csrfmiddlewaretoken="secret", unexpected="ignore")
        self.assertEqual(response.json()["pending"], ["projects"])
        self.assertEqual(ProfileDraft.objects.get().sections, {"projects": self.task})
        self.assertFalse(CVProfile.objects.exists())
        page = self.client.get(self.url)
        self.assertContains(page, "Borrador recuperado")
        self.assertContains(page, self.task["projects-0-description"])
        self.assertEqual(page.context["version"], response.json()["version"])
        self.assertNotContains(self.client.get(self.preview), self.task["projects-0-description"])
        self.assertRedirects(self.post(action="discard"), self.url)
        self.assertFalse(ProfileDraft.objects.exists())

    def test_save_section_does_not_validate_or_publish_other_drafts(self):
        response = self.post(section="skills", skills="Python\nDjango", email="invalid", **self.task)
        self.assertRedirects(response, self.url + "?guardado=1")
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.skills, "Python\nDjango")
        self.assertEqual(self.profile.email, "")
        self.assertEqual(self.profile.full_name, "Ana Pérez")
        self.assertFalse(self.profile.projects.exists())
        self.assertEqual(set(ProfileDraft.objects.get().sections), {"projects", "contact"})
        self.assertContains(self.client.get(self.preview), "Django")
        self.assertContains(self.client.get(self.url), "invalid")
        self.post(reset_section="contact")
        self.assertEqual(ProfileDraft.objects.get().sections, {"projects": self.task})

    def test_first_project_can_be_confirmed_before_contact_information(self):
        self.profile.delete()
        result = self.post(section="projects", **self.task, **{"projects-0-name": "Agenda"})
        self.assertRedirects(result, self.url + "?guardado=1")
        self.assertEqual(CVProfile.objects.get(pk=1).projects.get().name, "Agenda")
        self.assertFalse(ProfileDraft.objects.exists())

    def test_confirm_all_is_atomic_and_restores_invalid_input(self):
        page = self.post(action="save", skills="Django", **self.task)
        self.assertContains(page, "Revisa las secciones")
        self.assertTrue(page.context["blocks"]["projects"]["invalid"])
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.skills, "Python")
        self.assertFalse(self.profile.projects.exists())
        self.assertContains(self.client.get(self.url), "Django")
        self.post(action="save", **self.task, **{
            "projects-0-name": "Agenda", "projects-0-period": "2025",
            "projects-0-contribution": "Programé las alertas", "projects-0-technologies": "Django y SQLite",
        })
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.skills, "Django")
        self.assertFalse(ProfileDraft.objects.exists())
        page = self.client.get(self.preview)
        for text in ("Agenda", "2025", "Programé las alertas", "Django y SQLite", "Español"):
            self.assertContains(page, text)

    def test_deleted_project_remains_confirmed_until_explicit_save(self):
        project = self.profile.projects.create(name="Agenda")
        data = {"projects-TOTAL_FORMS": 1, "projects-INITIAL_FORMS": 1,
                "projects-0-id": project.pk, "projects-0-name": project.name, "projects-0-DELETE": "on"}
        self.post(action="draft", **data)
        self.assertContains(self.client.get(self.preview), project.name)
        self.assertTrue(self.client.get(self.url).context["blocks"]["projects"]["formset"][0]["DELETE"].value())
        self.post(section="projects", **data)
        self.assertFalse(self.profile.projects.exists())
        self.assertFalse(ProfileDraft.objects.exists())

    def test_drafts_do_not_reach_recommendations_or_candidate_evidence(self):
        before = candidate_evidence(self.profile), profile_signals(self.profile)
        self.post(action="draft", skills="Kubernetes", summary="Private draft", additional_context="Some notes")
        self.profile.refresh_from_db()
        self.assertEqual(before, (candidate_evidence(self.profile), profile_signals(self.profile)))
        self.assertNotContains(self.client.get(self.preview), "Private draft")

    @patch("offers.profile.refresh_recommendations")
    def test_reviews_only_after_confirming_professional_changes(self, refresh):
        Criteria.objects.create(pk=1, auto_fit_limit=3)
        with self.captureOnCommitCallbacks(execute=True):
            self.post(action="autosave", skills="Go")
            self.post(section="contact", phone="123")
            self.post(action="draft", headline="Developer")
        refresh.assert_not_called()
        with self.captureOnCommitCallbacks(execute=True):
            self.post(action="save")
        refresh.assert_called_once()
        with self.captureOnCommitCallbacks(execute=True):
            self.post(section="skills", skills="Go")
        refresh.assert_called_once()

    def test_stale_tab_cannot_overwrite_saved_or_confirmed_edits(self):
        first = self.version()
        draft = self.post(action="autosave", skills="Go").json()
        stale = self.client.post(self.url, {"version": first, "action": "autosave", "skills": "PHP"})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(ProfileDraft.objects.get().sections["skills"]["skills"], "Go")
        self.post(action="save")
        self.assertEqual(self.client.post(self.url, {"version": draft["version"], "skills": "PHP"}).status_code, 409)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.skills, "Go")

    def test_private_drafts_and_changed_shared_baseline(self):
        self.post(action="draft", summary="Private draft")
        self.client.force_login(get_user_model().objects.create_user("other"))
        self.assertNotContains(self.client.get(self.url), "Private draft")
        self.post(section="professional", summary="Other confirmed summary")
        self.client.force_login(self.user)
        self.assertContains(self.client.get(self.url), "El perfil confirmado ha cambiado")
        self.assertEqual(self.post(action="save").status_code, 409)
        self.assertRedirects(self.post(action="discard"), self.url)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.summary, "Other confirmed summary")

    def test_rejects_unknown_sections_and_mismatched_entry_ids(self):
        self.assertEqual(self.post(section="not-a-section").status_code, 400)
        self.profile.projects.create(name="Agenda")
        self.assertEqual(self.post(action="autosave", **self.task).status_code, 400)
        self.assertFalse(ProfileDraft.objects.exists())
