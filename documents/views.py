"""Vues DRF de DocAgent.

Endpoints :

* ``POST /api/documents/`` : crée le document et planifie la tâche Celery ;
* ``GET  /api/documents/{id}/`` : statut + résultat complet ;
* ``GET  /api/documents/`` : liste paginée (utile aux tableaux de bord) ;
* ``POST /api/documents/{id}/relancer/`` : relance un traitement en échec ;
* ``GET  /api/health/`` : sonde de disponibilité.
"""

from __future__ import annotations

import logging

from django.db import connection
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .models import Document
from .serializers import (
    DocumentCreateSerializer,
    DocumentListSerializer,
    DocumentSerializer,
)
from .tasks import process_document_task

LOGGER = logging.getLogger(__name__)


class DocumentViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """CRUD minimal autour des documents et de leur traitement asynchrone."""

    queryset = Document.objects.all()
    permission_classes = [AllowAny]

    def get_queryset(self):
        return Document.objects.select_related("resultat").order_by("-cree_le")

    def get_serializer_class(self):
        if self.action == "create":
            return DocumentCreateSerializer
        if self.action == "list":
            return DocumentListSerializer
        return DocumentSerializer

    # ------------------------------------------------------------------
    # Création + planification
    # ------------------------------------------------------------------
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        document = serializer.save()

        self._planifier_traitement(document)
        document.refresh_from_db()

        headers = self.get_success_headers(serializer.data)
        return Response(
            DocumentSerializer(document, context=self.get_serializer_context()).data,
            status=status.HTTP_201_CREATED,
            headers=headers,
        )

    def _planifier_traitement(self, document: Document) -> None:
        """Envoie la tâche à Celery et enregistre son identifiant.

        Si le broker est indisponible, le document passe immédiatement en échec
        avec un message explicite plutôt que de bloquer la requête HTTP.
        """
        try:
            resultat_async = process_document_task.delay(document.pk)
        except Exception as exc:
            LOGGER.exception(
                "Impossible de publier la tâche Celery du document %s.", document.pk
            )
            Document.objects.filter(pk=document.pk).update(
                statut=Document.Statut.ECHEC,
                erreur=f"Impossible de lancer le traitement : {exc}"[:2000],
            )
            return

        tache_id = getattr(resultat_async, "id", "") or ""
        if tache_id:
            Document.objects.filter(pk=document.pk).update(tache_id=tache_id)

    # ------------------------------------------------------------------
    # Relance manuelle
    # ------------------------------------------------------------------
    @action(detail=True, methods=["post"])
    def relancer(self, request, pk=None):
        """Relance un document en échec (ou resté bloqué)."""
        document = self.get_object()

        if document.statut == Document.Statut.EN_COURS:
            return Response(
                {"detail": "Le document est déjà en cours de traitement."},
                status=status.HTTP_409_CONFLICT,
            )

        Document.objects.filter(pk=document.pk).update(
            statut=Document.Statut.EN_ATTENTE, erreur=""
        )
        self._planifier_traitement(document)
        document.refresh_from_db()
        return Response(
            DocumentSerializer(document, context=self.get_serializer_context()).data,
            status=status.HTTP_202_ACCEPTED,
        )


@api_view(["GET"])
@permission_classes([AllowAny])
def health_check(request):
    """Sonde simple : vérifie que la base PostgreSQL répond."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        base_de_donnees = True
    except Exception:
        LOGGER.exception("Health check : base de données injoignable.")
        base_de_donnees = False

    return Response(
        {
            "statut": "ok" if base_de_donnees else "degrade",
            "base_de_donnees": base_de_donnees,
        },
        status=status.HTTP_200_OK if base_de_donnees else status.HTTP_503_SERVICE_UNAVAILABLE,
    )
