from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .cv_ai import CVGenerationError, candidate_evidence
from .cv_pdf import render_cv_pdf
from .models import CVProfile, ProfileDraft, ProfileProposal, ProfileSource
from .recommendations import profile_signals

CV = """Ana Pérez
Desarrolladora backend
Ubicación: Sevilla
ana@example.org
+34 611 222 333
Resumen profesional
Creo servicios web.
Experiencia
Analista | Taller | 2021 - 2023
- Interpreté datos de ventas.
Proyectos
Agenda
Aportación: Programé la API.
Tecnologías: Python
Formación
Grado | Universidad | 2020
Habilidades: Django, Python, django
Idiomas
Inglés B2
"""


class ImportTests(TestCase):
    def setUp(self):
        self.editor = get_user_model().objects.create_user("editor")
        self.client.force_login(self.editor)
        self.url = reverse("profile_import")
        self.profile_url = reverse("cv_profile")

    def upload(self, text=CV, **options):
        response = self.client.post(self.url, {"text": text, **options}, follow=True)
        self.assertEqual(response.status_code, 200)
        return response

    def decide(self, page, action="accept", items=None):
        return self.client.post(page.request["PATH_INFO"], {
            "version": page.context["version"], "action": action,
            "selected": [item["proposal"].pk for item in (page.context["items"] if items is None else items)],
        })

    def edit(self, action="save", **data):
        version = self.client.get(self.profile_url).context["version"]
        return self.client.post(self.profile_url, {"action": action, "version": version, **data})

    @patch("offers.cv_import.request_cv_response")
    def test_import_from_scratch_review_and_confirm(self, remote):
        self.assertContains(self.client.get(self.profile_url), "Importar CV")
        initial = self.client.get(self.url)
        self.assertContains(initial, "Obtener propuestas")
        self.assertFalse(initial.context["form"].is_bound)
        page = self.upload()
        self.assertContains(page, "Programé la API.")
        self.assertContains(page, "Selecciona lo que quieras añadir.")
        self.assertFalse(CVProfile.objects.exists())
        self.assertFalse(ProfileDraft.objects.exists())
        self.assertRedirects(self.decide(page), self.profile_url)
        self.assertFalse(CVProfile.objects.exists())
        self.assertIsNone(ProfileSource.objects.get().profile)
        self.assertEqual(ProfileDraft.objects.get().sections["skills"]["skills"], "Django\nPython")
        self.assertRedirects(self.edit(), self.profile_url + "?guardado=1")
        profile = CVProfile.objects.get()
        self.assertEqual(profile, ProfileSource.objects.get().profile)
        self.assertEqual(profile.email, "ana@example.org")
        self.assertEqual(profile.location, "Sevilla")
        self.assertEqual(profile.summary, "Creo servicios web.")
        self.assertEqual(profile.experience.get().company, "Taller")
        self.assertEqual(profile.experience.get().period, "2021 - 2023")
        self.assertEqual(profile.projects.get().contribution, "Programé la API.")
        self.assertEqual(profile.projects.get().technologies, "Python")
        self.assertEqual(profile.education.get().institution, "Universidad")
        self.assertEqual(profile.languages, "Inglés B2")
        self.assertFalse(ProfileDraft.objects.exists())
        self.assertContains(self.upload(), "Revisión completada")
        remote.assert_not_called()

    def test_partial_decisions_resume_discard_and_forget(self):
        page = self.upload()
        path = page.request["PATH_INFO"]
        self.decide(page, items=page.context["items"][:1])
        accepted = ProfileProposal.objects.get(state="accepted")
        self.assertEqual(accepted.accepted_fields, {"full_name": "Ana Pérez"})
        self.assertIsNotNone(accepted.decided_at)
        self.assertEqual(self.decide(page).status_code, 409)
        page = self.upload(CV.replace("\n", "\r\n"))
        self.assertEqual(ProfileSource.objects.count(), 1)
        self.assertContains(page, "revisión anterior")
        self.assertNotIn(accepted, [item["proposal"] for item in page.context["items"]])
        self.assertRedirects(self.decide(page, action="reject"), path)
        self.assertTrue(ProfileProposal.objects.filter(state="rejected").exists())
        self.assertRedirects(self.client.post(path, {"action": "delete"}), self.url)
        self.assertFalse(ProfileProposal.objects.exists())
        self.assertFalse(ProfileSource.objects.exists())
        self.assertTrue(ProfileDraft.objects.exists())
        self.assertFalse(CVProfile.objects.exists())

    def test_import_is_private_and_requires_authentication(self):
        page = self.upload()
        path = page.request["PATH_INFO"]
        self.client.logout()
        self.assertEqual(self.client.get(path).status_code, 302)
        self.client.force_login(get_user_model().objects.create_user("other"))
        self.assertContains(self.client.get(self.url), "Aún no has importado")
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.post(path, {"action": "delete"}).status_code, 404)
        self.assertEqual(self.decide(page).status_code, 404)
        self.upload()
        self.assertEqual(ProfileSource.objects.count(), 2)

    def test_manual_changes_survive_and_suggestions_are_not_evidence(self):
        profile = CVProfile.objects.create(pk=1, full_name="Ana", skills="Python", headline="Original")
        signals = candidate_evidence(profile), profile_signals(profile)
        self.assertRedirects(self.edit(action="import", headline="Mi edición", skills="Python\nSQL"), self.url)
        page = self.upload()
        self.assertContains(page, "Se mantiene tu edición")
        self.assertNotIn({"skills": "Python"}, [p.fields for p in ProfileProposal.objects.all()])
        self.decide(page)
        draft = ProfileDraft.objects.get()
        self.assertEqual(draft.sections["professional"]["headline"], "Mi edición")
        self.assertEqual(draft.sections["skills"]["skills"], "Python\nSQL\nDjango")
        profile.refresh_from_db()
        self.assertEqual(signals, (candidate_evidence(profile), profile_signals(profile)))
        self.assertNotContains(self.client.get(reverse("cv_preview")), "Programé la API.")

    def test_match_by_identity_and_keep_edits_and_removed_rows(self):
        profile = CVProfile.objects.create(pk=1, full_name="Ana")
        job = profile.experience.create(role="Analista", company="Taller", description="Anterior")
        project = profile.projects.create(name="Agenda")
        self.edit(action="draft", **{
            "experience-INITIAL_FORMS": 1, "experience-TOTAL_FORMS": 1, "experience-0-id": job.pk,
            "experience-0-role": job.role, "experience-0-company": job.company, "experience-0-description": "Manual",
            "projects-INITIAL_FORMS": 1, "projects-TOTAL_FORMS": 1, "projects-0-id": project.pk,
            "projects-0-name": project.name, "projects-0-DELETE": "on",
        })
        page = self.upload(CV + "\nExperiencia\nAnalista | Otra empresa | 2024")
        self.assertTrue(ProfileProposal.objects.filter(section="experience", target_id=job.pk).exists())
        self.decide(page)
        self.assertEqual(ProfileProposal.objects.get(section="projects").state, "superseded")
        self.assertEqual(ProfileProposal.objects.get(section="experience", target_id=job.pk).accepted_fields,
                         {"period": "2021 - 2023"})
        self.assertRedirects(self.edit(), self.profile_url + "?guardado=1")
        job.refresh_from_db()
        self.assertEqual(job.description, "Manual")
        self.assertEqual(job.period, "2021 - 2023")
        self.assertEqual(profile.experience.count(), 2)
        self.assertTrue(profile.experience.filter(company="Otra empresa").exists())
        self.assertFalse(profile.projects.exists())

    def test_changed_profile_and_draft_require_fresh_comparison(self):
        profile = CVProfile.objects.create(pk=1, full_name="Ana")
        job = profile.experience.create(role="Analista", company="Taller")
        page = self.upload()
        job.delete()
        self.assertEqual(self.decide(page).status_code, 409)
        page = self.client.get(page.request["PATH_INFO"])
        self.assertTrue(next(i for i in page.context["items"] if i["proposal"].section == "experience")["blocked"])
        self.edit(action="draft", summary="Mi borrador")
        self.assertEqual(self.decide(page).status_code, 409)
        profile.skills = "Otra edición"
        profile.save()
        self.assertContains(self.client.get(page.request["PATH_INFO"]), "Resuelve el borrador")
        self.assertFalse(ProfileProposal.objects.exclude(state="pending").exists())

    def test_renamed_draft_job_cannot_receive_another_employers_description(self):
        profile = CVProfile.objects.create(pk=1, full_name="Ana")
        job = profile.experience.create(role="Analista", company="Taller")
        self.edit(action="draft", **{
            "experience-INITIAL_FORMS": 1, "experience-TOTAL_FORMS": 1, "experience-0-id": job.pk,
            "experience-0-role": job.role, "experience-0-company": "Otra empresa",
        })
        page = self.upload("Experiencia\nAnalista | Taller\n- Creé informes.")
        self.assertTrue(page.context["items"][0]["blocked"])
        self.decide(page)
        draft = ProfileDraft.objects.get().sections["experience"]
        self.assertEqual(draft["experience-0-company"], "Otra empresa")
        self.assertNotIn("experience-0-description", draft)

    def test_invalid_submissions(self):
        for data in ({}, {"text": CV, "document": SimpleUploadedFile("a.txt", b"test")},
                     {"document": SimpleUploadedFile("a.pdf", b"%PDF- broken")},
                     {"document": SimpleUploadedFile("a.docx", b"broken")},
                     {"document": SimpleUploadedFile("a.html", b"text")},
                     {"document": SimpleUploadedFile("a.txt", b"x" * (4 * 1024 * 1024 + 1))},
                     {"text": "a" * 32001}, {"text": "123"}):
            with self.subTest(keys=data.keys()):
                self.assertTrue(self.client.post(self.url, data).context["form"].errors)
        self.assertFalse(ProfileSource.objects.exists())
        page = self.upload()
        response = self.client.post(page.request["PATH_INFO"], {
            "action": "accept", "version": page.context["version"], "selected": ["99999"],
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(ProfileDraft.objects.exists())

    def test_jobpilot_pdf_and_docx_and_txt(self):
        pdf = render_cv_pdf({
            "profile": {"full_name": "Ana Gómez", "headline": "Programadora", "email": "ana@example.org",
                        "location": "Sevilla"},
            "experience": [{"role": "Analista", "company": "Taller", "period": "2021 - 2023",
                            "description": "Interpreté datos."}],
            "skills": ["Python", "SQL"],
        })
        document = BytesIO()
        with ZipFile(document, "w") as archive:
            archive.writestr("word/document.xml", (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:p><w:r><w:t>Habilidades</w:t></w:r></w:p><w:p><w:r><w:t>Go</w:t></w:r></w:p></w:document>'
            ))
        for name, content in (("a.pdf", pdf), ("a.docx", document.getvalue()), ("a.txt", b"Skills: Java")):
            response = self.client.post(self.url, {"document": SimpleUploadedFile(name, content)}, follow=True)
            self.assertContains(response, "Revisar propuestas")
        job = ProfileProposal.objects.get(section="experience")
        self.assertEqual(job.fields["period"], "2021 - 2023")
        self.assertEqual(job.fields["company"], "Taller")
        self.assertIn("Interpreté datos.", job.fields["description"])
        self.assertEqual(ProfileProposal.objects.filter(section="skills").count(), 4)

    @override_settings(OPENAI_API_KEY="test")
    @patch("offers.cv_import.request_cv_response")
    def test_ai_opt_in_excludes_header_and_rejects_unsupported_facts(self, remote):
        remote.return_value = {"professional": [], "education": [], "projects": [], "experience": [], "skills": [
            {"skills": "Python", "excerpt": "Django, Python"},
            {"skills": "Expert", "excerpt": "Python"},
            {"skills": "Invented", "excerpt": "Invented"},
        ], "languages": []}
        self.upload(use_ai="on")
        self.upload(use_ai="on")
        remote.assert_called_once()
        payload = remote.call_args.args[0]
        self.assertFalse(payload["store"])
        for sensitive in ("Ana Pérez", "ana@example.org", "611", "Sevilla"):
            self.assertNotIn(sensitive, payload["input"])
        self.assertEqual(ProfileProposal.objects.get(section="skills").fields, {"skills": "Python"})

    @override_settings(OPENAI_API_KEY="test")
    @patch("offers.cv_import.request_cv_response", side_effect=CVGenerationError("Error de conexión"))
    def test_ai_failure_allows_local_retry(self, remote):
        self.assertContains(self.upload(use_ai="on"), "Error de conexión")
        self.assertFalse(ProfileSource.objects.exists())
        self.assertContains(self.upload(), "Revisar propuestas")
