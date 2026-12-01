"""Initialisation du projet agentdoc.

Importe l'application Celery pour que les tâches partagées soient enregistrées
dès que Django démarre.
"""

from .celery import app as celery_app

__all__ = ("celery_app",)
