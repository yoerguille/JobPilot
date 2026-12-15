from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .applications import record_application
from .history import save_search
from .matching import find_matches, posting_identity
from .models import Criteria, CVProfile, OfferFitReview, SearchSnapshot, SeenPosting
from .offer import Offer
from .views import recommended_matches


def posting(title, description="", *, company="Example", pending=False):
    return {
        "offer": {"title": title, "company": company, "description": description,
                  "location": "Spain", "source": "Test", "url": f"https://example.org/{company}/{title}"},
        "pending": pending,
    }


class RecommendationTests(TestCase):
    def setUp(self):
        self.profile = CVProfile.objects.create(
            pk=1, full_name="Candidate", headline="Backend con Python", skills="SQL\nDocker\nGit\nElixir",
            summary="No tengo experiencia en Scala.", additional_context="Quiero aprender Ruby.",
        )
        self.profile.projects.create(
            name="Ledger", contribution="Implementé reglas de negocio y webhooks.", technologies="PostgreSQL",
        )
        self.profile.experience.create(role="Operaciones", company="Shop", description="Gestión de pedidos con ERP.")

    def test_selects_related_work_with_specific_sources_and_aliases(self):
        analyst = posting("Analista funcional junior", "Consultas SQL.")
        integration = posting("ERP developer", "Order management, Webhook and Postgres.")
        other = posting("Elixir Developer")
        selected, _ = recommended_matches([integration, other, analyst])
        self.assertEqual(selected, [analyst, integration, other])
        self.assertIn(("Análisis funcional", "Ledger"), analyst["recommendation"])
        self.assertIn(("ERP", "Shop"), integration["recommendation"])
        self.assertIn(("PostgreSQL", "Ledger"), integration["recommendation"])
        self.assertIn(("Elixir", "habilidades"), other["recommendation"])

    def test_general_tools_negations_and_incidental_words_are_not_enough(self):
        offers = [
            posting("Junior Sales", "Our engineering team uses Python and SQL."),
            posting("Junior Software Engineer", "Docker, Git, NoSQL, Pythonista"),
            posting("Ruby Developer"), posting("Scala Developer"),
            posting("Junior Sales", "Python"), posting("Python Developer", "Buscamos un/a Senior Software Engineer."),
        ]
        self.assertEqual(recommended_matches(offers)[0], [])

    def test_prioritizes_junior_work_and_confirmed_location_with_a_bounded_list(self):
        junior = posting("Junior Python Developer")
        confirmed = posting("Python Engineer")
        uncertain = posting("Python Engineer", company="Remote", pending=True)
        demanding = posting("Python Engineer", "At least 5 years of experience.", company="Experienced")
        duplicate = posting("Python-Engineer", pending=True)
        more = [posting("SQL Developer", company=f"Company{i}") for i in range(12)]
        offers = [uncertain, demanding, duplicate, confirmed, junior, *more]
        selected, _ = recommended_matches(offers)
        self.assertEqual(len(selected), 10)
        self.assertEqual(selected[:3], [junior, confirmed, uncertain])
        self.assertNotIn(duplicate, selected)
        self.assertNotIn(demanding, selected)
        self.assertEqual(len(offers), 17)

    def test_submitted_alias_is_excluded_but_pending_is_available(self):
        sent = posting("Backend Engineer")
        record_application(sent)
        grouped = posting("Back End Developer")
        grouped["links"] = [["First", grouped["offer"]["url"]], ["Other", sent["offer"]["url"]]]
        pending = posting("Python Developer")
        record_application(pending, interested=True)
        self.assertEqual(recommended_matches([grouped, pending])[0], [pending])

    def test_entry_range_and_seniority_in_the_description(self):
        junior = posting("Desarrollador Python", "Experiencia de 1-3 años en desarrollo con APIs.", pending=True)
        other = posting("Python Developer", "Python and APIs.")
        specialist = posting("Arquitecto de automatización", "Python, SQL, ERP.")
        self.profile.skills += "\nAutomatización"
        self.profile.save()
        selected, _ = recommended_matches([other, specialist, junior])
        self.assertEqual(selected, [junior, other])
        self.profile.delete()
        self.assertEqual(recommended_matches(selected), ([], False))
        self.assertNotIn("recommendation", junior)

    @patch("offers.views.fetch_job_board")
    @patch("offers.views.get_offer_fit")
    @patch("offers.cv_ai.urlopen")
    def test_filter_refreshes_from_profile_without_network_or_snapshot_writes(self, api, fit, fetch):
        self.client.force_login(get_user_model().objects.create_user("viewer"))
        criteria = Criteria.objects.create(pk=1, keywords="junior")
        offers = [
            Offer("Junior Python Developer", "A", "Madrid", "Board", "https://example.org/python"),
            Offer("Junior Ruby Developer", "B", "Madrid", "Board", "https://example.org/ruby"),
            Offer("Senior Python Developer", "C", "Madrid", "Board", "https://example.org/senior"),
        ]
        save_search(criteria, find_matches(offers, criteria), [], 1, {})
        original = SearchSnapshot.objects.get().data
        url = reverse("search") + "?resultados=recomendadas"
        result = self.client.get(url)
        self.assertContains(result, "Recomendadas para ti (1)")
        self.assertContains(result, "Python (título profesional)")
        self.assertNotContains(result, "Junior Ruby Developer")
        self.assertNotContains(result, "Senior Python Developer")
        self.assertEqual(result.context["total_count"], 2)
        self.assertEqual(len(self.client.get(reverse("search"), {"resultados": "nuevas"}).context["matches"]), 2)
        self.assertEqual(len(self.client.get(reverse("search")).context["matches"]), 2)
        self.profile.headline = "Ruby"
        self.profile.save()
        updated = self.client.get(url)
        self.assertContains(updated, "Junior Ruby Developer")
        self.assertNotContains(updated, "Junior Python Developer")
        self.profile.delete()
        empty = self.client.get(url)
        self.assertContains(empty, "Completa tu perfil")
        self.assertEqual(empty.context["matches"], [])
        self.assertEqual(SearchSnapshot.objects.get().data, original)
        self.assertEqual(SeenPosting.objects.count(), 2)
        self.assertFalse(OfferFitReview.objects.exists())
        api.assert_not_called()
        fit.assert_not_called()
        fetch.assert_not_called()
        identity = posting_identity(offers[0].url)
        fit.return_value = None
        detail = self.client.get(reverse("search_offer_fit", args=[identity]) + "?resultados=recomendadas")
        self.assertEqual(detail.context["back_url"], url)
