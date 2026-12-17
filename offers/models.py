from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.db import models
from django.utils import timezone


class JobBoard(models.Model):
    class Source(models.TextChoices):
        GREENHOUSE = "Greenhouse"
        LEVER = "Lever"
        ASHBY = "Ashby"
        JOBICY = "Jobicy"
        REMOTIVE = "Remotive"
        TECNOEMPLEO = "Tecnoempleo"

    PORTALS = {Source.JOBICY, Source.REMOTIVE, Source.TECNOEMPLEO}

    company = models.CharField("Empresa o cobertura", max_length=150)
    source = models.CharField("Fuente", max_length=20, choices=Source.choices)
    token = models.SlugField(
        "Identificador de la bolsa", max_length=150,
        help_text="Usa public para Jobicy, Remotive y Tecnoempleo. Para una empresa, usa el identificador de su bolsa pública.",
    )
    region = models.CharField(
        "Servidor de Lever", max_length=6, choices=[("global", "Global"), ("eu", "Europa")],
        default="global", help_text="Elige Europa solo para bolsas de jobs.eu.lever.co.",
    )
    enabled = models.BooleanField("Activa", default=True)

    class Meta:
        ordering = ["source", "company"]
        verbose_name = "bolsa de empleo"
        verbose_name_plural = "bolsas de empleo"
        constraints = [
            models.UniqueConstraint(fields=["source", "token", "region"], name="unique_source_board"),
        ]

    def clean(self):
        if self.source in self.PORTALS and self.token != "public":
            raise ValidationError({"token": "El identificador de este portal es public."})
        if self.source != self.Source.LEVER and self.region == "eu":
            raise ValidationError({"region": "El servidor europeo solo se aplica a Lever."})

    def __str__(self):
        return f"{self.company} · {self.source}"


class Criteria(models.Model):
    auto_fit_limit = models.PositiveSmallIntegerField(default=0, validators=[MaxValueValidator(10)])
    keywords = models.CharField(max_length=250, default="backend, junior, Python, API, integraciones")
    location = models.CharField(max_length=100, default="España")
    modality = models.CharField(max_length=12, default="all", choices=[
        ("all", "Todas"),
        ("remote", "Remota"),
        ("hybrid", "Híbrida"),
        ("onsite", "Presencial"),
    ])


class SeenPosting(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    first_seen_at = models.DateTimeField()
    first_search = models.UUIDField()


class SearchSnapshot(models.Model):
    data = models.JSONField()


class OfferFitReview(models.Model):
    fingerprint = models.CharField(max_length=64, primary_key=True)
    review = models.JSONField()


class AutomaticFit(models.Model):
    """Track local work without copying candidate data or the shared assessment."""

    key = models.CharField(max_length=64, primary_key=True)
    state = models.CharField(max_length=16)
    updated_at = models.DateTimeField(default=timezone.now)
    error = models.TextField(blank=True)


class LatestPostingFit(models.Model):
    posting_key = models.CharField(max_length=64, primary_key=True)
    review = models.ForeignKey(OfferFitReview, on_delete=models.CASCADE)
    updated_at = models.DateTimeField(auto_now=True)


class OfferExchange(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    posting_key = models.CharField(max_length=64)
    question = models.TextField()
    answer = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["user", "posting_key", "id"], name="offer_chat_history")]


class ApplicationStatus(models.TextChoices):
    INTERESTED = "interested", "Pendiente de aplicar"
    APPLIED = "applied", "Aplicada · Pendiente de respuesta"
    INTERVIEW = "interview", "Entrevista"
    TECHNICAL_INTERVIEW = "technical_interview", "Entrevista técnica"
    TECHNICAL_ASSESSMENT = "technical_assessment", "Prueba técnica"
    OFFER_RECEIVED = "offer_received", "Oferta recibida"
    REJECTED = "rejected", "Descartada"

    @classmethod
    def submitted_choices(cls):
        return [(value, label) for value, label in cls.choices if value != cls.INTERESTED]


class Application(models.Model):
    title = models.TextField()
    company = models.TextField()
    location = models.TextField(blank=True)
    original_links = models.JSONField()
    offer_snapshot = models.JSONField(default=dict, blank=True)
    fit_review = models.JSONField(default=dict, blank=True)
    applied_at = models.DateTimeField(default=timezone.now, null=True, blank=True)
    status = models.CharField(
        max_length=24, choices=ApplicationStatus.choices, default=ApplicationStatus.APPLIED,
    )
    sent_cv_version = models.ForeignKey("CVVersion", on_delete=models.PROTECT, null=True, blank=True)
    prepared_cv_version = models.ForeignKey(
        "CVVersion", on_delete=models.PROTECT, null=True, blank=True, related_name="+",
    )


class ApplicationPosting(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    application = models.ForeignKey(Application, on_delete=models.CASCADE, related_name="posting_keys")


class ApplicationStatusEvent(models.Model):
    application = models.ForeignKey(Application, on_delete=models.CASCADE, related_name="status_history")
    status = models.CharField(max_length=24, choices=ApplicationStatus.choices)
    occurred_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["occurred_at", "pk"]


class CVProfile(models.Model):
    full_name = models.CharField(max_length=150)
    headline = models.CharField(max_length=150, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=50, blank=True)
    location = models.CharField(max_length=150, blank=True)
    portfolio_url = models.URLField(blank=True)
    linkedin_url = models.URLField(blank=True)
    github_url = models.URLField(blank=True)
    summary = models.TextField(blank=True)
    skills = models.TextField(blank=True)
    languages = models.TextField(blank=True)
    additional_context = models.TextField(blank=True)


class ProfileDraft(models.Model):
    """Unconfirmed edits to the local profile, isolated by signed-in editor."""

    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    baseline = models.CharField(max_length=64)
    sections = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)


class ProfileSource(models.Model):
    """Private import history. The uploaded file and full text are transient."""

    creator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    profile = models.ForeignKey(CVProfile, null=True, on_delete=models.CASCADE)
    kind = models.CharField(max_length=32, default="cv")
    digest = models.CharField(max_length=64)
    used_ai = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["creator", "kind", "digest"], name="unique_profile_source_content"),
        ]


class ProfileProposal(models.Model):
    class State(models.TextChoices):
        PENDING = "pending"
        ACCEPTED = "accepted"
        REJECTED = "rejected"
        SUPERSEDED = "superseded"

    source = models.ForeignKey(ProfileSource, related_name="proposals", on_delete=models.CASCADE)
    section = models.CharField(max_length=32)
    target_id = models.PositiveBigIntegerField(null=True)
    fields = models.JSONField()
    excerpt = models.TextField()
    baseline = models.CharField(max_length=64)
    state = models.CharField(max_length=12, choices=State, default=State.PENDING)
    decided_at = models.DateTimeField(null=True)
    accepted_fields = models.JSONField(default=dict)


class CVExperience(models.Model):
    profile = models.ForeignKey(CVProfile, on_delete=models.CASCADE, related_name="experience")
    role = models.CharField(max_length=150)
    company = models.CharField(max_length=150)
    period = models.CharField(max_length=100, blank=True)
    description = models.TextField(blank=True)


class CVProject(models.Model):
    profile = models.ForeignKey(CVProfile, on_delete=models.CASCADE, related_name="projects")
    name = models.CharField(max_length=150)
    url = models.URLField(blank=True)
    description = models.TextField(blank=True)
    period = models.CharField(max_length=100, blank=True)
    contribution = models.TextField(blank=True)
    technologies = models.TextField(blank=True)


class CVEducation(models.Model):
    profile = models.ForeignKey(CVProfile, on_delete=models.CASCADE, related_name="education")
    qualification = models.CharField(max_length=150)
    institution = models.CharField(max_length=150)
    period = models.CharField(max_length=100, blank=True)
    description = models.TextField(blank=True)


class CVOfferDraft(models.Model):
    posting_key = models.CharField(max_length=64, primary_key=True)
    offer_title = models.TextField()
    company = models.TextField()
    content = models.JSONField()


class CVVersion(models.Model):
    posting_key = models.CharField(max_length=64)
    fingerprint = models.CharField(max_length=64)
    offer_title = models.TextField()
    company = models.TextField()
    content = models.JSONField()
    pdf = models.BinaryField(editable=False)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["posting_key", "fingerprint"], name="unique_cv_version_content"),
        ]


class TechnologyNote(models.Model):
    name = models.CharField("Tecnología", max_length=100, unique=True, db_collation="nocase")
    first_offer = models.CharField("Primera oferta", max_length=250, blank=True)
    tasks = models.TextField("Contexto y tareas", blank=True)
    source = models.URLField("Fuente", blank=True)
    published = models.BooleanField("Publicada", default=False)

    class Meta:
        ordering = ["published", "name"]
        verbose_name = "ficha tecnológica"
        verbose_name_plural = "fichas tecnológicas"

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if self.published and not (self.tasks.strip() and self.source):
            from django.core.exceptions import ValidationError

            raise ValidationError("Añade el contexto y una fuente antes de publicar.")


class TechnicalAnswer(models.Model):
    """Reusable documentation answers independent of profiles and job postings."""

    fingerprint = models.CharField(max_length=64, primary_key=True)
    question = models.TextField()
    answer = models.TextField()
    source = models.URLField(max_length=2048)
    updated_at = models.DateTimeField(auto_now=True)


class TechnologyTask(models.Model):
    technology = models.CharField("Tecnología o práctica", max_length=100)
    aliases = models.CharField("Alias", max_length=250, blank=True, help_text="Separados por comas.")
    task = models.CharField("Tarea", max_length=250)
    ecosystem = models.CharField("Ecosistema", max_length=150)
    difficulty = models.CharField("Dificultad base", max_length=10, choices=[
        ("easy", "Fácil"), ("medium", "Media"), ("hard", "Difícil"),
    ])
    prerequisites = models.TextField("Conocimientos previos")
    transferable_experience = models.TextField(
        "Experiencia transferible",
        help_text="Indica qué tareas previas ayudarían y qué límites tiene esa transferencia.",
    )
    rationale = models.TextField(
        "Justificación de la dificultad",
        help_text="Estimación editorial revisable para alcanzar autonomía en esta tarea.",
    )
    source = models.URLField("Referencia de la tarea", blank=True)
    enabled = models.BooleanField("Usar en las valoraciones", default=False)
    updated_at = models.DateTimeField("Última revisión", auto_now=True)

    class Meta:
        ordering = ["technology", "task"]
        verbose_name = "ficha de aprendizaje"
        verbose_name_plural = "fichas de aprendizaje"
        constraints = [
            models.UniqueConstraint(fields=["technology", "task"], name="unique_technology_task"),
        ]

    def __str__(self):
        return f"{self.technology} · {self.task}"


class LearningResearch(models.Model):
    fingerprint = models.CharField(max_length=64, primary_key=True)
    title = models.CharField("Oferta", max_length=250)
    status = models.CharField("Estado", max_length=12, default="pending", choices=[
        ("pending", "Pendiente"), ("running", "Consultando"),
        ("partial", "Parcial"),
        ("complete", "Completada"), ("failed", "Pendiente de reintento"),
    ])
    retry_at = models.DateTimeField("Próximo intento", default=timezone.now)
    updated_at = models.DateTimeField("Última actualización", default=timezone.now)
    missing = models.JSONField("Información pendiente", default=list)
    has_rejected_cards = models.BooleanField("Hay fichas rechazadas", default=False)
    error = models.TextField("Incidencia", blank=True)

    class Meta:
        verbose_name = "consulta de aprendizaje"
        verbose_name_plural = "consultas de aprendizaje"
