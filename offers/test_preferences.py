from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .applications import record_application
from .automatic_fit import task_key
from .cv_ai import candidate_evidence
from .history import save_search
from .matching import find_matches
from .models import Criteria, CVProfile, OfferFitReview, ProfileDraft, ProfilePreference, SearchSnapshot
from .offer import Offer
from .offer_fit import fit_candidate, offer_fit_payload
from .personal_fit import personal_fit
from .preference_pay import compare_pay
from .recommendations import recommended_matches


def posting(mode="unknown", place="España", description="", title="Junior Python Developer", company="Example"):
    return {
        "offer": {"title": title, "company": company, "location": place, "description": description,
                  "source": "Portal", "url": f"https://example.org/{company}"},
        "modality": mode, "pending": False,
    }


def preference(dimension, *values, importance="required", scope="all", **fields):
    return ProfilePreference(dimension=dimension, values=list(values), importance=importance, scope=scope, **fields)


class PersonalFitTests(SimpleTestCase):
    def test_scoped_locations_respect_remote_and_unknown_mode(self):
        items = [preference("location", "Sevilla", "Málaga", scope="office")]
        self.assertIsNone(personal_fit(posting("Remota", "Madrid"), items))
        self.assertEqual(personal_fit(posting("Presencial", "Madrid"), items).conflicts, 1)
        self.assertEqual(personal_fit(posting("Híbrida", "Málaga, España"), items).label, "Compatible")
        self.assertEqual(personal_fit(posting("hybrid", "España"), items).pending, 1)
        self.assertEqual(personal_fit(posting(place="Madrid"), items).pending, 1)
        self.assertEqual(personal_fit(posting("remote", "Madrid"), [preference("location", "Sevilla")]).pending, 1)

    def test_independent_assessment_explains_each_condition(self):
        items = [
            preference("role", "Backend", "Python"), preference("sector", "Sanidad"),
            preference("mode", "hybrid", "remote"), preference("travel", "frequent", importance="excluded"),
            preference("relocation", "required", importance="excluded"),
            preference("availability", "immediate"), preference("learning", "AWS", importance="preferred"),
        ]
        match = posting("Híbrida", description=(
            "Proyecto del sector sanitario. Viajes ocasionales. Traslado obligatorio. "
            "Incorporación inmediata. Formación en AWS."
        ))
        fit = personal_fit(match, items)
        self.assertEqual((fit.label, fit.conflicts, fit.pending, fit.preferred), ("Incompatible", 1, 0, 1))
        self.assertEqual(len(fit.details), 7)
        self.assertEqual(fit.details[4]["status"], "Incompatible")
        self.assertIn("Traslado obligatorio", fit.details[4]["reason"])

    def test_travel_frequency_does_not_follow_from_perks_or_duration(self):
        occasional = [preference("travel", "occasional")]
        for text in ("Ability to travel globally twice a year for company events.",
                     "Travel up to 4 times a year for internal events.", "Viajar dos veces al año."):
            result = personal_fit(posting(description=text), occasional)
            self.assertEqual(result.label, "Compatible")
            self.assertIn("«", result.details[0]["reason"])
        weeks = posting(description="Ability to travel 2 to 4 weeks for internal events.")
        self.assertEqual(personal_fit(weeks, occasional).pending, 1)
        self.assertEqual(personal_fit(weeks, [preference("travel", "none")]).conflicts, 1)
        perks = posting(description="Travel upgrades and discounted flights.")
        self.assertEqual(personal_fit(perks, [preference("travel", "none")]).pending, 1)
        self.assertEqual(personal_fit(posting(description="Start Date:  ASAP"),
                                      [preference("availability", "immediate")]).label, "Compatible")

    def test_missing_and_negated_conditions_are_not_conflicts(self):
        items = [
            preference("sector", "Banca", importance="excluded"), preference("travel", "frequent"),
            preference("role", "Java"), preference("learning", "AWS"), preference("mode", "remote"),
        ]
        match = posting(description="Python, JavaScript y AWS. No se requiere experiencia en banca.")
        fit = personal_fit(match, items)
        self.assertEqual((fit.label, fit.pending, fit.conflicts), ("Pendiente de confirmar", 5, 0))

    def test_preferred_mismatch_is_soft_and_explicit_exclusion_is_hard(self):
        match = posting("Presencial")
        self.assertEqual(personal_fit(match, [preference("mode", "remote", importance="preferred")]).label,
                         "Compatibilidad parcial")
        self.assertEqual(personal_fit(match, [preference("mode", "onsite", importance="excluded")]).label,
                         "Incompatible")
        self.assertEqual(personal_fit(posting(description="No relocation required. No travel required."),
                                      [preference("relocation", "none"), preference("travel", "none")]).label,
                         "Compatible")

    def test_benefits_and_prior_training_are_not_proof_of_sector_or_learning(self):
        items = [preference("sector", "sanidad", importance="excluded"), preference("learning", "AWS")]
        match = posting(description="Nuestra empresa ofrece seguro de salud. Requisitos: formación en AWS.")
        fit = personal_fit(match, items)
        self.assertEqual((fit.pending, fit.conflicts, fit.preferred), (2, 0, 0))
        match = posting(description="Sector sanitario. Ofrecemos cursos de AWS.")
        self.assertEqual(personal_fit(match, items).conflicts, 1)
        self.assertEqual(personal_fit(match, items).pending, 0)

    def test_salary_ranges_and_incomplete_terms(self):
        item = preference("pay", currency="EUR", basis="gross", period="year", minimum=Decimal("22000"))
        for description, expected in (
            ("Salario entre 18.000 y 21.000 € brutos anuales", False),
            ("Salario: 22.000€ brutos al año", True), ("Hasta 21k EUR brutos anuales", False),
            ("EUR 25,000 to 30,000 gross per year", True), ("Desde 21.000 € brutos anuales", None),
            ("20k-25k € brutos anuales", None), ("20.000 EUR netos anuales", None),
            ("2000 € brutos mensuales", None), ("25.000 USD brutos anuales", None),
            ("20.000 € anuales", None), ("21000 brutos al año", None), ("Salario a convenir", None),
            ("Presupuesto de formación de 500 € brutos anuales", None),
            ("Junior 1-2 años de experiencia, 22 días de vacaciones", None),
        ):
            with self.subTest(description=description):
                self.assertIs(compare_pay(item, description)[0], expected)
        item.maximum = Decimal("26000")
        self.assertIs(compare_pay(item, "Desde 25.000 € brutos anuales")[0], None)
        self.assertIs(compare_pay(item, "27.000 € brutos anuales")[0], False)
        item.minimum = None
        self.assertIs(compare_pay(item, "Hasta 25.000 € brutos anuales")[0], True)


class PreferenceTests(TestCase):
    def setUp(self):
        self.editor = get_user_model().objects.create_user("editor")
        self.client.force_login(self.editor)
        self.profile = CVProfile.objects.create(pk=1, full_name="Ana", skills="Python")
        self.url = reverse("preferences")

    def submit(self, kind="mode", *, pk=None, **data):
        url = reverse("edit_preference", args=[pk]) if pk else self.url + "?tipo=" + kind
        version = self.client.get(url).context["version"]
        return self.client.post(url, {
            "action": "confirm", "importance": "required", "values": ["remote", "hybrid"],
            "scope": "all", "version": version, **data,
        })

    def test_profile_navigation_keeps_unfinished_work_private(self):
        url = reverse("cv_profile")
        page = self.client.get(url)
        self.assertContains(page, "Definir preferencias")
        self.assertRedirects(self.client.post(url, {"version": page.context["version"], "action": "preferences",
                                                    "headline": "Pendiente"}), self.url)
        self.assertEqual(ProfileDraft.objects.get().sections["professional"]["headline"], "Pendiente")
        self.assertFalse(ProfilePreference.objects.exists())
        self.assertRedirects(self.submit(), self.url)
        self.assertContains(self.client.get(self.url), "Remota o Híbrida")
        self.assertEqual(self.profile.preferences.get().scope, "all")
        self.assertEqual(ProfileDraft.objects.get().sections["professional"]["headline"], "Pendiente")

    def test_editor_ownership_stale_edit_delete_and_profile_isolation(self):
        self.submit("location", values="Sevilla, Málaga, málaga", scope="office")
        item = self.profile.preferences.get()
        self.assertEqual(item.values, ["Sevilla", "málaga"])
        edit = reverse("edit_preference", args=[item.pk])
        old = self.client.get(edit).context["version"]
        self.assertRedirects(self.submit(pk=item.pk, values="Sevilla", scope="office"), self.url)
        self.assertEqual(self.client.post(edit, {"version": old, "action": "remove"}).status_code, 409)
        self.client.force_login(get_user_model().objects.create_user("other"))
        self.assertEqual(self.client.get(edit).status_code, 404)
        self.assertEqual(self.client.post(edit, {"action": "remove"}).status_code, 404)
        self.client.force_login(self.editor)
        self.assertRedirects(self.submit(pk=item.pk, action="remove"), self.url)
        self.assertFalse(self.profile.preferences.exists())
        self.submit()
        self.profile.delete()
        self.assertFalse(ProfilePreference.objects.exists())
        self.assertRedirects(self.client.get(self.url), reverse("cv_profile"))

    def test_pay_form_validation_and_persistence(self):
        valid = dict(currency="EUR", basis="gross", period="year", minimum="22000")
        for changed in ({"maximum": "15000"}, {"minimum": ""}, {"period": ""}, {"currency": "XX"},
                        {"basis": ""}, {"minimum": "-1"}, {"minimum": "1000000000"}):
            result = self.submit("pay", **(valid | changed))
            self.assertTrue(result.context["form"].errors)
            self.assertFalse(ProfilePreference.objects.exists())
        self.assertRedirects(self.submit("pay", **valid), self.url)
        item = ProfilePreference.objects.get()
        self.assertEqual((item.minimum, item.maximum, item.currency, item.values), (22000, None, "EUR", []))
        self.assertContains(self.client.get(self.url), "EUR")
        self.assertRedirects(self.submit(pk=item.pk, **valid, maximum="28000"), self.url)
        self.assertEqual(ProfilePreference.objects.get().maximum, 28000)

    def test_invalid_options_duplicates_and_contradictions_are_rejected(self):
        self.assertEqual(self.client.get(self.url, {"tipo": "bogus"}).status_code, 404)
        self.assertTrue(self.submit("role", values=", ,").context["form"].errors)
        self.assertTrue(self.submit("travel", values=["remote"]).context["form"].errors)
        self.submit()
        self.assertTrue(self.submit(values=["onsite"]).context["form"].errors)
        self.assertTrue(self.submit(importance="excluded", values=["remote"]).context["form"].errors)
        self.assertEqual(ProfilePreference.objects.count(), 1)

    def test_only_eligible_professional_matches_can_be_promoted(self):
        results = [posting(mode, company=mode) for mode in ("unknown", "hybrid", "remote", "onsite")]
        results.append(posting("remote", title="Auxiliar", company="Office"))
        self.submit(values=["onsite"], importance="excluded")
        self.submit(values=["remote"], importance="preferred")
        ranked, _ = recommended_matches(results)
        self.assertEqual([r["offer"]["company"] for r in ranked], ["remote", "unknown", "hybrid"])
        self.assertEqual(results[3]["personal_fit"].label, "Incompatible")
        self.assertEqual(len(results), 5)

    @patch("offers.offer_fit.request_cv_response")
    def test_preferences_do_not_change_evidence_cache_or_history(self, ai):
        match = posting("onsite", "Madrid")
        app = record_application(match, interested=True)
        fingerprint, payload = offer_fit_payload(self.profile, match)
        key = task_key(fit_candidate(self.profile), match)
        review = OfferFitReview.objects.create(fingerprint=fingerprint, review={"verdict": "check"})
        self.submit("location", values="Sevilla")
        self.submit("learning", values="PrivateInterest")
        recommended_matches([match])
        self.assertEqual(offer_fit_payload(self.profile, match), (fingerprint, payload))
        self.assertEqual(task_key(fit_candidate(self.profile), match), key)
        self.assertEqual(candidate_evidence(self.profile, for_cv=True), {"skills": "Python"})
        self.assertEqual(OfferFitReview.objects.get().review, review.review)
        for route, args in (("pending_applications", []), ("application_detail", [app.pk]),
                            ("application_offer_fit", [app.pk])):
            page = self.client.get(reverse(route, args=args))
            self.assertContains(page, "Encaje personal")
            self.assertContains(page, "Incompatible")
            self.assertContains(page, "Ubicación anunciada · Madrid")
        ai.assert_not_called()

    def test_search_recomputes_preferences_without_modifying_snapshot(self):
        criteria = Criteria.objects.create(pk=1, keywords="Python")
        offers = [Offer("Junior Python Developer", mode, "Madrid", "Board", f"https://example.org/{mode}",
                        modality=mode) for mode in ("remote", "onsite")]
        save_search(criteria, find_matches(offers, criteria), [], 1, {})
        original = SearchSnapshot.objects.get().data
        self.submit(values=["remote"])
        url = reverse("search")
        page = self.client.get(url)
        self.assertContains(page, "Incompatible")
        self.assertContains(page, "Recomendadas para ti (1)")
        self.assertEqual(len(page.context["matches"]), 2)
        self.submit(pk=ProfilePreference.objects.get().pk, action="remove")
        page = self.client.get(url)
        self.assertNotContains(page, "Encaje personal")
        self.assertContains(page, "Recomendadas para ti (2)")
        self.assertEqual(SearchSnapshot.objects.get().data, original)
