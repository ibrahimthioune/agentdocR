"""Tâches asynchrones Celery de DocAgent.

``process_document_task`` exécute l'usine multi-agents hors du cycle
requête/réponse HTTP, met à jour le statut du document et sauvegarde le
résultat. En cas d'erreur transitoire (API OpenAI saturée, réseau), la tâche
est retentée ; après épuisement des tentatives, le document passe en échec.
"""

from __future__ import annotations

import logging

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .agents import run_document_agents
from .models import Document, ResultatTraitement
from .rag import indexer_document

LOGGER = logging.getLogger(__name__)


def _marquer_en_echec(document_id: int, message: str) -> None:
    """Passe un document en échec en conservant le message d'erreur."""
    Document.objects.filter(pk=document_id).update(
        statut=Document.Statut.ECHEC,
        erreur=message[:2000],
        termine_le=timezone.now(),
    )


@shared_task(
    bind=True,
    name="documents.process_document",
    max_retries=2,
    default_retry_delay=10,
    acks_late=True,
)
def process_document_task(self, document_id: int) -> dict:
    """Traite un document avec les agents puis persiste le résultat.

    :param document_id: identifiant primaire du ``Document``.
    """
    document = Document.objects.filter(pk=document_id).first()
    if document is None:
        LOGGER.warning("Document %s introuvable, tâche ignorée.", document_id)
        return {"document_id": document_id, "statut": "introuvable"}

    if document.statut == Document.Statut.TERMINE:
        LOGGER.info("Document %s déjà traité, tâche ignorée.", document_id)
        return {"document_id": document_id, "statut": "deja_termine"}

    if not settings.OPENAI_API_KEY:
        message = "OPENAI_API_KEY est absente : impossible de lancer les agents."
        LOGGER.error(message)
        _marquer_en_echec(document_id, message)
        return {"document_id": document_id, "statut": "echec", "erreur": message}

    Document.objects.filter(pk=document_id).update(
        statut=Document.Statut.EN_COURS,
        erreur="",
        tache_id=self.request.id or document.tache_id,
    )

    try:
        resultat = run_document_agents(document.contenu_brut)

        with transaction.atomic():
            ResultatTraitement.objects.update_or_create(
                document=document,
                defaults={
                    "texte_corrige": resultat["texte_corrige"],
                    "synthese": resultat["synthese"],
                    "incoherences": resultat["incoherences"],
                    "informations_manquantes": resultat["informations_manquantes"],
                    "contenu_structure": resultat["contenu_structure"],
                    "metadonnees": resultat["metadonnees"],
                },
            )
            Document.objects.filter(pk=document_id).update(
                statut=Document.Statut.TERMINE,
                erreur="",
                termine_le=timezone.now(),
            )

        LOGGER.info(
            "Document %s traité en %s ms.",
            document_id,
            resultat["metadonnees"].get("duree_totale_ms"),
        )

        # L'indexation RAG est facultative et ne doit jamais faire échouer
        # le traitement principal.
        if settings.DOCAGENT_ENABLE_RAG:
            try:
                index_document_chunks.delay(document_id)
            except Exception:
                LOGGER.warning(
                    "Impossible de planifier l'indexation RAG du document %s.",
                    document_id,
                    exc_info=True,
                )

        return {
            "document_id": document_id,
            "statut": "termine",
            "duree_totale_ms": resultat["metadonnees"].get("duree_totale_ms"),
            "score_coherence": resultat["contenu_structure"].get("score_coherence"),
        }

    except Exception as exc:
        LOGGER.exception("Échec du traitement du document %s.", document_id)
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc)

        _marquer_en_echec(document_id, f"Traitement échoué : {exc}")
        return {"document_id": document_id, "statut": "echec", "erreur": str(exc)}


@shared_task(name="documents.index_document_chunks")
def index_document_chunks(document_id: int) -> dict:
    """Calcule et stocke les embeddings du document (RAG).

    Les erreurs sont journalisées mais ne sont pas retentées : le traitement
    principal du document reste valide même sans index vectoriel.
    """
    document = Document.objects.filter(pk=document_id).first()
    if document is None:
        return {"document_id": document_id, "chunks": 0, "statut": "introuvable"}

    try:
        nombre = indexer_document(document)
    except Exception as exc:
        LOGGER.exception("Indexation RAG impossible pour le document %s.", document_id)
        return {
            "document_id": document_id,
            "chunks": 0,
            "statut": "echec",
            "erreur": str(exc),
        }

    return {"document_id": document_id, "chunks": nombre, "statut": "termine"}
