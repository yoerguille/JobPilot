from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .applications import record_application
from .automatic_fit import fit_progress, run_batch, schedule_fits
from .cv_ai import CVGenerationError
from .models import AutomaticFit, Criteria, CVProfile, JobBoard, OfferFitReview, SearchSnapshot
from .offer import Offer
from .offer_fit import get_offer_fit
from .recommendations import recommended_matches


@override_settings(OPENAI_API_KEY="test-key")
class AutomaticFitTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user("test"))
        self.profile = CVProfile.objects.create(pk=1, full_name="Candidate", skills="Python")
        JobBoard.objects.all().delete()
        JobBoard.objects.create(company="Test", source="Greenhouse", token="test")
        self.criteria = {"keywords": "Python", "location": "España", "modality": "all"}
        self.offers = [
            Offer("Junior Python Developer", company, "Madrid", "Greenhouse", f"https://example.org/{company}", "Python")
            for company in ("One", "Two", "Three")
        ]
        self.url = reverse("search")
        self.results = self.url + "?resultados=recomendadas"
        self.review = {"verdict": "check", "rationale": "Experiencia trasladable.", "fit_stars": 3,
                       "question": "¿Qué desarrollaste?"}
        for name in ("offers.automatic_fit.executor.submit", "offers.learning.enrich_learning",
                     "offers.offer_fit.request_fit_review", "offers.views.fetch_job_board"):
            mock = patch(name)
            setattr(self, name.split(".")[-1], mock.start())
            self.addCleanup(mock.stop)
        self.fetch_job_board.return_value = self.offers
        self.request_fit_review.side_effect = lambda _: self.review.copy()

    def search(self, limit=0):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(self.url, self.criteria | {"action": "search", "auto_fit_limit": limit})

    def run_jobs(self):
        worker, jobs = self.submit.call_args.args
        self.assertIs(worker, run_batch)
        with patch("offers.automatic_fit.connections.close_all"):
            worker(jobs)

    def test_limit_is_opt_in_and_checked_before_search(self):
        self.assertEqual(self.search().status_code, 302)
        self.assertEqual(Criteria.objects.get().auto_fit_limit, 0)
        self.fetch_job_board.reset_mock()
        for value in (-1, 11):
            self.assertIn("auto_fit_limit", self.search(value).context["form"].errors)
        self.client.post(self.url, self.criteria | {"action": "save", "auto_fit_limit": 2})
        self.assertEqual(Criteria.objects.get().auto_fit_limit, 2)
        self.fetch_job_board.assert_not_called()
        self.submit.assert_not_called()
        self.assertFalse(AutomaticFit.objects.exists())

    def test_search_only_queues_work_and_refresh_is_read_only(self):
        self.search(2)
        original = SearchSnapshot.objects.get().data
        self.submit.assert_called_once()
        self.assertEqual(AutomaticFit.objects.count(), 2)
        for _ in range(2):
            page = self.client.get(self.results)
            self.assertContains(page, "En cola", count=2)
            self.assertContains(page, "Sin valorar", count=1)
            self.assertEqual(page.context["progress"]["active"], 2)
        self.request_fit_review.assert_not_called()
        self.enrich_learning.assert_not_called()
        self.run_jobs()
        page = self.client.get(self.results)
        self.assertContains(page, "Pregunta pendiente", count=2)
        self.assertContains(page, "Tienes opciones", count=2)
        self.assertContains(page, "2 de 3 valoradas")
        self.assertEqual(SearchSnapshot.objects.get().data, original)
        self.assertEqual(self.request_fit_review.call_count, 2)
        self.enrich_learning.assert_not_called()
        self.assertEqual(OfferFitReview.objects.count(), 2)

    def test_failure_is_isolated_and_retry_reuses_completed_fits(self):
        self.request_fit_review.side_effect = [CVGenerationError("Error temporal"), self.review.copy()]
        self.search(2)
        self.run_jobs()
        result = self.client.get(self.results)
        self.assertContains(result, "Error temporal")
        self.assertContains(result, "Reintentar análisis")
        self.assertEqual(result.context["progress"], {"active": 0, "complete": 1, "failed": 1, "total": 3})
        matches = result.context["matches"][:2]
        self.assertEqual(schedule_fits(matches, 1), 1)
        self.assertEqual(schedule_fits(matches, 1), 0)
        self.assertEqual(get_offer_fit(self.profile, matches[1])["verdict"], "check")

    def test_profile_changes_invalidate_old_results_and_skip_obsolete_jobs(self):
        self.search(1)
        self.run_jobs()
        data = {"full_name": "Candidate", "skills": "Python", "phone": "123"}
        for section in ("experience", "projects", "education"):
            data.update({f"{section}-TOTAL_FORMS": 0, f"{section}-INITIAL_FORMS": 0})
        data["version"] = self.client.get(reverse("cv_profile")).context["version"]
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("cv_profile"), data)
        self.assertEqual(self.submit.call_count, 1)
        data["version"] = self.client.get(reverse("cv_profile")).context["version"]
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("cv_profile"), data | {"skills": "Python, SQL"})
        self.assertEqual(self.submit.call_count, 2)
        self.assertEqual(self.client.get(self.results).context["progress"]["complete"], 0)
        CVProfile.objects.filter(pk=1).update(skills="Python, Django")
        self.run_jobs()
        self.assertEqual(self.request_fit_review.call_count, 1)

    @override_settings(OPENAI_API_KEY="")
    def test_missing_key_keeps_local_recommendations(self):
        self.search(2)
        self.assertContains(self.client.get(self.results), "Sin valorar", count=3)
        self.submit.assert_not_called()

    def test_stale_tasks_can_be_reclaimed_and_submitted_offers_are_skipped(self):
        self.search(3)
        matches, _ = recommended_matches(SearchSnapshot.objects.get().data["matches"])
        self.assertEqual(schedule_fits(matches, 3), 0)
        AutomaticFit.objects.update(updated_at=timezone.now() - timedelta(hours=1))
        self.assertEqual(fit_progress(matches)["failed"], 3)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(schedule_fits(matches, 3), 3)
        record_application(matches[0])
        self.run_jobs()
        self.assertEqual(self.request_fit_review.call_count, 2)
        self.enrich_learning.assert_not_called()
