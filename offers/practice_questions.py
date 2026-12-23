"""Build interview prompts locally from the posting and visible CV sections."""

import re

from .cv_strategy import section_order, terms
from .models import ApplicationStatus, CVVersion, InterviewPractice


def clip(text, limit=230):
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(".,;:") + "…"


def posting_topics(application):
    description = application.offer_snapshot.get("description") or ""
    normalized = " ".join(description.casefold().split())
    requirements = [
        item for item in application.latest_review.get("requirements", [])
        if item.get("area") in ("technology", "duty") and item.get("excerpt")
        and " ".join(item["excerpt"].casefold().split()) in normalized
    ]
    requirements.sort(key=lambda item: (item.get("kind") == "preferred",
                                         item.get("importance") != "core", item["area"] != "duty"))
    duty = next((item["excerpt"] for item in requirements), "")
    gap = next((item["excerpt"] for item in requirements
                if item.get("status") in ("missing", "partial", "not_met")), "")
    if not duty:
        sentences = [s.strip(" \t-*•") for s in re.split(r"[\n\r]+|(?<=[.!?])\s+", description)]
        keywords = ("desarroll", "automatiz", "responsab", "diseñ", "analiz", "gestión", "integraci",
                    "implement", "build", "design", "develop", "maintain", "manage", "support", "sql", "api")
        duty = next((s for s in sentences if len(s) >= 12 and any(k in s.lower() for k in keywords)), "")
    return clip(duty), clip(gap)


def cv_example(application, duty):
    pending = application.status == ApplicationStatus.INTERESTED
    version = application.prepared_cv_version_id if pending else application.sent_cv_version_id
    if not version:
        return "", ""
    content = CVVersion.objects.values_list("content", flat=True).get(pk=version)
    entries = []
    for key in section_order(content.get("layout", {})):
        if key not in {"projects", "experience"}:
            continue
        if "text_sections" in content:
            title = ""
            for line in content["text_sections"].get(key, "").splitlines():
                line = line.strip()
                if line.startswith(("- ", "• ", "* ")):
                    entries.append((title, line[2:]))
                elif line:
                    title = line.partition(" | ")[0]
        else:
            for item in content.get(key, []):
                title = item.get("name") or item.get("role") or ""
                entries.extend((title, line.strip("- •*")) for line in item.get("description", "").splitlines()
                               if line.strip())
    if not entries:
        return "", ""
    focus = terms(application.title + " " + duty)
    title, detail = max(entries, key=lambda pair: len(focus & terms(" ".join(pair))))
    source = "CV preparado" if pending else "CV enviado"
    return source, clip(f"{title} · {detail}" if title else detail)


def question(label, prompt, tip, source="", excerpt=""):
    return {"label": label, "prompt": prompt, "tip": tip, "source": source if excerpt else "", "excerpt": excerpt}


CASES = (
    (r"\b(?:apis?|rest|restful|endpoints?|webhooks?)\b",
     "Una petición para crear un pedido agota el tiempo de espera. Al reintentarla se crean dos pedidos. "
     "¿Cómo investigarías el problema y evitarías el duplicado?",
     "Explica cómo distinguirías una operación fallida de una respuesta perdida. Considera dos peticiones simultáneas."),
    (r"\b(?:sql|postgres(?:ql)?|mysql|mariadb|consultas? sql)\b",
     "El importe total de un informe sube al unir pedidos con sus líneas de detalle. ¿Cómo encontrarías el error y corregirías la consulta?",
     "Prueba con un solo pedido de varias líneas. Comprueba qué representa cada fila antes y después de la unión."),
    (r"\b(?:n8n|zapier|power automate|automatizaci[oó]n|workflows?)\b",
     "Una automatización registra un cliente, pero falla al enviar la confirmación. ¿Cómo recuperarías el proceso sin repetir pasos?",
     "Identifica qué acciones ya tuvieron efecto, cómo guardarías su estado y en qué punto avisarías a una persona."),
    (r"\b(?:excel|power bi|tableau)\b",
     "Un indicador cambia después de actualizar los datos de un informe. ¿Cómo comprobarías si es un cambio real o un error?",
     "Contrasta el origen, los filtros y los registros duplicados. Aísla un periodo pequeño y calcula el indicador a mano."),
    (r"\b(?:nats|kafka|rabbitmq|colas|mensajer[ií]a)\b",
     "Un consumidor se reinicia tras procesar un mensaje y vuelve a recibirlo. ¿Cómo impedirías que se aplique dos veces?",
     "Explica cuándo confirmarías el mensaje, cómo detectarías repeticiones y qué comprobarías tras el reinicio."),
    (r"\b(?:an[aá]lisis funcional|analista funcional|requisitos funcionales)\b",
     "Dos equipos definen de forma distinta cuándo se cierra una solicitud. ¿Cómo convertirías ambas versiones en una regla comprobable?",
     "Busca un caso de desacuerdo, identifica quién decide y concreta criterios de aceptación con ejemplos."),
)


def practical_case(application, duty):
    description = application.offer_snapshot.get("description") or ""
    # Prefer the assessed task over incidental mentions elsewhere in the posting.
    for text in (duty, description, application.title):
        for pattern, prompt, tip in CASES:
            if match := re.search(pattern, text, re.I):
                return question("Caso práctico", prompt, tip, "Tema del anuncio", match.group())
    return question("Diagnóstico", "Imagina que el resultado es incorrecto, pero no aparece ningún error. ¿Cómo aislarías la causa?",
                    "Empieza por un caso reproducible. Sigue los datos y explica qué descartaría cada comprobación.",
                    "Oferta", duty)


def build_questions(application, mode):
    duty, gap = posting_topics(application)
    source, example = cv_example(application, duty)
    if mode == InterviewPractice.Mode.TECHNICAL:
        return [
            question("Enfoque", "¿Cómo abordarías esta responsabilidad desde el primer día?" if duty else
                     f"¿Qué problema técnico esperarías resolver en {clip(application.title, 90)} y cómo empezarías?",
                     "Aclara qué necesitas saber, qué harías primero y cómo validarías el resultado.", "Oferta", duty),
            question("Decisiones", "¿Qué decisión técnica tomaste en este trabajo y qué alternativa descartaste?" if example
                     else "Cuéntame una decisión técnica que tomaste. ¿Qué otra opción valoraste?",
                     "Explica una restricción real y el coste de cada opción.", source, example),
            practical_case(application, duty),
            question("Calidad", "¿Qué caso límite probarías primero y cómo evitarías que el fallo se repitiera?",
                     "Define la entrada, el resultado esperado y una comprobación repetible.", source, example),
            question("Autonomía", "¿Qué parte podrías asumir sin ayuda y cómo resolverías lo que aún desconoces?",
                     "Distingue lo que ya dominas de lo que validarías con el equipo. Propón un primer paso verificable.",
                     "Oferta", gap or duty),
        ]
    return [
        question("Presentación", f"¿Qué te atrae de este puesto en {clip(application.company, 65)} y qué aportarías?",
                 "Conecta tu trayectoria con una necesidad concreta del puesto. Intenta hacerlo en un minuto.",
                 "Oferta", duty),
        question("Tu aportación", "¿Qué parte de este trabajo hiciste tú y qué cambió gracias a ella?" if example else
                 "Háblame de un proyecto o experiencia que te prepare para este puesto. ¿Cuál fue tu aportación?",
                 "Sitúa el problema, explica tu acción y cierra con un resultado observable.", source, example),
        question("Colaboración", "Cuéntame una ocasión en la que tuviste que aclarar una petición ambigua con otra persona.",
                 "Explica qué preguntaste, qué acordasteis y cómo comprobaste que se había entendido."),
        question("Aprendizaje", "¿Qué experiencia tienes en este ámbito y qué necesitarías aprender para trabajar con autonomía?"
                 if gap or duty else "¿Qué parte del puesto supondría un reto para ti y cómo te pondrías al día?",
                 "Aporta un ejemplo transferible y un plan concreto para los primeros días.", "Oferta", gap or duty),
        question("Tus preguntas", "Antes de terminar, ¿qué te gustaría preguntarnos sobre el puesto?",
                 "Prepara dos preguntas que te ayuden a decidir. Por ejemplo, cómo se mide el éxito o qué apoyo recibirás.",
                 "Oferta", duty),
    ]
