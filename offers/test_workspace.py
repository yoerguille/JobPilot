from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .applications import record_application
from .cv_ai import SECTION_TITLES, cv_text_content
from .history import save_search
from .matching import find_matches, posting_identity
from .models import (
    Application, ApplicationStatus, Criteria, CVProfile, CVVersion, LatestPostingFit, OfferFitReview, SearchSnapshot,
)
from .offer import Offer
from .preference_pay import annual_minimum


class WorkspaceTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user("viewer"))
        self.home = reverse("home")
        self.saved = reverse("pending_applications")
        self.board = reverse("application_list")

    def snapshot(self):
        self.profile = CVProfile.objects.create(pk=1, full_name="Alex Test", skills="Python")
        self.criteria = Criteria.objects.create(pk=1, keywords="Python")
        offers = [
            Offer("Junior Python Developer", company, "Madrid", "Board", f"https://example.org/{company}", "Python")
            for company in ("First", "Second", "Third")
        ]
        return save_search(self.criteria, find_matches(offers, self.criteria), [], 1, {}).data["matches"]

    def test_empty_home_and_access_control(self):
        response = self.client.get(self.home)
        self.assertContains(response, "Crear mi perfil")
        self.assertEqual(response.context["filled"], 0)
        self.assertFalse(CVProfile.objects.exists())
        self.client.logout()
        self.assertRedirects(self.client.get(self.home), reverse("login") + "?next=/")

    @patch("offers.views.get_offer_fit", return_value=None)
    def test_search_overview_keeps_eligibility_and_sources_visible_without_generating_a_review(self, fit):
        self.snapshot()
        snapshot = SearchSnapshot.objects.get()
        match = snapshot.data["matches"][0]
        match["geography"] = "Pendiente de confirmar si admite trabajar desde España"
        match["offer"]["description"] = "Python\nLong description & more"
        match["links"].append(["Other board", "https://example.org/other"])
        snapshot.save()
        url = reverse("search_offer_fit", args=[posting_identity(match["offer"]["url"])])
        page = self.client.get(url, {"resultados": "recomendadas"})
        self.assertTemplateUsed(page, "offers/offer_summary.html")
        self.assertContains(page, "Sin valorar")
        self.assertContains(page, match["geography"])
        self.assertContains(page, '<details class="jp-card jp-disclosure">', count=1)
        self.assertContains(page, '<p class="jp-description">Python<br>Long description &amp; more</p>', html=True)
        self.assertContains(page, "Ver anuncio original en Other board")
        self.assertNotContains(page, "Historial de estados")
        fit.assert_called_once_with(self.profile, match, generate=False)

        fit.return_value = {"verdict": "check", "question": "Python?", "question_id": "test"}
        page = self.client.get(url)
        self.assertContains(page, 'href="#encaje">Resolver duda')
        self.assertContains(page, '<a href="#encaje" class="jp-badge" data-verdict="check">Tienes opciones</a>', html=True)

    def test_submitted_overview_keeps_long_content_and_editors_collapsed(self):
        match = self.snapshot()[0]
        match["offer"]["description"] = "Long description\n<script>sample</script>"
        match["experience"] = "Experiencia indicada: 2 años"
        app = record_application(match)
        url = reverse("application_detail", args=[app.pk])
        page = self.client.get(url)
        self.assertContains(page, "<div><dt>Experiencia</dt><dd>2 años</dd></div>", html=True)
        self.assertContains(page, '<details class="jp-card jp-disclosure">', count=2)
        self.assertContains(page, "Long description<br>&lt;script&gt;sample&lt;/script&gt;")
        self.assertContains(page, '<details class="jp-status-editor">')
        self.assertContains(self.client.post(url, {"status": "invalid"}), '<details class="jp-status-editor" open>')
        for view in ("lista", "tablero"):
            listing = self.client.get(self.board, {"vista": view})
            self.assertContains(listing, '<details class="jp-card-editor">')
            self.assertContains(listing, f'href="{url}"')

    def test_saved_overview_prioritizes_pending_question_and_keeps_submission_separate(self):
        match = self.snapshot()[0]
        app = record_application(match, interested=True, fit_review={"verdict": "check", "question": "Python?"})
        page = self.client.get(reverse("application_detail", args=[app.pk]))
        self.assertContains(page, 'href="#encaje">Resolver duda')
        self.assertContains(page, '<details data-panel="cv" class="jp-card jp-disclosure">')
        self.assertNotContains(page, "Historial de estados")
        self.assertNotContains(page, "jp-status-editor")

    def test_offer_flow_keeps_chat_separate_and_guides_new_users_to_fit(self):
        match = self.snapshot()[0]
        app = record_application(match, interested=True)
        for url in (reverse("application_detail", args=[app.pk]),
                    reverse("search_offer_fit", args=[posting_identity(match["offer"]["url"])])):
            with self.subTest(url=url):
                page = self.client.get(url)
                self.assertContains(page, 'data-tabs data-flow')
                self.assertContains(page, 'href="#cv" data-after-fit')
                self.assertContains(page, "Continuar a mi encaje")
                self.assertContains(page, "Volver al resumen")
                self.assertContains(page, 'class="jp-chat-dock"', count=1)
                self.assertNotContains(page, 'data-panel="asistente"')
                self.assertNotContains(page, 'href="#asistente"')

    def test_loading_feedback_is_scoped_to_manual_analysis_actions(self):
        first = self.snapshot()[0]
        posting = posting_identity(first["offer"]["url"])
        app = record_application(first, interested=True)
        detail = reverse("application_detail", args=[app.pk])
        fit = reverse("search_offer_fit", args=[posting])
        for url in (reverse("search"), self.saved, detail, fit):
            with self.subTest(url=url):
                page = self.client.get(url)
                self.assertContains(page, 'data-loading="Analizando encaje…"')
                self.assertContains(page, 'class="jp-loading-status" role="status"', count=1)
                self.assertNotContains(page, 'aria-busy="true"')
        self.assertContains(self.client.get(detail), 'data-loading="Adaptando CV…"')
        self.assertNotContains(self.client.get(self.board), "data-loading=")
        with patch("offers.views.get_offer_fit", return_value={
            "verdict": "check", "question": "What did you build?", "question_id": "test",
            "pending_research": True,
        }):
            page = self.client.get(fit)
            self.assertContains(page, 'data-loading="Revisando encaje…"')
            self.assertContains(page, 'data-loading="Comprobando requisitos…"')
            self.assertNotContains(page, 'data-loading="Analizando encaje…"')

    @patch("offers.views.schedule_fits")
    @patch("offers.views.fetch_job_board")
    @patch("offers.views.get_offer_fit")
    def test_home_reuses_search_and_current_criteria_without_actions(self, fit, fetch, schedule):
        self.snapshot()
        original = SearchSnapshot.objects.get().data
        page = self.client.get(self.home)
        self.assertContains(page, "¡Hola, Alex!")
        self.assertEqual(page.context["recommended_count"], 3)
        self.assertContains(page, "?resultados=recomendadas#resumen")
        self.assertEqual(page.context["filled"], 2)
        self.assertEqual(self.client.get(self.home, {"resultados": "nuevas"}).context["total_count"], 3)
        self.criteria.keywords = "Java"
        self.criteria.save()
        self.assertEqual(self.client.get(self.home).context["recommended_count"], 0)
        self.assertEqual(SearchSnapshot.objects.get().data, original)
        fit.assert_not_called()
        fetch.assert_not_called()
        schedule.assert_not_called()

    def test_saved_filters_and_dashboard_follow_latest_review(self):
        first, second, third = self.snapshot()
        pending = record_application(first, interested=True)
        other = record_application(second, interested=True)
        record_application(third, interested=False)
        review = OfferFitReview.objects.create(fingerprint="abc", review={
            "verdict": "check", "question": "Can you maintain an API?", "question_id": "abc",
        })
        LatestPostingFit.objects.create(posting_key=posting_identity(first["offer"]["url"]), review=review)
        page = self.client.get(self.home)
        self.assertEqual(page.context["question"], pending)
        self.assertEqual(page.context["saved_count"], 2)
        self.assertEqual(page.context["sent_count"], 1)
        self.assertContains(page, reverse("application_detail", args=[pending.pk]) + "#encaje")
        self.assertEqual(self.client.get(self.saved, {"filtro": "preguntas"}).context["applications"], [pending])
        self.assertEqual(self.client.get(self.saved, {"filtro": "sin-valorar"}).context["applications"], [other])
        review.review["clarification"] = {"answer": "Yes"}
        review.save()
        self.assertIsNone(self.client.get(self.home).context["question"])

    def test_save_from_cv_tab_does_not_submit_and_editor_previews_prepared_version(self):
        match = self.snapshot()[0]
        posting = posting_identity(match["offer"]["url"])
        response = self.client.post(reverse("save_interested_offer", args=[posting]), {"next": "cv"})
        application = Application.objects.get()
        detail = reverse("application_detail", args=[application.pk])
        self.assertRedirects(response, detail + "#cv", fetch_redirect_response=False)
        self.assertEqual(application.status, ApplicationStatus.INTERESTED)
        sections = dict.fromkeys(SECTION_TITLES, "") | {"cv_language": "en", "summary": "<example>"}
        application.prepared_cv_version = CVVersion.objects.create(
            posting_key=posting, fingerprint="test", offer_title=application.title, company=application.company,
            content=cv_text_content(self.profile, sections), pdf=b"",
        )
        application.save()
        editor = self.client.get(detail)
        self.assertContains(editor, "Vista previa del borrador")
        self.assertContains(editor, "&lt;example&gt;")
        self.assertEqual(editor.context["editor_labels"]["summary"], "Professional summary")
        self.assertEqual(self.client.get(self.home).context["ready_count"], 1)
        self.assertEqual(self.client.get(self.saved, {"filtro": "cv"}).context["applications"], [application])
        self.client.post(detail, {"action": "mark_applied"})
        self.assertEqual(self.client.get(self.home).context["ready_count"], 0)
        self.assertContains(self.client.get(detail), "CV enviado")

    def test_board_and_list_share_filters_and_record_history(self):
        for status in ApplicationStatus.values:
            Application.objects.create(title=status, company="Acme", original_links=[], status=status)
        columns = self.client.get(self.board).context["columns"]
        self.assertEqual([len(items) for _, items in columns], [1, 3, 2])
        self.assertEqual(self.client.get(self.home).context["interview_count"], 3)
        query = {"estado": "interviews", "vista": "lista"}
        listing = self.client.get(self.board, query)
        self.assertFalse(listing.context["board"])
        self.assertEqual(len(listing.context["applications"]), 3)
        item = Application.objects.get(status=ApplicationStatus.TECHNICAL_ASSESSMENT)
        response = self.client.post(reverse("application_detail", args=[item.pk]), {
            **query, "status": ApplicationStatus.OFFER_RECEIVED, "return_to": "application_list",
        })
        self.assertRedirects(response, reverse("application_list", query=query))
        self.assertEqual(item.status_history.first().status, ApplicationStatus.OFFER_RECEIVED)
        self.assertEqual(self.client.get(self.home).context["interview_count"], 2)

    def test_pay_order_only_uses_comparable_salary_floors(self):
        self.assertEqual(annual_minimum("25.000 – 30.000 € brutos anuales"), 25000)
        self.assertEqual(annual_minimum("Desde 32k EUR brutos anuales"), 32000)
        for ambiguous in (
            "Hasta 35k EUR brutos anuales", "2.500 € brutos mensuales", "32k EUR anuales",
            "50k USD gross per year", "21.000 € netos al año", "Presupuesto de formación de 500 € brutos anuales",
        ):
            with self.subTest(ambiguous):
                self.assertIsNone(annual_minimum(ambiguous))
