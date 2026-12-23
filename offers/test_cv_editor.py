import json
from io import BytesIO
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from pypdf import PdfReader

from .applications import record_application
from .cv_ai import SECTION_TITLES, candidate_evidence, generate_cv_text
from .cv_pdf import render_cv_pdf
from .cv_strategy import plan_content, prepare_sources, review_content, section_order
from .models import CVProfile, CVVersion
from .tests import AuthenticatedTestCase


def reader(pdf):
    return PdfReader(BytesIO(pdf))


class EditorialTests(SimpleTestCase):
    def test_duplicates_keep_distinct_contributions_and_flag_conflicting_dates(self):
        raw = {
            "projects.1.name": "Club Ledger", "projects.2.name": "Club Ledger — Gestión de cuentas",
            "projects.1.contribution": "Tests", "projects.2.contribution": "API",
            "projects.2.url": "https://example.com", "education.1.qualification": "ADE",
            "education.2.qualification": "ADE", "education.1.period": "2022", "education.2.period": "2023",
        }
        prepared, notes = prepare_sources(raw)
        self.assertIn("projects.2.url", raw)
        self.assertEqual(prepared["projects.1.url"], "https://example.com")
        self.assertEqual(prepared["projects.1.contribution.alt2"], "API")
        self.assertEqual(prepared["projects.1.contribution"], "Tests")
        self.assertFalse(any(key.endswith(".period") for key in prepared))
        self.assertIn("2022 / 2023", " ".join(notes))

    def test_different_project_urls_remain_separate(self):
        raw = {f"projects.{i}.{field}": value for i in [1, 2]
               for field, value in [("name", "App"), ("url", f"https://example.org/{i}")]}
        self.assertEqual(prepare_sources(raw)[0], raw)

    def test_imported_dates_consolidate_without_confusing_different_years(self):
        data = {
            "experience.1.role": "Analista", "experience.1.company": "Empresa",
            "experience.2.role": "Analista", "experience.2.company": "Empresa",
            "experience.1.period": "sept. de 2024 - actualidad · 2 años",
            "experience.2.period": "sep. 2024 – actualidad",
            "education.1.qualification": "Business Administration", "education.1.period": "2018 – 2023",
            "education.2.qualification": "Administración de Empresas", "education.2.period": "2018–2022",
            "education.1.institution": "Universidad del Valle Sur", "education.2.institution": "Valle Sur",
        }
        sources, notes = prepare_sources(data)
        self.assertNotIn("experience.2.role", sources)
        self.assertEqual(sources["experience.1.period"], "sep. 2024 – actualidad")
        self.assertIn("2018 – 2023 / 2018–2022", " ".join(notes))

    def test_reference_vacancies_prioritize_actual_duties_and_respect_manual_choice(self):
        sources = {
            "projects.1.contribution": "Python backend architecture tests",
            "projects.2.contribution": "Automatización con n8n y PostgreSQL",
            "experience.1.description": "Análisis funcional de incidencias con Excel y SQL",
        }
        for company, duty, source in (
            ("Derecho Virtual", "Automatización con n8n y CRM", "projects.2.contribution"),
            ("ElevenLabs", "Python backend architecture and tests", "projects.1.contribution"),
            ("Plexus", "Análisis funcional SQL y Excel", "experience.1.description"),
        ):
            with self.subTest(company=company):
                targets = {"optional": {"work": "Git", "priority": 3}, "core": {"work": duty, "priority": 1}}
                plan = plan_content(sources, targets, {})
                self.assertEqual(plan["priorities"][0]["suggested_sources"][0], source)
                self.assertEqual(plan["order"][1], source.split(".")[0])
                self.assertEqual(plan_content(sources, targets, {"focus": "skills"})["order"][1], "skills")

    def test_review_flags_redundancy_and_asks_about_uncovered_core_duty(self):
        plan = plan_content({}, {"task_1": {"priority": 1, "work": "Consultas SQL"}}, {})
        claims = [{"line": "Automaticé los procesos de gestión de incidencias" + suffix,
                   "section": section, "evidence": []}
                  for section, suffix in (("summary", "."), ("experience", " diarias."))]
        review = review_content(plan, claims, [])
        self.assertIn("Consultas SQL", review["enrichment_question"])
        self.assertIn("parecidas", " ".join(review["hints"]))

    def test_visibility_and_order(self):
        self.assertEqual(section_order({"focus": "auto", "suggested_first": "experience",
                                        "hidden_sections": ["languages", "summary"]}),
                         ["experience", "projects", "skills", "education"])


class PDFTests(SimpleTestCase):
    def test_three_distinct_styles_with_compact_links_periods_and_grouped_skills(self):
        outputs = set()
        for style in ("tech", "professional", "minimal"):
            data = render_cv_pdf({
                "language": "en", "layout": {"template": style, "focus": "skills"},
                "profile": {"full_name": "A & B", "github_url": "https://github.com/example"},
                "text_sections": {"projects": "Ledger | Sep. 2025 – present\n- API & tests",
                                  "skills": "Python\nDjango\nPostgreSQL\nGit\nDocker"},
                "project_links": {"ledger": "https://example.org/ledger"},
            })
            page = reader(data).pages[0]
            text = page.extract_text()
            self.assertLess(text.index("Development"), text.index("Ledger"))
            self.assertIn("View project", text)
            self.assertIn("Sep. 2025", text)
            self.assertIn("Tools", text)
            self.assertNotIn("https://", text)
            self.assertEqual({a.get_object()["/A"]["/URI"] for a in page["/Annots"]},
                             {"https://example.org/ledger", "https://github.com/example"})
            outputs.add(page.get_contents().get_data())
        self.assertEqual(len(outputs), 3)

    def test_minimal_overflow_fits_but_long_documents_keep_all_their_content(self):
        for count in (32, 90):
            pdf = render_cv_pdf({
                "profile": {"full_name": "Example Candidate", "headline": "Backend"},
                "text_sections": {"summary": "Developer", "experience": "Role | Org | 2024\n" +
                                  "\n".join(f"- Contribution {i}" for i in range(count)),
                                  "languages": "English B2"},
            })
            pages = reader(pdf).pages
            self.assertEqual(len(pages) == 1, count == 32)
            text = " ".join(page.extract_text() for page in pages)
            self.assertIn("English B2", text)
            self.assertEqual(text.count("Contribution"), count)


@override_settings(OPENAI_API_KEY="test")
class EditorTests(AuthenticatedTestCase):
    def setUp(self):
        super().setUp()
        self.application = record_application({"offer": {
            "title": "Python Developer", "company": "Example", "location": "España",
            "source": "Greenhouse", "url": "https://example.org/job", "description": "Automate tasks.",
        }}, interested=True)
        self.profile = CVProfile.objects.create(pk=1, full_name="Test", skills="Python")
        self.profile.projects.create(name="Ledger", contribution="Built REST endpoints.", url="https://example.org/app")
        self.detail = reverse("application_detail", args=[self.application.pk])
        self.data = {"cv_language": "es", "summary": "Perfil", "projects": "Ledger\n- API",
                     "languages": "English B2", "template": "tech", "length": "brief",
                     "focus": "projects", "hidden_sections": ["languages"]}

    def test_preferences_keep_each_label_and_selector_in_one_grid_cell(self):
        for data in (None, self.data | {"action": "preview_ai_cv"}):
            with self.subTest(preview=bool(data)):
                response = self.client.post(self.detail, data) if data else self.client.get(self.detail)
                options = response.context["cv_options"]
                fields = [response.context["generation_form"]["language"], options["template"],
                          options["focus"], options["length"]]
                cells = "".join(f"<div>{field.as_field_group()}</div>" for field in fields)
                self.assertInHTML(f'<div class="jp-cv-options">{cells}</div>', response.content.decode())

    def test_preview_matches_saved_pdf_and_settings_survive_reopening(self):
        with patch("offers.views.generate_cv_text") as generate:
            preview = self.client.post(self.detail, self.data | {"action": "render_ai_cv"})
            self.assertFalse(CVVersion.objects.exists())
            self.assertEqual(preview["Content-Type"], "application/pdf")
            self.assertIn("no-store", preview["Cache-Control"])
            text = reader(preview.content).pages[0].extract_text()
            self.assertNotIn("English B2", text)
            self.assertIn("Ver proyecto", text)
            self.client.post(self.detail, self.data | {"action": "save_ai_cv"})
            saved = CVVersion.objects.get()
            self.assertEqual(preview.content, saved.pdf)
            self.assertEqual(saved.content["text_sections"]["languages"], "English B2")
            self.assertEqual(self.client.get(self.detail).context["cv_options"]["template"].value(), "tech")
            url = reverse("download_cv_version", args=[saved.pk])
            self.assertIn("inline", self.client.get(url + "?inline=1")["Content-Disposition"])
            self.assertIn("attachment", self.client.get(url)["Content-Disposition"])
            self.client.post(self.detail, self.data | {"action": "save_ai_cv", "template": "minimal"})
            self.assertEqual(CVVersion.objects.count(), 2)
            self.assertEqual(self.client.get(url).content, preview.content)
            generate.assert_not_called()

    def test_bad_settings_or_empty_pdf_cannot_save(self):
        for change in ({"template": "other"}, {"hidden_sections": ["summary", "projects", "languages"]}):
            preview = self.client.post(self.detail, self.data | change | {"action": "render_ai_cv"})
            self.assertEqual(preview.status_code, 422)
            self.client.post(self.detail, self.data | change | {"action": "save_ai_cv"})
        self.assertFalse(CVVersion.objects.exists())

    @staticmethod
    def response(payload):
        if payload["text"]["format"]["name"] == "cv_fact_check":
            return {"decisions": [{"id": item["id"], "supported": True} for item in json.loads(payload["input"])]}
        sections = {key: [] for key in SECTION_TITLES}
        source = "projects.1.contribution"
        sections["summary"] = [{"text": "Built REST endpoints.", "evidence": [source]}]
        sections["projects"] = [{
            "heading": {"text": "Ledger", "evidence": ["projects.1.name"]},
            "highlights": [{"target": "role", "text": "Built REST endpoints.", "evidence": [source]}],
        }]
        if "cv_example" in json.loads(payload["input"])["candidate"]:
            sections["summary"].append({"text": "Tested payments.", "evidence": ["cv_example"]})
        return {"sections": sections, "unknown_technologies": []}

    @patch("offers.offer_fit.get_offer_fit", return_value={"requirements": []})
    @patch("offers.cv_ai.request_cv_response", side_effect=response)
    def test_depth_and_repetition_removal(self, request, fit):
        for depth, limit in (("brief", 3), ("balanced", 5), ("extended", 6)):
            draft, _ = generate_cv_text(self.profile, self.application, "en", layout={"length": depth})
            self.assertFalse(draft["summary"])
            self.assertIn("Built REST endpoints.", draft["projects"])
            payload = request.call_args_list[-2].args[0]
            schema = payload["text"]["format"]["schema"]["properties"]["sections"]["properties"]
            self.assertEqual(schema["projects"]["items"]["properties"]["highlights"]["maxItems"], limit)
            self.assertEqual(json.loads(payload["input"])["editorial_plan"]["length"], depth)

    @patch("offers.offer_fit.get_offer_fit", return_value={"requirements": []})
    @patch("offers.cv_ai.request_cv_response", side_effect=response)
    def test_example_requires_a_signed_question_and_only_enriches_this_draft(self, request, fit):
        data = {"action": "enrich_ai_cv", "example": "Tested payments.", "language": "es"}
        self.client.post(self.detail, data | {"review_token": "invalid"})
        request.assert_not_called()
        result = self.client.post(self.detail, {"action": "generate_ai_cv", "language": "es"})
        result = self.client.post(self.detail, data | {"review_token": result.context["review_token"]})
        self.assertEqual(result.context["text_form"]["summary"].value(), "Tested payments.")
        self.assertNotIn("Tested payments.", candidate_evidence(self.profile, for_cv=True).values())
        self.assertFalse(CVVersion.objects.exists())
        self.assertNotIn("answer", fit.call_args.kwargs)
        self.assertNotIn("generate", fit.call_args.kwargs)
