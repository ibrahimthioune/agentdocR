"""Serializers DRF de DocAgent.

* ``DocumentCreateSerializer`` : valide l'entrée (titre optionnel, texte
  suffisamment long) et génère un titre automatique si nécessaire.
* ``DocumentSerializer`` : sortie détaillée avec statut et résultat.
* ``DocumentListSerializer`` : sortie légère pour la liste.
* ``ResultatTraitementSerializer`` : résultat complet des agents.
"""

from __future__ import annotations

from rest_framework import serializers

from .models import Document, ResultatTraitement

# Longueur maximale d'un document accepté par l'API (sécurité anti-abus).
MAX_CONTENU = 200_000

HEALTH_STATUT_CHOICES = ("ok", "degrade")


def _titre_automatique(contenu: str) -> str:
    """Construit un titre court à partir de la première ligne du document."""
    premiere_ligne = next(
        (ligne.strip() for ligne in contenu.splitlines() if ligne.strip()), ""
    )
    premiere_ligne = premiere_ligne.lstrip("#").strip()
    if len(premiere_ligne) > 80:
        premiere_ligne = premiere_ligne[:77].rstrip() + "..."
    return premiere_ligne or "Document sans titre"


class ResultatTraitementSerializer(serializers.ModelSerializer):
    """Résultat complet produit par l'usine multi-agents."""

    class Meta:
        model = ResultatTraitement
        fields = [
            "texte_corrige",
            "synthese",
            "incoherences",
            "informations_manquantes",
            "contenu_structure",
            "metadonnees",
            "cree_le",
            "modifie_le",
        ]
        read_only_fields = fields


class MessageSerializer(serializers.Serializer):
    """Réponse d'erreur simple renvoyée par l'API."""

    detail = serializers.CharField()


class HealthCheckSerializer(serializers.Serializer):
    """Réponse de la sonde de disponibilité."""

    statut = serializers.ChoiceField(choices=HEALTH_STATUT_CHOICES)
    base_de_donnees = serializers.BooleanField()


class DocumentCreateSerializer(serializers.ModelSerializer):
    """Entrée de ``POST /api/documents/``."""

    titre = serializers.CharField(
        max_length=255, required=False, allow_blank=True
    )
    contenu_brut = serializers.CharField(
        max_length=MAX_CONTENU,
        min_length=20,
        trim_whitespace=True,
        error_messages={
            "min_length": "Le document doit contenir au moins 20 caractères.",
            "max_length": (
                f"Le document ne doit pas dépasser {MAX_CONTENU} caractères."
            ),
        },
    )

    class Meta:
        model = Document
        fields = ["titre", "contenu_brut"]

    def validate_contenu_brut(self, value: str) -> str:
        value = value.strip()
        if len(value) < 20:
            raise serializers.ValidationError(
                "Le document doit contenir au moins 20 caractères."
            )
        return value

    def validate_titre(self, value: str) -> str:
        return (value or "").strip()

    def create(self, validated_data: dict) -> Document:
        if not validated_data.get("titre"):
            validated_data["titre"] = _titre_automatique(
                validated_data["contenu_brut"]
            )
        return super().create(validated_data)


class DocumentListSerializer(serializers.ModelSerializer):
    """Sortie légère de ``GET /api/documents/``."""

    statut_libelle = serializers.CharField(
        source="get_statut_display", read_only=True
    )

    class Meta:
        model = Document
        fields = [
            "id",
            "titre",
            "statut",
            "statut_libelle",
            "cree_le",
            "termine_le",
        ]
        read_only_fields = fields


class DocumentSerializer(serializers.ModelSerializer):
    """Sortie détaillée de ``GET /api/documents/{id}/``."""

    statut_libelle = serializers.CharField(
        source="get_statut_display", read_only=True
    )
    resultat = serializers.SerializerMethodField()
    duree_traitement_ms = serializers.SerializerMethodField()

    class Meta:
        model = Document
        fields = [
            "id",
            "titre",
            "contenu_brut",
            "statut",
            "statut_libelle",
            "tache_id",
            "erreur",
            "cree_le",
            "modifie_le",
            "termine_le",
            "duree_traitement_ms",
            "resultat",
        ]
        read_only_fields = fields

    def get_resultat(self, obj: Document) -> dict | None:
        resultat = getattr(obj, "resultat", None)
        if resultat is None:
            return None
        return ResultatTraitementSerializer(
            resultat, context=self.context
        ).data

    def get_duree_traitement_ms(self, obj: Document) -> int | None:
        return obj.duree_traitement_ms


__all__ = [
    "HEALTH_STATUT_CHOICES",
    "DocumentCreateSerializer",
    "DocumentListSerializer",
    "DocumentSerializer",
    "HealthCheckSerializer",
    "MessageSerializer",
    "ResultatTraitementSerializer",
]
