"""Application Celery de DocAgent.

Le worker se lance avec ::

    celery -A agentdoc worker --loglevel=info

Sous Windows, utiliser impérativement le pool ``solo`` (les pools prefork ne
sont pas supportés par Celery sur cette plateforme) ::

    celery -A agentdoc worker --loglevel=info --pool=solo
"""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "agentdoc.settings")

app = Celery("agentdoc")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@app.task(bind=True, ignore_result=True)
def debug_task(self):
    """Tâche de diagnostic permettant de vérifier que le worker répond."""
    print(f"Request: {self.request!r}")
