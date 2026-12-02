"""Migration initiale de DocAgent.

Active l'extension PostgreSQL ``vector`` (pgvector) puis crée les tables
``documents``, ``resultats`` et ``chunks`` (avec index HNSW).
"""

import django.db.models.deletion
import pgvector.django
from django.contrib.postgres.operations import CreateExtension
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        # CREATE EXTENSION IF NOT EXISTS vector;
<<<<<<< HEAD
        # On utilise directement CreateExtension de Django : VectorExtension de
        # pgvector 0.3.6 ne renseigne pas l'attribut ``hints`` attendu par
        # Django 6.1 (AttributeError: 'VectorExtension' object has no attribute
        # 'hints'). Le SQL généré est identique.
=======
>>>>>>> b83515451c86f26d295b11954a20f150d22c10cd
        CreateExtension("vector"),
        migrations.CreateModel(
            name="Document",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("titre", models.CharField(max_length=255, verbose_name="titre")),
                ("contenu_brut", models.TextField(verbose_name="contenu brut")),
                (
                    "statut",
                    models.CharField(
                        choices=[
                            ("en_attente", "En attente"),
                            ("en_cours", "En cours de traitement"),
                            ("termine", "Terminé"),
                            ("echec", "Échec"),
                        ],
                        db_index=True,
                        default="en_attente",
                        max_length=20,
                        verbose_name="statut",
                    ),
                ),
                (
                    "tache_id",
                    models.CharField(
                        blank=True,
                        default="",
                        max_length=255,
                        verbose_name="identifiant de tâche Celery",
                    ),
                ),
                (
                    "erreur",
                    models.TextField(blank=True, default="", verbose_name="erreur"),
                ),
                (
                    "cree_le",
                    models.DateTimeField(auto_now_add=True, verbose_name="créé le"),
                ),
                (
                    "modifie_le",
                    models.DateTimeField(auto_now=True, verbose_name="modifié le"),
                ),
                (
                    "termine_le",
                    models.DateTimeField(
                        blank=True, null=True, verbose_name="terminé le"
                    ),
                ),
            ],
            options={
                "verbose_name": "document",
                "verbose_name_plural": "documents",
                "ordering": ["-cree_le"],
            },
        ),
        migrations.CreateModel(
            name="ResultatTraitement",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "texte_corrige",
                    models.TextField(
                        blank=True, default="", verbose_name="texte corrigé"
                    ),
                ),
                (
                    "synthese",
                    models.TextField(blank=True, default="", verbose_name="synthèse"),
                ),
                (
                    "incoherences",
                    models.JSONField(
                        blank=True, default=list, verbose_name="incohérences"
                    ),
                ),
                (
                    "informations_manquantes",
                    models.JSONField(
                        blank=True,
                        default=list,
                        verbose_name="informations manquantes",
                    ),
                ),
                (
                    "contenu_structure",
                    models.JSONField(
                        blank=True, default=dict, verbose_name="contenu structuré"
                    ),
                ),
                (
                    "metadonnees",
                    models.JSONField(
                        blank=True, default=dict, verbose_name="métadonnées"
                    ),
                ),
                (
                    "cree_le",
                    models.DateTimeField(auto_now_add=True, verbose_name="créé le"),
                ),
                (
                    "modifie_le",
                    models.DateTimeField(auto_now=True, verbose_name="modifié le"),
                ),
                (
                    "document",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="resultat",
                        to="documents.document",
                        verbose_name="document",
                    ),
                ),
            ],
            options={
                "verbose_name": "résultat de traitement",
                "verbose_name_plural": "résultats de traitement",
            },
        ),
        migrations.CreateModel(
            name="ChunkDocument",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("index", models.PositiveIntegerField(verbose_name="position")),
                ("contenu", models.TextField(verbose_name="contenu")),
                (
                    "embedding",
                    pgvector.django.VectorField(
                        blank=True,
                        dimensions=1536,
                        null=True,
                        verbose_name="vecteur",
                    ),
                ),
                (
                    "metadonnees",
                    models.JSONField(
                        blank=True, default=dict, verbose_name="métadonnées"
                    ),
                ),
                (
                    "cree_le",
                    models.DateTimeField(auto_now_add=True, verbose_name="créé le"),
                ),
                (
                    "document",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="chunks",
                        to="documents.document",
                        verbose_name="document",
                    ),
                ),
            ],
            options={
                "verbose_name": "chunk de document",
                "verbose_name_plural": "chunks de document",
                "ordering": ["document_id", "index"],
                "indexes": [
                    pgvector.django.indexes.HnswIndex(
                        fields=["embedding"],
                        m=16,
                        ef_construction=64,
                        name="chunk_embedding_hnsw",
                        opclasses=["vector_cosine_ops"],
                    )
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("document", "index"),
                        name="unique_chunk_par_document",
                    )
                ],
            },
        ),
    ]
