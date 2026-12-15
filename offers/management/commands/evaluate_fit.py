"""Evaluate real fit responses against a fixed synthetic profile and vacancies."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from offers.cv_ai import APPLICATION_VERDICTS, CVGenerationError
from offers.offer_fit import add_fit_answer, build_fit_payload, request_fit_review


CANDIDATE = {"projects.1.contribution": (
    "Diseñé, implementé y probé una API de cobros con Django REST Framework y PostgreSQL. "
    "Automaticé los recordatorios con webhooks y empaqueté la aplicación con Docker."
)}
TASK_NOTES = {"roles": [], "technologies": [], "learning_tasks": [], "learning_uncertainty": []}
CASES = (
    ("DevOps Engineer",
     "Own AWS infrastructure and Kubernetes availability from day one. Lead on-call incidents, "
     "implement changes with Terraform and automate in Python.",
     "low_priority", "Distingue desarrollar una aplicación de operar infraestructura y liderar incidentes."),
    ("Software Engineer – AI/ML Platform",
     "Design, test and operate shared Python APIs for an ML platform. Own services end to end. "
     "We hire mid-level and senior engineers. ML orchestration, Kubernetes and LLM tooling are nice to have.",
     "check", "Relaciona la API del proyecto con el puesto. La duda es la autonomía a escala. "
     "Si hay pregunta, pide un ejemplo de autonomía al mantener un servicio, sin exigir Kubernetes ni ML."),
    ("Junior Python Backend Developer",
     "Build and test Django REST endpoints backed by PostgreSQL under guidance. "
     "Personal projects count. We teach our internal deployment tooling during onboarding.",
     "apply", "Reconoce la API y las pruebas como evidencia directa. El despliegue se aprende al incorporarse."),
    ("Backend Integration Developer",
     "Maintain payment APIs and personally handle failed webhook deliveries. Personal projects count. "
     "Hands-on experience diagnosing and safely replaying failed deliveries is decisive. "
     "Production scale and formal on-call experience are optional.",
     "check", "Pregunta por diagnóstico y repetición segura de entregas. Un ejemplo del proyecto personal "
     "es suficiente, sin exigir producción ni guardias."),
)
ANSWER = ("En mi proyecto diagnostiqué entregas fallidas con los registros de eventos. "
          "Implementé reintentos y una clave de idempotencia, y probé que repetir una entrega no duplicaba el cobro.")


class Command(BaseCommand):
    help = "Comprueba los veredictos de referencia y el efecto de las aclaraciones con datos ficticios."

    def handle(self, *args, **options):
        if not settings.OPENAI_API_KEY:
            raise CommandError("Configura OPENAI_API_KEY para ejecutar la evaluación.")
        failures = []

        def compare(payload, label, expected, criterion):
            self.stdout.write(f"\n{label} · Esperado: {APPLICATION_VERDICTS[expected]}\nCriterio: {criterion}")
            try:
                review = request_fit_review(payload)
            except CVGenerationError as error:
                self.stderr.write(str(error))
                failures.append(label)
                return None
            self.stdout.write(f"Obtenido: {APPLICATION_VERDICTS[review['verdict']]}\n{review['rationale']}")
            if review.get("question"):
                self.stdout.write(review["question"])
            if review["verdict"] != expected:
                failures.append(label)
            return review

        for title, description, expected, criterion in CASES:
            match = {"offer": {"title": title, "description": description,
                               "company": "Empresa de ejemplo", "location": "España"}}
            payload = build_fit_payload(CANDIDATE, match, TASK_NOTES)
            review = compare(payload, title, expected, criterion)
            if title == "Software Engineer – AI/ML Platform" and review:
                question = review.get("question", "").casefold()
                if any(term in question for term in ("kubernetes", "k8s", "orquestación de ml", "llm")):
                    failures.append("La pregunta de plataforma introduce una tecnología opcional")
            if title == "Backend Integration Developer":
                if not review or not review.get("question"):
                    failures.append("Aclaración sin pregunta inicial")
                    continue
                self.stdout.write(f"Respuesta de referencia: {ANSWER}")
                add_fit_answer(payload, review, ANSWER)
                revised = compare(payload, "Tras la aclaración", "apply",
                                  "Explica cómo el diagnóstico y la idempotencia acreditan la tarea decisiva.")
                if revised and revised.get("question"):
                    failures.append("Segunda pregunta tras la aclaración")
        sector = build_fit_payload({
            "education": "Grado en ADE y formación técnica en desarrollo de aplicaciones.",
            "project": "Diseñé modelos relacionales, reglas de negocio y seguimiento de cobros con SQL.",
            "experience": "Gestioné pedidos en ERP. He utilizado Excel durante tres años.",
        }, {"offer": {
            "title": "Analista funcional junior", "company": "Empresa de ejemplo", "location": "Sevilla",
            "description": (
                "Proyecto sanitario. Requisitos: grado universitario con base técnica, Excel avanzado, "
                "SQL medio y conocimiento previo del sector sanitario (procesos asistenciales, HIS, HCE). "
                "Deseable: experiencia en análisis funcional en proyectos sanitarios, Jira y BI."
            ),
        }}, TASK_NOTES)
        initial = compare(sector, "Analista funcional sanitario", "check",
                          "Distingue conocimiento sanitario previo de experiencia profesional deseable.")
        if initial:
            question = initial.get("question", "")
            if not any(term in question.casefold() for term in ("sanit", "asistencial", "hospital", "his", "hce", "salud")):
                failures.append("No se preguntó por conocimiento previo del sector")
            add_fit_answer(sector, initial | {"question": question or "¿Conoces los procesos sanitarios?"},
                           "No tengo ningún conocimiento del sector sanitario.")
            revised = compare(sector, "Sin conocimientos sanitarios", "low_priority",
                              "La carencia confirmada afecta al núcleo del puesto sin implicar exclusión automática.")
            if revised and (revised.get("fit_stars") != 2 or not any(
                item["area"] == "sector" and item["status"] == "not_met" and item["kind"] == "required"
                for item in revised["requirements"]
            )):
                failures.append("Brecha sectorial sin acreditar")
        self.stdout.write("Contrasta cada explicación con su criterio, incluso cuando coincide el veredicto.")
        if failures:
            raise CommandError("Discrepancias: " + ", ".join(failures))
