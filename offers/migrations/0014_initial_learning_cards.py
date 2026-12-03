"""Seed revisable learning estimates for the initial calibration vacancies."""

from django.db import migrations


CARDS = [{'technology': 'Agile',
  'aliases': 'agile environment',
  'task': 'Participar en entregas iterativas de un equipo',
  'ecosystem': 'Desarrollo de software',
  'difficulty': 'easy',
  'prerequisites': 'Colaboración, comunicación de bloqueos y división del trabajo en entregas '
                   'pequeñas.',
  'transferable_experience': 'Entregas incrementales, revisión de cambios y coordinación '
                             'demostrada en proyectos. Un proyecto individual aporta práctica de '
                             'iteración, pero no demuestra coordinación de equipo.',
  'rationale': 'Estimación editorial inicial. Incorporarse al proceso de un equipo con '
               'acompañamiento tiene un alcance acotado. Liderar una transformación organizativa '
               'requiere otra ficha.',
  'source': 'https://agilemanifesto.org/principles.html'},
 {'technology': 'Kubernetes',
  'aliases': 'K8s',
  'task': 'Desplegar y actualizar una aplicación en un clúster existente',
  'ecosystem': 'Infraestructura',
  'difficulty': 'medium',
  'prerequisites': 'Contenedores, configuración de aplicaciones, servicios y diagnóstico mediante '
                   'registros.',
  'transferable_experience': 'Haber desplegado y depurado aplicaciones en contenedores ayuda con '
                             'el ciclo de despliegue. Programar una API por sí solo no demuestra '
                             'esos conocimientos.',
  'rationale': 'Estimación editorial inicial. Requiere integrar varios conceptos operativos, con '
               'un alcance limitado a una aplicación.',
  'source': 'https://kubernetes.io/docs/tutorials/kubernetes-basics/'},
 {'technology': 'AWS',
  'aliases': 'Amazon Web Services',
  'task': 'Operar servicios de producción y responder a incidentes',
  'ecosystem': 'Infraestructura',
  'difficulty': 'hard',
  'prerequisites': 'Sistemas, redes, permisos, observabilidad, automatización y recuperación de '
                   'fallos.',
  'transferable_experience': 'Operación demostrada en otra nube, guardias o resolución de '
                             'incidentes reduce parte de la brecha. Usar una API de AWS no '
                             'demuestra responsabilidad operativa.',
  'rationale': 'Estimación editorial inicial. La autonomía exige diagnosticar fallos y tomar '
               'decisiones sobre disponibilidad y seguridad con consecuencias en producción.',
  'source': 'https://docs.aws.amazon.com/wellarchitected/latest/framework/operational-excellence.html'}]


def seed_cards(apps, schema_editor):
    model = apps.get_model("offers", "TechnologyTask")
    for card in CARDS:
        values = dict(card)
        technology = values.pop("technology")
        task = values.pop("task")
        model.objects.using(schema_editor.connection.alias).get_or_create(
            technology=technology, task=task, defaults={**values, "enabled": True},
        )


class Migration(migrations.Migration):
    dependencies = [("offers", "0013_technology_task_learning")]
    operations = [migrations.RunPython(seed_cards, migrations.RunPython.noop)]
