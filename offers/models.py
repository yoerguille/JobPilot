import hashlib
import json
import re
import unicodedata

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.db import models
from django.db.models.signals import m2m_changed
from django.dispatch import receiver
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


class InterviewPractice(models.Model):
    class Mode(models.TextChoices):
        GENERAL = "general", "General"
        TECHNICAL = "tecnica", "Técnica"

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    application = models.ForeignKey(Application, on_delete=models.CASCADE)
    mode = models.CharField(max_length=12, choices=Mode)
    questions = models.JSONField()
    revision = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "application", "mode"], name="unique_practice_per_mode"),
        ]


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


class ProfilePreference(models.Model):
    class Dimension(models.TextChoices):
        ROLE = "role", "Puestos"
        SECTOR = "sector", "Sectores"
        LOCATION = "location", "Ubicación"
        MODE = "mode", "Modalidad"
        PAY = "pay", "Salario"
        TRAVEL = "travel", "Viajes"
        RELOCATION = "relocation", "Traslado"
        AVAILABILITY = "availability", "Incorporación"
        LEARNING = "learning", "Aprendizaje"

    class Importance(models.TextChoices):
        REQUIRED = "required", "Indispensable"
        PREFERRED = "preferred", "Preferible"
        EXCLUDED = "excluded", "Excluyente"

    class Scope(models.TextChoices):
        ALL = "all", "Todas las ofertas"
        OFFICE = "office", "Presenciales e híbridas"
        ONSITE = "onsite", "Solo presenciales"
        HYBRID = "hybrid", "Solo híbridas"
        REMOTE = "remote", "Solo en remoto"

    class Basis(models.TextChoices):
        GROSS = "gross", "Bruto"
        NET = "net", "Neto"

    class Period(models.TextChoices):
        YEAR = "year", "Anual"
        MONTH = "month", "Mensual"
        HOUR = "hour", "Por hora"

    profile = models.ForeignKey(CVProfile, related_name="preferences", on_delete=models.CASCADE)
    creator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    dimension = models.CharField(max_length=16, choices=Dimension)
    importance = models.CharField(max_length=12, choices=Importance)
    scope = models.CharField(max_length=8, choices=Scope, default=Scope.ALL)
    values = models.JSONField(default=list, blank=True)
    minimum = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    maximum = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    currency = models.CharField(max_length=3, blank=True)
    basis = models.CharField(max_length=5, choices=Basis, blank=True)
    period = models.CharField(max_length=5, choices=Period, blank=True)
    confirmed_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(fields=["profile", "dimension", "scope", "importance"],
                                    name="one_preference_per_priority"),
            models.CheckConstraint(
                condition=models.Q(minimum__lte=models.F("maximum")) | models.Q(minimum=None) | models.Q(maximum=None),
                name="ordered_preference_range",
            ),
        ]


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
    repository_url = models.URLField(blank=True, max_length=250)
    revision = models.CharField(max_length=40, blank=True)
    scope = models.CharField(max_length=300, blank=True)
    files_reviewed = models.PositiveSmallIntegerField(default=0)
    partial = models.BooleanField(default=False)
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
    evidence = models.ForeignKey("Evidence", null=True, blank=True, on_delete=models.SET_NULL)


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


def competency_key(name):
    value = unicodedata.normalize("NFKD", " ".join(name.casefold().split()))
    return "".join(char for char in value if not unicodedata.combining(char))


class Competency(models.Model):
    class Kind(models.TextChoices):
        TECHNOLOGY = "technology", "Tecnología o herramienta"
        ACTIVITY = "activity", "Actividad"
        DOMAIN = "domain", "Sector o ámbito"
        METHOD = "method", "Metodología"

    name = models.CharField(max_length=100)
    normalized_name = models.CharField(max_length=200, editable=False)
    kind = models.CharField(max_length=16, choices=Kind)
    aliases = models.JSONField(default=list, blank=True)
    parent = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["kind", "normalized_name"], name="unique_typed_competency"),
        ]

    def save(self, *args, **kwargs):
        self.name = " ".join(self.name.split())
        self.normalized_name = competency_key(self.name)
        super().save(*args, **kwargs)


class ProfileCompetency(models.Model):
    """Scope, autonomy and confidence vary by example. Keep them on the through rows."""

    profile = models.ForeignKey(CVProfile, on_delete=models.CASCADE, related_name="competencies")
    competency = models.ForeignKey(Competency, on_delete=models.PROTECT)
    evidence = models.ManyToManyField("Evidence", through="CompetencyEvidence", related_name="competencies")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["profile", "competency"], name="unique_profile_competency"),
        ]


def validate_partial_date(value):
    if not re.fullmatch(r"[1-9][0-9]{3}(?:-(?:0[1-9]|1[0-2]))?", value):
        raise ValidationError("Usa el año o el año y el mes, por ejemplo 2024 o 2024-06.")
    if value > timezone.localdate().strftime("%Y-%m"):
        raise ValidationError("La fecha no puede estar en el futuro.")


def after_period(start, end):
    """Only reject contradictions at the precision both dates actually share."""
    precision = min(len(start), len(end))
    return start[:precision] > end[:precision]


class Evidence(models.Model):
    class Visibility(models.TextChoices):
        ASSESSMENT = "assessment", "Solo para valorar el encaje"
        CV = "cv", "También para adaptar el CV"

    profile = models.ForeignKey(CVProfile, on_delete=models.CASCADE, related_name="examples")
    experience = models.ForeignKey(CVExperience, null=True, blank=True, on_delete=models.SET_NULL)
    project = models.ForeignKey(CVProject, null=True, blank=True, on_delete=models.SET_NULL)
    education = models.ForeignKey(CVEducation, null=True, blank=True, on_delete=models.SET_NULL)
    source_digest = models.CharField(max_length=64, blank=True, editable=False)
    source_label = models.CharField(max_length=500, editable=False)
    action = models.CharField("¿Qué hiciste tú?", max_length=800)
    contribution = models.CharField("Tu parte en el trabajo de equipo", max_length=600, blank=True)
    outcome = models.CharField("¿Qué resultado obtuviste?", max_length=500, blank=True)
    period = models.CharField("Periodo en tus palabras", max_length=100, blank=True)
    started = models.CharField("Desde", max_length=7, blank=True, validators=[validate_partial_date])
    ended = models.CharField("Hasta", max_length=7, blank=True, validators=[validate_partial_date])
    ongoing = models.BooleanField("Sigo haciendo esta tarea", default=False)
    visibility = models.CharField("Uso permitido", max_length=16, choices=Visibility, default=Visibility.ASSESSMENT)
    confirmed = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(project=None, education=None) | models.Q(experience=None, education=None)
                           | models.Q(experience=None, project=None)),
                name="at_most_one_example_source",
            ),
        ]

    @property
    def source(self):
        return self.experience or self.project or self.education

    def current_digest(self):
        if not self.source:
            return ""
        fields = {field.name: field.value_from_object(self.source) for field in self.source._meta.fields}
        return hashlib.sha256(json.dumps([self.source._meta.label, fields], sort_keys=True).encode()).hexdigest()

    @property
    def active(self):
        if self.source and self.source.profile_id != self.profile_id:
            return False
        return self.confirmed and self.current_digest() == self.source_digest

    def clean(self):
        if self.source and self.source.profile_id != self.profile_id:
            raise ValidationError("El origen no pertenece a este perfil.")
        if self.ongoing and self.ended:
            raise ValidationError({"ended": "Deja la fecha final vacía si sigues haciendo esta tarea."})
        if after_period(self.started, self.ended):
            raise ValidationError({"ended": "El final debe ser posterior o igual al inicio."})

    def save(self, *args, **kwargs):
        self.full_clean()
        if self.confirmed:
            self.source_digest = self.current_digest()
            self.source_label = example_source_label(self.source)
        super().save(*args, **kwargs)


def example_source_label(row):
    if isinstance(row, CVExperience):
        return f"Empleo · {row.role} en {row.company}"
    if isinstance(row, CVProject):
        return f"Proyecto · {row.name}"
    if isinstance(row, CVEducation):
        return f"Formación · {row.qualification} en {row.institution}"
    return "Ejemplo personal"


class CompetencyEvidence(models.Model):
    class Practice(models.TextChoices):
        STUDY = "study", "Estudio o ejercicios"
        ASSISTED = "assisted", "Práctica con ayuda"
        INDEPENDENT = "independent", "Trabajo autónomo"
        OWNERSHIP = "ownership", "Responsabilidad operativa"

    class Confidence(models.TextChoices):
        RECALL = "recall", "Lo recuerdo de forma aproximada"
        SPECIFIC = "specific", "Puedo explicar los detalles"
        DOCUMENTED = "documented", "Tengo un ejemplo que puedo enseñar"

    profile_competency = models.ForeignKey(ProfileCompetency, on_delete=models.CASCADE, related_name="links")
    evidence = models.ForeignKey(Evidence, on_delete=models.CASCADE, related_name="links")
    practice = models.CharField(max_length=16, choices=Practice)
    task = models.CharField(max_length=400, blank=True)
    limits = models.CharField(max_length=400, blank=True)
    confidence = models.CharField(max_length=16, choices=Confidence, blank=True)
    last_used = models.CharField(max_length=7, blank=True, validators=[validate_partial_date])

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["profile_competency", "evidence"], name="unique_competency_example"),
        ]

    def clean(self):
        if not self.profile_competency_id or not self.evidence_id:
            return
        if self.profile_competency.profile_id != self.evidence.profile_id:
            raise ValidationError("La competencia y el ejemplo deben pertenecer al mismo perfil.")
        if after_period(self.evidence.started, self.last_used) or after_period(self.last_used, self.evidence.ended):
            raise ValidationError({"last_used": "El último uso debe estar dentro del periodo del ejemplo."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)


@receiver(m2m_changed, sender=CompetencyEvidence)
def validate_example_ownership(sender, instance, action, model, pk_set, **kwargs):
    # RelatedManager.add() uses bulk_create and bypasses the through model's save().
    if action == "pre_add" and model.objects.filter(pk__in=pk_set).exclude(profile_id=instance.profile_id).exists():
        raise ValidationError("La competencia y el ejemplo deben pertenecer al mismo perfil.")


class ProfileQuestion(models.Model):
    class State(models.TextChoices):
        OPEN = "open"
        ANSWERED = "answered"
        SKIPPED = "skipped"
        OBSOLETE = "obsolete"

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    profile = models.ForeignKey(CVProfile, null=True, on_delete=models.CASCADE)
    fact = models.CharField(max_length=180)
    section = models.CharField(max_length=32)
    target = models.CharField(max_length=100)
    origin = models.CharField(max_length=48, blank=True)
    kind = models.CharField(max_length=16, blank=True, choices=Competency.Kind)
    question = models.TextField()
    trigger = models.TextField()
    posting_keys = models.JSONField(default=list)
    priority = models.PositiveIntegerField()
    state = models.CharField(max_length=12, choices=State, default=State.OPEN)
    snooze_until = models.DateTimeField(null=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "fact"], name="unique_interview_fact_per_editor"),
        ]
        ordering = ["-priority", "fact"]


class InterviewAnswer(models.Model):
    question = models.OneToOneField(ProfileQuestion, related_name="answer", on_delete=models.CASCADE)
    text = models.TextField()
    updated_at = models.DateTimeField(auto_now=True)
    proposal = models.OneToOneField(ProfileProposal, null=True, on_delete=models.SET_NULL)
    evidence = models.OneToOneField(Evidence, null=True, on_delete=models.SET_NULL)


class ClarificationProposal(models.Model):
    class Use(models.TextChoices):
        UNKNOWN = "unknown", "Aún no lo sé · guardar solo como propuesta"
        ABSENCE = "absence", "No tengo esta experiencia · solo encaje"
        ASSESSMENT = "assessment", "Tengo esta experiencia · solo encaje"
        CV = "cv", "Tengo esta experiencia · encaje y adaptación del CV"

    profile = models.ForeignKey(CVProfile, on_delete=models.CASCADE, related_name="clarifications")
    creator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    review = models.ForeignKey(OfferFitReview, on_delete=models.CASCADE)
    posting_key = models.CharField(max_length=64)
    origin = models.TextField()
    topic = models.CharField("Tema", max_length=120)
    statement = models.TextField("Información que quieres reutilizar", max_length=2000)
    use = models.CharField("Uso permitido", max_length=16, choices=Use, default=Use.UNKNOWN)
    confirmed = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["profile", "creator", "posting_key"], name="one_editor_clarification"),
            models.UniqueConstraint(fields=["profile", "posting_key"], condition=models.Q(confirmed=True),
                                    name="one_confirmed_clarification"),
            models.CheckConstraint(condition=models.Q(confirmed=False) | models.Q(use__in=["absence", "assessment", "cv"]),
                                   name="confirmed_clarification_has_scope"),
        ]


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
