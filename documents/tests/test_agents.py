"""Tests de l'usine multi-agents.

Ces tests ne nécessitent ni clé OpenAI, ni Redis, ni PostgreSQL : le LLM est
remplacé par un ``RunnableLambda`` qui renvoie des réponses préparées.
"""

import json

from django.test import SimpleTestCase
from langchain_core.runnables import RunnableLambda

from documents.agents import (
    VERIFICATEUR_PROMPT,
    normaliser_structure,
    normaliser_verification,
    parse_json_object,
    run_document_agents,
)
from documents.rag import decouper_texte
from documents.serializers import _titre_automatique

TEXTE_SOURCE = (
    "Le projet DocAgent doit analyser des documents. "
    "Il doit aussi corriger les fautes et produire une synthèse."
)


def faux_llm(reponses):
    """Construit un LLM factice qui consomme ``reponses`` dans l'ordre."""
    iterateur = iter(reponses)

    def repondre(_invite, **_kwargs):
        return next(iterateur)

    return RunnableLambda(repondre)


def llm_en_echec(_invite, **_kwargs):
    raise RuntimeError("Quota OpenAI dépassé")


class ParseJsonTests(SimpleTestCase):
    def test_json_brut(self):
        self.assertEqual(parse_json_object('{"a": 1}'), {"a": 1})

    def test_bloc_markdown(self):
        self.assertEqual(
            parse_json_object('```json\n{"a": 1}\n```'), {"a": 1}
        )

    def test_texte_autour(self):
        self.assertEqual(
            parse_json_object('Voici le résultat : {"a": 1} — merci.'),
            {"a": 1},
        )

    def test_reponse_invalide_retourne_le_defaut(self):
        self.assertEqual(
            parse_json_object("pas du json", {"defaut": True}),
            {"defaut": True},
        )

    def test_reponse_liste_est_ignoree(self):
        self.assertEqual(parse_json_object("[1, 2, 3]", {}), {})


class NormalisationTests(SimpleTestCase):
    def test_verification_clampe_le_score(self):
        resultat = normaliser_verification(
            {
                "incoherences": [{"type": "contradiction", "gravite": "élevée"}],
                "informations_manquantes": "une date",
                "score_coherence": 150,
            }
        )
        self.assertEqual(resultat["score_coherence"], 100)
        self.assertEqual(resultat["informations_manquantes"], ["une date"])
        self.assertEqual(resultat["incoherences"][0]["type"], "contradiction")

    def test_verification_valeur_non_dict(self):
        resultat = normaliser_verification(None)
        self.assertEqual(resultat["incoherences"], [])
        self.assertEqual(resultat["score_coherence"], 0)

    def test_structure_tolere_les_valeurs_partielles(self):
        resultat = normaliser_structure(
            {
                "sections": [{"titre": "Contexte"}],
                "actions": ["Relire le document"],
                "entites": {"personnes": ["Alice"]},
            }
        )
        self.assertEqual(resultat["sections"][0]["titre"], "Contexte")
        self.assertEqual(resultat["actions"][0]["action"], "Relire le document")
        self.assertEqual(resultat["entites"]["personnes"], ["Alice"])
        self.assertEqual(resultat["entites"]["lieux"], [])

    def test_prompt_verificateur_rend_les_accolades_json(self):
        messages = VERIFICATEUR_PROMPT.format_messages(texte="Bonjour")
        contenu = messages[0].content
        self.assertIn('"incoherences"', contenu)
        self.assertNotIn("{{", contenu)


class SuperviseurTests(SimpleTestCase):
    def test_pipeline_complet_avec_llm_factice(self):
        verification = {
            "incoherences": [
                {
                    "type": "ambiguite",
                    "description": "Le périmètre n'est pas défini.",
                    "extrait": "des documents",
                    "gravite": "moyenne",
                }
            ],
            "informations_manquantes": ["le public cible"],
            "score_coherence": 72,
            "commentaire": "Document globalement cohérent.",
        }
        structure = {
            "titre": "DocAgent",
            "resume": "Un assistant documentaire.",
            "sections": [
                {"titre": "Objectif", "contenu": "Analyser.", "points_cles": ["IA"]}
            ],
            "entites": {"personnes": [], "organisations": []},
            "actions": [{"action": "Définir le public", "responsable": None, "echeance": None}],
            "mots_cles": ["document", "IA"],
        }

        llm = faux_llm(
            [
                "Le projet DocAgent doit analyser des documents.",
                json.dumps(verification, ensure_ascii=False),
                json.dumps(structure, ensure_ascii=False),
                "## Synthèse\nDocAgent analyse les documents.",
            ]
        )

        with self.assertLogs("documents.agents", level="INFO"):
            resultat = run_document_agents(TEXTE_SOURCE, llm=llm)

        self.assertEqual(
            resultat["texte_corrige"],
            "Le projet DocAgent doit analyser des documents.",
        )
        self.assertEqual(len(resultat["incoherences"]), 1)
        self.assertEqual(resultat["informations_manquantes"], ["le public cible"])
        self.assertEqual(resultat["contenu_structure"]["score_coherence"], 72)
        self.assertEqual(resultat["contenu_structure"]["titre"], "DocAgent")
        self.assertTrue(resultat["synthese"].startswith("## Synthèse"))

        traces = resultat["metadonnees"]["agents"]
        self.assertEqual(len(traces), 4)
        self.assertTrue(all(trace["statut"] == "succes" for trace in traces))

    def test_best_effort_si_tous_les_agents_echouent(self):
        with self.assertLogs("documents.agents", level="ERROR"):
            resultat = run_document_agents(
                TEXTE_SOURCE, llm=RunnableLambda(llm_en_echec)
            )

        self.assertEqual(resultat["texte_corrige"], TEXTE_SOURCE)
        self.assertEqual(resultat["incoherences"], [])
        self.assertEqual(
            resultat["contenu_structure"]["commentaire_verification"],
            "Vérification indisponible (erreur de l'agent).",
        )
        self.assertIn("indisponible", resultat["synthese"].lower())

        traces = resultat["metadonnees"]["agents"]
        self.assertEqual(len(traces), 4)
        self.assertTrue(all(trace["statut"] == "echec" for trace in traces))


class ChunkingTests(SimpleTestCase):
    def test_decoupage_respecte_la_taille(self):
        texte = "DocAgent analyse et corrige les documents. " * 100
        morceaux = decouper_texte(texte, taille=200, chevauchement=20)

        self.assertGreater(len(morceaux), 1)
        self.assertTrue(all(len(morceau) <= 200 for morceau in morceaux))

    def test_texte_vide(self):
        self.assertEqual(decouper_texte("   "), [])


class TitreAutomatiqueTests(SimpleTestCase):
    def test_premiere_ligne(self):
        self.assertEqual(
            _titre_automatique("# Rapport annuel\n\nContenu..."),
            "Rapport annuel",
        )

    def test_fallback(self):
        self.assertEqual(_titre_automatique("   "), "Document sans titre")
