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
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
)
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .models import Document
from .serializers import (
    DocumentCreateSerializer,
    DocumentListSerializer,
    DocumentSerializer,
    HealthCheckSerializer,
    MessageSerializer,
)
from .tasks import process_document_task

LOGGER = logging.getLogger(__name__)


@extend_schema(tags=["Documents"])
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

    @extend_schema(
        summary="Lister les documents",
        description=(
            "Liste paginée des documents, du plus récent au plus ancien. "
            "20 éléments par page."
        ),
        parameters=[
            OpenApiParameter(
                name="page",
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Numéro de page (1 par défaut).",
            )
        ],
        responses={200: DocumentListSerializer},
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    # ------------------------------------------------------------------
    # Création + planification
    # ------------------------------------------------------------------
    @extend_schema(
        summary="Créer un document",
        description=(
            "Crée un document et publie son traitement dans Celery. La réponse "
            "est immédiate : le résultat sera disponible plus tard via "
            "`GET /api/documents/{id}/`."
        ),
        request=DocumentCreateSerializer,
        responses={
            201: OpenApiResponse(
                response=DocumentSerializer,
                description="Document créé et traitement planifié.",
                examples=[
                    OpenApiExample(
                        "Réponse 201",
                        value={
                            "id": 1,
                            "titre": "Compte rendu de réunion",
                            "statut": "en_attente",
                            "statut_libelle": "En attente",
                            "tache_id": "3f1c2a9e-...",
                            "erreur": "",
                            "resultat": None,
                        },
                        response_only=True,
                        status_codes=["201"],
                    )
                ],
            ),
            400: OpenApiResponse(
                response=MessageSerializer,
                description="Données invalides : texte trop court ou JSON mal formé.",
            ),
        },
        examples=[
            OpenApiExample(
                "Document d'exemple",
                value={
                    "titre": "Compte rendu de réunion - Lancement DocAgent",
                    "contenu_brut": (
                        "La réunion de lancement du projet DocAgent s'est tenue "
                        "le 12 mars 2026 avec l'équipe."
                    ),
                },
                request_only=True,
            )
        ],
    )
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

    @extend_schema(
        summary="Consulter un document",
        description=(
            "Retourne le statut, les métadonnées de traitement et le résultat "
            "complet produit par les agents. `resultat` vaut `null` tant que le "
            "traitement n'est pas terminé."
        ),
        responses={
            200: DocumentSerializer,
            404: OpenApiResponse(description="Document introuvable."),
        },
    )
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)

    # ------------------------------------------------------------------
    # Relance manuelle
    # ------------------------------------------------------------------
    @extend_schema(
        summary="Relancer un traitement",
        description=(
            "Réinitialise le statut du document et republie la tâche Celery. "
            "Renvoie `409` si le document est déjà en cours de traitement."
        ),
        request=None,
        responses={
            202: OpenApiResponse(
                response=DocumentSerializer,
                description="Traitement replanifié.",
            ),
            404: OpenApiResponse(description="Document introuvable."),
            409: OpenApiResponse(
                response=MessageSerializer,
                description="Le document est déjà en cours de traitement.",
            ),
        },
    )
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


@extend_schema(
    tags=["Santé"],
    summary="Sonde de disponibilité",
    description=(
        "Exécute `SELECT 1` sur PostgreSQL. Renvoie `503` si la base est "
        "injoignable."
    ),
    responses={
        200: OpenApiResponse(
            response=HealthCheckSerializer,
            description="Application et base disponibles.",
            examples=[
                OpenApiExample(
                    "Réponse 200",
                    value={"statut": "ok", "base_de_donnees": True},
                    response_only=True,
                    status_codes=["200"],
                )
            ],
        ),
        503: OpenApiResponse(
            response=HealthCheckSerializer,
            description="Base de données indisponible.",
        ),
    },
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
