"""Modèles de données de DocAgent.

Trois entités :

* ``Document`` : le document brut soumis par l'utilisateur ;
* ``ResultatTraitement`` : le résultat produit par l'usine multi-agents ;
* ``ChunkDocument`` : les morceaux indexés dans pgvector (RAG).
"""

from django.db import models
from pgvector.django import HnswIndex, VectorField


class Document(models.Model):
    """Document texte soumis à l'analyse."""

    class Statut(models.TextChoices):
        EN_ATTENTE = "en_attente", "En attente"
        EN_COURS = "en_cours", "En cours de traitement"
        TERMINE = "termine", "Terminé"
        ECHEC = "echec", "Échec"

    titre = models.CharField("titre", max_length=255)
    contenu_brut = models.TextField("contenu brut")
    statut = models.CharField(
        "statut",
        max_length=20,
        choices=Statut.choices,
        default=Statut.EN_ATTENTE,
        db_index=True,
    )
    tache_id = models.CharField(
        "identifiant de tâche Celery", max_length=255, blank=True, default=""
    )
    erreur = models.TextField("erreur", blank=True, default="")
    cree_le = models.DateTimeField("créé le", auto_now_add=True)
    modifie_le = models.DateTimeField("modifié le", auto_now=True)
    termine_le = models.DateTimeField("terminé le", null=True, blank=True)

    class Meta:
        ordering = ["-cree_le"]
        verbose_name = "document"
        verbose_name_plural = "documents"

    def __str__(self) -> str:
        return f"{self.titre} (#{self.pk})"

    @property
    def est_termine(self) -> bool:
        """Indique si le traitement est terminé avec succès."""
        return self.statut == self.Statut.TERMINE

    @property
    def duree_traitement_ms(self) -> int | None:
        """Durée totale du traitement, en millisecondes."""
        if self.termine_le is None:
            return None
        return int((self.termine_le - self.cree_le).total_seconds() * 1000)


class ResultatTraitement(models.Model):
    """Résultat complet produit par le superviseur et ses agents."""

    document = models.OneToOneField(
        Document,
        on_delete=models.CASCADE,
        related_name="resultat",
        verbose_name="document",
    )
    texte_corrige = models.TextField("texte corrigé", blank=True, default="")
    synthese = models.TextField("synthèse", blank=True, default="")
    incoherences = models.JSONField("incohérences", default=list, blank=True)
    informations_manquantes = models.JSONField(
        "informations manquantes", default=list, blank=True
    )
    contenu_structure = models.JSONField(
        "contenu structuré", default=dict, blank=True
    )
    metadonnees = models.JSONField("métadonnées", default=dict, blank=True)
    cree_le = models.DateTimeField("créé le", auto_now_add=True)
    modifie_le = models.DateTimeField("modifié le", auto_now=True)

    class Meta:
        verbose_name = "résultat de traitement"
        verbose_name_plural = "résultats de traitement"

    def __str__(self) -> str:
        return f"Résultat de {self.document}"


class ChunkDocument(models.Model):
    """Morceau de document indexé dans pgvector pour la recherche sémantique."""

    document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        related_name="chunks",
        verbose_name="document",
    )
    index = models.PositiveIntegerField("position")
    contenu = models.TextField("contenu")
    embedding = VectorField(
        "vecteur", dimensions=1536, null=True, blank=True
    )
    metadonnees = models.JSONField("métadonnées", default=dict, blank=True)
    cree_le = models.DateTimeField("créé le", auto_now_add=True)

    class Meta:
        ordering = ["document_id", "index"]
        verbose_name = "chunk de document"
        verbose_name_plural = "chunks de document"
        constraints = [
            models.UniqueConstraint(
                fields=["document", "index"],
                name="unique_chunk_par_document",
            )
        ]
        indexes = [
            # Index HNSW : recherche approximative rapide par distance cosinus.
            HnswIndex(
                name="chunk_embedding_hnsw",
                fields=["embedding"],
                m=16,
                ef_construction=64,
                opclasses=["vector_cosine_ops"],
            )
        ]

    def __str__(self) -> str:
        return f"Chunk {self.index} de {self.document_id}"
