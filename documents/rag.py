"""Indexation vectorielle (RAG) des documents traités.

Le texte corrigé (ou brut à défaut) est découpé en morceaux, chaque morceau
est transformé en vecteur de 1536 dimensions via OpenAI, puis stocké dans
``ChunkDocument`` (colonne ``vector`` de pgvector + index HNSW).

Cette brique prépare les fonctionnalités de recherche sémantique / questions-
réponses sur le document sans bloquer le traitement principal.
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from langchain_openai import OpenAIEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter

from .models import ChunkDocument, Document

LOGGER = logging.getLogger(__name__)


def decouper_texte(
    texte: str,
    taille: int | None = None,
    chevauchement: int | None = None,
) -> list[str]:
    """Découpe un texte en morceaux respectant les frontières naturelles.

    :param taille: taille cible d'un morceau (en caractères).
    :param chevauchement: nombre de caractères partagés entre deux morceaux.
    """
    if not texte or not texte.strip():
        return []

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=taille or settings.DOCAGENT_CHUNK_SIZE,
        chunk_overlap=chevauchement or settings.DOCAGENT_CHUNK_OVERLAP,
        separators=["\n\n", "\n", ". ", " ", ""],
        length_function=len,
    )
    return [morceau.strip() for morceau in splitter.split_text(texte) if morceau.strip()]


def indexer_document(document: Document) -> int:
    """(Re)génère les chunks et embeddings d'un document.

    :return: nombre de chunks indexés.
    :raises ImproperlyConfigured: si la clé OpenAI est absente.
    """
    if not settings.OPENAI_API_KEY:
        raise ImproperlyConfigured(
            "OPENAI_API_KEY est absente : indexation vectorielle impossible."
        )

    resultat = getattr(document, "resultat", None)
    texte = document.contenu_brut
    source = "contenu_brut"
    if resultat is not None and resultat.texte_corrige.strip():
        texte = resultat.texte_corrige
        source = "texte_corrige"

    morceaux = decouper_texte(texte)
    if not morceaux:
        LOGGER.info("Document %s vide : aucun chunk à indexer.", document.pk)
        return 0

    embeddings = OpenAIEmbeddings(
        model=settings.OPENAI_EMBEDDING_MODEL,
        api_key=settings.OPENAI_API_KEY,
        base_url=settings.OPENAI_BASE_URL or None,
        chunk_size=64,
    )
    vecteurs = embeddings.embed_documents(morceaux)

    if len(vecteurs) != len(morceaux):
        raise ValueError(
            "Nombre d'embeddings incohérent : "
            f"{len(vecteurs)} vecteurs pour {len(morceaux)} chunks."
        )

    if any(len(vecteur) != settings.EMBEDDING_DIMENSION for vecteur in vecteurs):
        raise ValueError(
            "Dimension d'embedding inattendue : vérifiez OPENAI_EMBEDDING_MODEL "
            f"(attendu : {settings.EMBEDDING_DIMENSION})."
        )

    chunks = [
        ChunkDocument(
            document=document,
            index=position,
            contenu=morceau,
            embedding=vecteur,
            metadonnees={
                "source": source,
                "document_id": document.pk,
                "position": position,
                "nombre_chunks": len(morceaux),
            },
        )
        for position, (morceau, vecteur) in enumerate(zip(morceaux, vecteurs))
    ]

    with transaction.atomic():
        ChunkDocument.objects.filter(document=document).delete()
        ChunkDocument.objects.bulk_create(chunks, batch_size=200)

    LOGGER.info("Document %s : %s chunks indexés.", document.pk, len(chunks))
    return len(chunks)
