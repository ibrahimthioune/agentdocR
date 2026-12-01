"""Usine LangChain multi-agents de DocAgent.

Chaîne de traitement orchestrée par le superviseur ::

    texte brut
        │
        ▼
    Correcteur ──────► texte corrigé
        │
        ▼
    Vérificateur ────► incohérences + informations manquantes + score
        │
        ▼
    Structureur ─────► contenu structuré (JSON)
        │
        ▼
    Synthétiseur ────► synthèse lisible

Chaque agent est une chaîne LangChain autonome (``ChatPromptTemplate`` +
``ChatOpenAI`` + ``StrOutputParser``). ``SuperviseurDocument`` les coordonne,
mesure leur durée, journalise les erreurs et garantit qu'un résultat partiel
est toujours renvoyé : un agent en échec ne fait pas échouer tout le pipeline.

Point d'entrée utilisé par Celery : :func:`run_document_agents`.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI

LOGGER = logging.getLogger(__name__)

# Limite de caractères envoyés au synthétiseur (le texte corrigé complet est
# déjà résumé par les agents précédents).
_MAX_CHARS_SYNTHESE = 15000

# ---------------------------------------------------------------------------
# Prompts des agents
# ---------------------------------------------------------------------------
# NB : dans un ChatPromptTemplate, les accolades littérales doivent être
# doublées ({{ }}) pour ne pas être interprétées comme des variables.

CORRECTEUR_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            (
                "Tu es Correcteur, agent expert en langue française.\n"
                "Ta mission : corriger et améliorer le document fourni.\n"
                "Règles :\n"
                "- corrige l'orthographe, la grammaire, la ponctuation et les accords ;\n"
                "- reformule les phrases ambiguës ou trop longues pour les rendre claires ;\n"
                "- conserve strictement le sens, les noms propres, les chiffres et les dates ;\n"
                "- ne supprime aucune information importante ;\n"
                "- conserve la structure paragraphe par paragraphe ;\n"
                "- réponds UNIQUEMENT avec le texte corrigé, sans commentaire, sans titre "
                "ajouté et sans balises Markdown."
            ),
        ),
        ("human", "Texte à corriger :\n<<<\n{texte}\n>>>"),
    ]
)

VERIFICATEUR_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            (
                "Tu es Vérificateur, agent spécialisé dans la cohérence documentaire.\n"
                "Analyse le texte et détecte :\n"
                "- les contradictions internes (chiffres, dates, affirmations) ;\n"
                "- les ambiguïtés et zones de flou ;\n"
                "- les informations manquantes ou promesses non étayées ;\n"
                "- les incohérences de ton ou de terminologie.\n"
                "Réponds STRICTEMENT avec un objet JSON valide, sans texte autour, "
                "au format suivant :\n"
                "{{\n"
                '  "incoherences": [\n'
                "    {{\n"
                '      "type": "contradiction | ambiguite | erreur | manque_de_contexte",\n'
                '      "description": "explication concise",\n'
                '      "extrait": "passage concerné",\n'
                '      "gravite": "faible | moyenne | elevee"\n'
                "    }}\n"
                "  ],\n"
                '  "informations_manquantes": ["information attendue mais absente"],\n'
                '  "score_coherence": 0,\n'
                '  "commentaire": "appréciation générale en une phrase"\n'
                "}}\n"
                "Le score de cohérence est un entier de 0 (incohérent) à 100 (parfait)."
            ),
        ),
        ("human", "Document à vérifier :\n<<<\n{texte}\n>>>"),
    ]
)

STRUCTUREUR_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            (
                "Tu es Structureur, agent spécialisé dans l'extraction d'information.\n"
                "Transforme le document non structuré en données organisées.\n"
                "Réponds STRICTEMENT avec un objet JSON valide, sans texte autour, "
                "au format suivant :\n"
                "{{\n"
                '  "titre": "titre représentatif du document",\n'
                '  "resume": "résumé factuel en 3 à 5 phrases",\n'
                '  "sections": [\n'
                "    {{\n"
                '      "titre": "titre de la section",\n'
                '      "contenu": "contenu reformulé de la section",\n'
                '      "points_cles": ["point clé"]\n'
                "    }}\n"
                "  ],\n"
                '  "entites": {{\n'
                '    "personnes": [],\n'
                '    "organisations": [],\n'
                '    "dates": [],\n'
                '    "lieux": [],\n'
                '    "montants": []\n'
                "  }},\n"
                '  "actions": [\n'
                "    {{\n"
                '      "action": "action à réaliser",\n'
                '      "responsable": null,\n'
                '      "echeance": null\n'
                "    }}\n"
                "  ],\n"
                '  "mots_cles": ["mot-clé"]\n'
                "}}\n"
                "N'invente aucune information : laisse les listes vides si nécessaire."
            ),
        ),
        ("human", "Document à structurer :\n<<<\n{texte}\n>>>"),
    ]
)

SYNTHETISEUR_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            (
                "Tu es Synthétiseur, agent chargé de produire une synthèse claire et "
                "exploitable du document.\n"
                "Rédige en français, au format Markdown, avec exactement ces sections :\n"
                "## Synthèse\n"
                "Un paragraphe de 5 à 8 lignes.\n"
                "## Points clés\n"
                "Une liste à puces de 3 à 7 points.\n"
                "## Points de vigilance\n"
                "Une liste à puces reprenant les incohérences et informations "
                "manquantes fournies (ou « Aucun point bloquant identifié. »).\n"
                "## Prochaines étapes\n"
                "Une liste à puces d'actions concrètes.\n"
                "Appuie-toi uniquement sur le document et les analyses fournies."
            ),
        ),
        (
            "human",
            (
                "Document corrigé :\n<<<\n{texte}\n>>>\n\n"
                "Structure extraite (JSON) :\n{structure}\n\n"
                "Vérification (JSON) :\n{verification}"
            ),
        ),
    ]
)


# ---------------------------------------------------------------------------
# Utilitaires
# ---------------------------------------------------------------------------
def _tronquer(texte: str, limite: int) -> str:
    """Tronque proprement un texte à ``limite`` caractères."""
    if len(texte) <= limite:
        return texte
    return texte[:limite].rsplit(" ", 1)[0] + " […]"


def _liste_de_textes(valeur: Any) -> list[str]:
    """Normalise une valeur LLM en liste de chaînes non vides."""
    if valeur is None:
        return []
    if isinstance(valeur, str):
        valeur = [valeur]
    if not isinstance(valeur, (list, tuple)):
        return []
    resultat: list[str] = []
    for element in valeur:
        texte = str(element).strip()
        if texte:
            resultat.append(texte)
    return resultat


def _texte_ou_none(valeur: Any) -> str | None:
    """Convertit une valeur optionnelle en chaîne ou ``None``."""
    if valeur is None:
        return None
    texte = str(valeur).strip()
    return texte or None


def parse_json_object(texte: str, defaut: dict[str, Any] | None = None) -> dict:
    """Extrait un objet JSON d'une réponse LLM.

    Gère les fences Markdown (`` ```json ... ``` ``) et le texte parasite
    autour de l'objet. Retourne ``defaut`` si aucun JSON exploitable n'est
    trouvé.
    """
    defaut = defaut or {}
    if not texte:
        return defaut

    nettoye = texte.strip()
    nettoye = re.sub(r"^```(?:json)?\s*", "", nettoye, flags=re.IGNORECASE)
    nettoye = re.sub(r"\s*```$", "", nettoye)

    candidats = [nettoye]
    debut, fin = nettoye.find("{"), nettoye.rfind("}")
    if debut != -1 and fin > debut:
        candidats.append(nettoye[debut : fin + 1])

    for candidat in candidats:
        try:
            valeur = json.loads(candidat)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(valeur, dict):
            return valeur

    LOGGER.warning("Réponse JSON illisible : %.300s", texte)
    return defaut


def normaliser_verification(donnees: Any) -> dict[str, Any]:
    """Garantit la forme attendue des données du vérificateur."""
    if not isinstance(donnees, dict):
        donnees = {}

    incoherences: list[dict[str, str]] = []
    for element in donnees.get("incoherences") or []:
        if isinstance(element, dict):
            incoherences.append(
                {
                    "type": str(element.get("type", "incoherence")).strip(),
                    "description": str(element.get("description", "")).strip(),
                    "extrait": str(element.get("extrait", "")).strip(),
                    "gravite": str(element.get("gravite", "moyenne")).lower(),
                }
            )
        elif isinstance(element, str) and element.strip():
            incoherences.append(
                {
                    "type": "incoherence",
                    "description": element.strip(),
                    "extrait": "",
                    "gravite": "moyenne",
                }
            )

    try:
        score = round(float(donnees.get("score_coherence", 0)))
    except (TypeError, ValueError):
        score = 0

    return {
        "incoherences": incoherences,
        "informations_manquantes": _liste_de_textes(
            donnees.get("informations_manquantes")
        ),
        "score_coherence": max(0, min(100, score)),
        "commentaire": str(donnees.get("commentaire", "")).strip(),
    }


def normaliser_structure(donnees: Any) -> dict[str, Any]:
    """Garantit la forme attendue des données du structureur."""
    if not isinstance(donnees, dict):
        donnees = {}

    sections: list[dict[str, Any]] = []
    for section in donnees.get("sections") or []:
        if isinstance(section, dict):
            sections.append(
                {
                    "titre": str(section.get("titre", "")).strip(),
                    "contenu": str(section.get("contenu", "")).strip(),
                    "points_cles": _liste_de_textes(section.get("points_cles")),
                }
            )
        elif isinstance(section, str) and section.strip():
            sections.append(
                {"titre": "", "contenu": section.strip(), "points_cles": []}
            )

    entites_brutes = donnees.get("entites")
    if not isinstance(entites_brutes, dict):
        entites_brutes = {}

    actions: list[dict[str, str | None]] = []
    for action in donnees.get("actions") or []:
        if isinstance(action, dict):
            libelle = str(action.get("action", "")).strip()
            if not libelle:
                continue
            actions.append(
                {
                    "action": libelle,
                    "responsable": _texte_ou_none(action.get("responsable")),
                    "echeance": _texte_ou_none(action.get("echeance")),
                }
            )
        elif isinstance(action, str) and action.strip():
            actions.append(
                {"action": action.strip(), "responsable": None, "echeance": None}
            )

    return {
        "titre": str(donnees.get("titre", "")).strip(),
        "resume": str(donnees.get("resume", "")).strip(),
        "sections": sections,
        "entites": {
            cle: _liste_de_textes(entites_brutes.get(cle))
            for cle in ("personnes", "organisations", "dates", "lieux", "montants")
        },
        "actions": actions,
        "mots_cles": _liste_de_textes(donnees.get("mots_cles")),
    }


def _verification_indisponible() -> dict[str, Any]:
    """Valeur de repli lorsque le vérificateur échoue."""
    return {
        "incoherences": [],
        "informations_manquantes": [],
        "score_coherence": 0,
        "commentaire": "Vérification indisponible (erreur de l'agent).",
    }


def _structure_indisponible() -> dict[str, Any]:
    """Valeur de repli lorsque le structureur échoue."""
    return normaliser_structure(
        {"resume": "Structuration indisponible (erreur de l'agent)."}
    )


# ---------------------------------------------------------------------------
# Client LLM
# ---------------------------------------------------------------------------
def build_llm(json_mode: bool = False) -> Any:
    """Construit le client ChatOpenAI configuré par l'environnement.

    :param json_mode: demande à OpenAI de garantir une réponse JSON.
    :raises ImproperlyConfigured: si ``OPENAI_API_KEY`` est absente.
    """
    if not settings.OPENAI_API_KEY:
        raise ImproperlyConfigured(
            "OPENAI_API_KEY est absente : renseignez-la dans le fichier .env."
        )

    llm = ChatOpenAI(
        model=settings.OPENAI_MODEL,
        api_key=settings.OPENAI_API_KEY,
        base_url=settings.OPENAI_BASE_URL or None,
        temperature=settings.OPENAI_TEMPERATURE,
        timeout=settings.OPENAI_TIMEOUT,
        max_retries=settings.OPENAI_MAX_RETRIES,
    )
    if json_mode:
        return llm.bind(response_format={"type": "json_object"})
    return llm


# ---------------------------------------------------------------------------
# Agents spécialisés
# ---------------------------------------------------------------------------
def agent_correcteur(texte: str, llm: Any | None = None) -> str:
    """Corrige l'orthographe et reformule sans modifier le sens."""
    chaine = CORRECTEUR_PROMPT | (llm or build_llm()) | StrOutputParser()
    texte_corrige = chaine.invoke({"texte": texte}).strip()
    if not texte_corrige:
        raise ValueError("Le correcteur a renvoyé une réponse vide.")
    return texte_corrige


def agent_verificateur(texte: str, llm: Any | None = None) -> dict[str, Any]:
    """Détecte contradictions, ambiguïtés et informations manquantes."""
    modele = llm or build_llm()
    try:
        # Le mode JSON d'OpenAI fiabilise fortement le parsing.
        chaine = (
            VERIFICATEUR_PROMPT
            | modele.bind(response_format={"type": "json_object"})
            | StrOutputParser()
        )
        reponse = chaine.invoke({"texte": texte})
    except Exception:  # certains modèles/endpoints ne supportent pas le mode JSON
        LOGGER.warning(
            "Mode JSON indisponible pour le vérificateur, second essai en texte libre.",
            exc_info=True,
        )
        chaine = VERIFICATEUR_PROMPT | modele | StrOutputParser()
        reponse = chaine.invoke({"texte": texte})

    return normaliser_verification(parse_json_object(reponse))


def agent_structureur(texte: str, llm: Any | None = None) -> dict[str, Any]:
    """Transforme le texte libre en JSON structuré et exploitable."""
    modele = llm or build_llm()
    try:
        chaine = (
            STRUCTUREUR_PROMPT
            | modele.bind(response_format={"type": "json_object"})
            | StrOutputParser()
        )
        reponse = chaine.invoke({"texte": texte})
    except Exception:
        LOGGER.warning(
            "Mode JSON indisponible pour le structureur, second essai en texte libre.",
            exc_info=True,
        )
        chaine = STRUCTUREUR_PROMPT | modele | StrOutputParser()
        reponse = chaine.invoke({"texte": texte})

    return normaliser_structure(parse_json_object(reponse))


def agent_synthetiseur(
    texte: str,
    structure: dict[str, Any],
    verification: dict[str, Any],
    llm: Any | None = None,
) -> str:
    """Rédige une synthèse Markdown à partir du document et des analyses."""
    chaine = SYNTHETISEUR_PROMPT | (llm or build_llm()) | StrOutputParser()
    synthese = chaine.invoke(
        {
            "texte": _tronquer(texte, _MAX_CHARS_SYNTHESE),
            "structure": json.dumps(structure, ensure_ascii=False),
            "verification": json.dumps(verification, ensure_ascii=False),
        }
    ).strip()
    if not synthese:
        raise ValueError("Le synthétiseur a renvoyé une réponse vide.")
    return synthese


# ---------------------------------------------------------------------------
# Superviseur
# ---------------------------------------------------------------------------
@dataclass
class TraceAgent:
    """Trace d'exécution d'un agent, stockée dans les métadonnées du résultat."""

    agent: str
    statut: str  # "succes" | "echec"
    duree_ms: int
    message: str = ""

    def vers_dict(self) -> dict[str, Any]:
        return asdict(self)


class SuperviseurDocument:
    """Coordonne les quatre agents spécialisés.

    Le superviseur applique la stratégie « best effort » : si un agent échoue
    (quota OpenAI, timeout, réponse invalide), l'étape suivante reçoit une
    valeur de repli et le traitement continue. L'erreur est conservée dans les
    métadonnées pour que l'interface puisse l'afficher.
    """

    def __init__(self, llm: Any | None = None, max_chars: int | None = None) -> None:
        self.llm = llm or build_llm()
        self.max_chars = max_chars or settings.DOCAGENT_MAX_CHARS
        self.traces: list[TraceAgent] = []

    def _executer(
        self,
        nom: str,
        fonction: Callable[..., Any],
        *args: Any,
        valeur_defaut: Any,
    ) -> Any:
        """Exécute un agent et enregistre sa trace, sans propager l'exception."""
        debut = time.perf_counter()
        try:
            resultat = fonction(*args)
        except Exception as exc:
            duree_ms = int((time.perf_counter() - debut) * 1000)
            self.traces.append(
                TraceAgent(nom, "echec", duree_ms, str(exc)[:500])
            )
            LOGGER.exception("Agent %s en échec après %s ms", nom, duree_ms)
            return valeur_defaut

        duree_ms = int((time.perf_counter() - debut) * 1000)
        self.traces.append(TraceAgent(nom, "succes", duree_ms))
        LOGGER.info("Agent %s terminé en %s ms", nom, duree_ms)
        return resultat

    def traiter(self, texte: str) -> dict[str, Any]:
        """Exécute le pipeline complet et retourne un dict prêt à sauvegarder."""
        debut = time.perf_counter()
        texte = (texte or "").strip()
        if not texte:
            raise ValueError("Impossible de traiter un document vide.")

        tronque = len(texte) > self.max_chars
        source = texte[: self.max_chars]
        self.traces = []

        # 1. Correction / reformulation.
        texte_corrige = self._executer(
            "correcteur",
            agent_correcteur,
            source,
            self.llm,
            valeur_defaut=source,
        )

        # 2. Vérification de la cohérence du texte corrigé.
        verification = self._executer(
            "verificateur",
            agent_verificateur,
            texte_corrige,
            self.llm,
            valeur_defaut=_verification_indisponible(),
        )

        # 3. Structuration en JSON.
        structure = self._executer(
            "structureur",
            agent_structureur,
            texte_corrige,
            self.llm,
            valeur_defaut=_structure_indisponible(),
        )

        # 4. Synthèse finale.
        synthese = self._executer(
            "synthetiseur",
            agent_synthetiseur,
            _tronquer(texte_corrige, _MAX_CHARS_SYNTHESE),
            structure,
            verification,
            self.llm,
            valeur_defaut="",
        )
        if not synthese:
            synthese = (
                "Synthèse indisponible : l'agent de synthèse n'a pas pu répondre."
            )

        duree_totale_ms = int((time.perf_counter() - debut) * 1000)

        return {
            "texte_corrige": texte_corrige,
            "synthese": synthese,
            "incoherences": verification["incoherences"],
            "informations_manquantes": verification["informations_manquantes"],
            "contenu_structure": {
                **structure,
                "score_coherence": verification["score_coherence"],
                "commentaire_verification": verification["commentaire"],
            },
            "metadonnees": {
                "modele": settings.OPENAI_MODEL,
                "agents": [trace.vers_dict() for trace in self.traces],
                "duree_totale_ms": duree_totale_ms,
                "longueur_source": len(texte),
                "longueur_traitee": len(source),
                "tronque": tronque,
            },
        }


def run_document_agents(texte: str, llm: Any | None = None) -> dict[str, Any]:
    """Point d'entrée de l'usine : exécute le pipeline multi-agents.

    :param texte: contenu brut du document.
    :param llm: client LangChain optionnel (injection pour les tests).
    :return: dictionnaire compatible avec ``ResultatTraitement``.
    """
    return SuperviseurDocument(llm=llm).traiter(texte)
