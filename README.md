# DocAgent — backend multi-agents d'analyse documentaire

DocAgent reçoit un document texte, le traite avec une usine de quatre agents
LangChain, puis expose le résultat via une API REST asynchrone.

| Objectif | Agent | Sortie |
|---|---|---|
| Analyser / corriger / reformuler | **Correcteur** | `texte_corrige` |
| Vérifier la cohérence | **Vérificateur** | `incoherences`, `informations_manquantes`, `score_coherence` |
| Structurer | **Structureur** | `contenu_structure` (JSON) |
| Synthétiser | **Synthétiseur** | `synthese` (Markdown) |

Le **Superviseur** (`documents/agents.py`) coordonne les agents, mesure leur
durée et applique une stratégie *best effort* : l'échec d'un agent n'annule pas
tout le traitement.

---

## 1. Architecture

```
Client web ──POST──► DRF ──► Document (PostgreSQL) ──► Celery (Redis)
                                                        │
                                                        ▼
                                              Usine LangChain multi-agents
                                                        │
                                                        ▼
                                   ResultatTraitement + ChunkDocument (pgvector)
                                                        │
Client web ──GET────► DRF ◄─────────────────────────────┘
```

```
DSNI/
├── docker-compose.yml            # PostgreSQL + pgvector, Redis
├── requirements.txt
├── .env.example                  # à copier en .env
├── manage.py
├── examples/
│   └── requete.json              # document d'exemple pour curl
├── agentdoc/                     # projet Django
│   ├── settings.py               # Postgres, DRF, Celery, OpenAI, CORS
│   ├── celery.py                 # application Celery
│   ├── urls.py
│   ├── asgi.py / wsgi.py
│   └── __init__.py               # expose celery_app
└── documents/                    # application métier
    ├── models.py                 # Document, ResultatTraitement, ChunkDocument
    ├── agents.py                 # 4 agents + Superviseur + run_document_agents()
    ├── tasks.py                  # process_document_task, index_document_chunks
    ├── serializers.py
    ├── views.py                  # DocumentViewSet + health check
    ├── urls.py
    ├── rag.py                    # découpage + embeddings (1536 dims)
    ├── admin.py
    ├── migrations/0001_initial.py
    └── tests/test_agents.py
```

---

## 2. Démarrage rapide

### Prérequis

- Python 3.11+ (testé avec Python 3.13 / Django 6.1)
- Docker + Docker Compose
- Une clé API OpenAI

### Étapes

```bash
# 1. Environnement Python
python -m venv venv
# Windows
venv\Scripts\activate
# Linux / macOS
source venv/bin/activate

pip install -r requirements.txt

# 2. Variables d'environnement
cp .env.example .env          # Windows : copy .env.example .env
# Éditer .env et renseigner OPENAI_API_KEY

# 3. PostgreSQL (pgvector) + Redis
docker compose up -d

# 4. Schéma de base (la migration active CREATE EXTENSION vector)
python manage.py migrate

# 5. API
python manage.py runserver

# 6. Worker Celery (autre terminal, venv activé)
# Windows :
celery -A agentdoc worker --loglevel=info --pool=solo
# Linux / macOS :
celery -A agentdoc worker --loglevel=info
```

> **Port PostgreSQL** : `docker-compose.yml` publie PostgreSQL sur `5433`
> (et non `5432`) pour cohabiter avec une installation locale. L'URL par
> défaut dans `.env.example` est donc
> `postgres://docagent:docagent@127.0.0.1:5433/docagent`.
>
> **Port Redis** : Redis est publié sur `6380` (et non `6379`) pour cohabiter
> avec un Redis déjà installé (par exemple dans WSL). Les URL par défaut sont
> donc `redis://127.0.0.1:6380/0` (broker) et `redis://127.0.0.1:6380/1`
> (résultats).

### Utiliser PostgreSQL local (Windows, sans Docker)

pgvector n'est pas inclus dans l'installeur PostgreSQL pour Windows. Pour
l'ajouter à un PostgreSQL 18 local :

1. Installer **Visual Studio Build Tools** avec la charge de travail
   « Développement Desktop en C++ » et le **Windows SDK** (ou Visual Studio
   Community avec ces composants).
2. Ouvrir un terminal **x64 Native Tools Command Prompt** en administrateur :

   ```bat
   set "PGROOT=C:\Program Files\PostgreSQL\18"
   cd %TEMP%
   git clone --branch v0.8.7 https://github.com/pgvector/pgvector.git
   cd pgvector
   nmake /F Makefile.win
   nmake /F Makefile.win install
   ```

3. Activer l'extension dans la base (opération unique, en tant que
   superutilisateur car pgvector n'est pas une extension « trusted ») :

   ```sql
   -- psql -U postgres -h 127.0.0.1 -d postgres
   CREATE ROLE docagent LOGIN PASSWORD 'docagent';
   CREATE DATABASE docagent OWNER docagent;
   \connect docagent
   CREATE EXTENSION vector;
   SELECT extversion FROM pg_extension WHERE extname = 'vector';
   ```

4. Pointer DocAgent vers le serveur local (port `5432`) dans `.env` :

   ```dotenv
   DATABASE_URL=postgres://docagent:docagent@127.0.0.1:5432/docagent
   ```

5. Appliquer les migrations :

   ```bash
   python manage.py migrate
   ```

Aucun redémarrage du service PostgreSQL n'est nécessaire : la bibliothèque
est chargée au premier `CREATE EXTENSION`.

Compte d'administration (facultatif) :

```bash
python manage.py createsuperuser
# http://127.0.0.1:8000/admin/
```

---

## 3. API REST

| Méthode | URL | Rôle |
|---|---|---|
| `POST` | `/api/documents/` | Crée un document et lance la tâche Celery |
| `GET` | `/api/documents/{id}/` | Statut + résultat complet |
| `GET` | `/api/documents/` | Liste paginée |
| `POST` | `/api/documents/{id}/relancer/` | Relance un traitement en échec |
| `GET` | `/api/health/` | Sonde base de données |

### Documentation Swagger / OpenAPI

| Ressource | URL | Rôle |
|---|---|---|
| Swagger UI | `http://127.0.0.1:8000/api/docs/` | Documentation interactive et essais d'appels |
| ReDoc | `http://127.0.0.1:8000/api/redoc/` | Documentation en lecture seule |
| Schéma OpenAPI | `http://127.0.0.1:8000/api/schema/` | Fichier YAML consommable par Swagger/Postman |

Pour générer le schéma dans un fichier et le valider :

```bash
python manage.py spectacular --file schema.yml --validate
```

Le schéma est aussi généré par `drf-spectacular`, configuré dans
`agentdoc/settings.py` (`DEFAULT_SCHEMA_CLASS` et `SPECTACULAR_SETTINGS`).

### Créer un document

```bash
curl -s -X POST http://127.0.0.1:8000/api/documents/ \
  -H "Content-Type: application/json" \
  --data-binary @examples/requete.json | python -m json.tool
```

PowerShell :

```powershell
Invoke-RestMethod -Method Post `
  -Uri http://127.0.0.1:8000/api/documents/ `
  -ContentType "application/json; charset=utf-8" `
  -InFile examples/requete.json | ConvertTo-Json -Depth 10
```

Réponse `201 Created` (traitement en cours) :

```json
{
  "id": 1,
  "titre": "Compte rendu de réunion - Lancement DocAgent",
  "statut": "en_attente",
  "statut_libelle": "En attente",
  "tache_id": "3f1c2a9e-...",
  "erreur": "",
  "cree_le": "2026-12-01T13:30:00+01:00",
  "resultat": null
}
```

### Suivre le traitement

```bash
curl -s http://127.0.0.1:8000/api/documents/1/ | python -m json.tool
```

Cycle de vie de `statut` : `en_attente` → `en_cours` → `termine` (ou `echec`,
avec le champ `erreur` renseigné).

Réponse une fois terminé (extrait) :

```json
{
  "id": 1,
  "statut": "termine",
  "resultat": {
    "texte_corrige": "La réunion de lancement du projet DocAgent s'est tenue...",
    "synthese": "## Synthèse\nLe lancement de DocAgent...",
    "incoherences": [
      {
        "type": "manque_de_contexte",
        "description": "La clé API OpenAI n'est pas disponible.",
        "extrait": "la clé API OpenAI n'est pas encore disponible",
        "gravite": "elevee"
      }
    ],
    "informations_manquantes": ["Nom du responsable de la démonstration"],
    "contenu_structure": {
      "titre": "Lancement du projet DocAgent",
      "resume": "Réunion de lancement du 12 mars 2026...",
      "sections": [
        {
          "titre": "Objectifs",
          "contenu": "Créer un assistant documentaire...",
          "points_cles": ["Analyse", "Correction", "Synthèse"]
        }
      ],
      "entites": {
        "personnes": ["Alice Martin", "Karim Benali", "Sofia Lopez"],
        "organisations": [],
        "dates": ["12 mars 2026", "14 mars 2026"],
        "lieux": [],
        "montants": ["500 euros"]
      },
      "actions": [
        {"action": "Terminer l'API", "responsable": "Karim", "echeance": "13 mars 2026"}
      ],
      "mots_cles": ["DocAgent", "hackathon", "IA"],
      "score_coherence": 88,
      "commentaire_verification": "Document globalement cohérent."
    },
    "metadonnees": {
      "modele": "gpt-4o-mini",
      "duree_totale_ms": 18420,
      "agents": [
        {"agent": "correcteur", "statut": "succes", "duree_ms": 4200, "message": ""}
      ],
      "tronque": false
    }
  }
}
```

### Intégration front-end

- `422` / `400` : document trop court (moins de 20 caractères) ou JSON invalide.
- `CORS_ALLOW_ALL_ORIGINS=True` en développement ; renseigner
  `CORS_ALLOWED_ORIGINS` en production.
- `CELERY_TASK_ALWAYS_EAGER=True` permet de tout exécuter dans le process Django
  (démo sans worker, au prix de la durée de la requête).

---

## 4. Variables d'environnement

| Variable | Défaut | Description |
|---|---|---|
| `DJANGO_SECRET_KEY` | clé de dev | Secret Django |
| `DJANGO_DEBUG` | `True` | Mode debug |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Hôtes autorisés |
| `CORS_ALLOW_ALL_ORIGINS` | `True` | Ouvre l'API à tous les fronts |
| `DATABASE_URL` | `postgres://docagent:docagent@127.0.0.1:5433/docagent` | PostgreSQL + pgvector |
| `CELERY_BROKER_URL` | `redis://127.0.0.1:6380/0` | Broker Celery |
| `CELERY_RESULT_BACKEND` | `redis://127.0.0.1:6380/1` | Backend de résultats |
| `OPENAI_API_KEY` | — | **Obligatoire** |
| `OPENAI_BASE_URL` | — (api.openai.com) | Endpoint compatible OpenAI (Gemini, OpenRouter…) |
| `OPENAI_MODEL` | `gpt-4o-mini` | Modèle de chat |
| `OPENAI_EMBEDDING_MODEL` | `text-embedding-3-small` | Modèle d'embedding (1536 dims) |
| `DOCAGENT_MAX_CHARS` | `50000` | Troncature d'entrée |
| `DOCAGENT_ENABLE_RAG` | `True` | Active l'indexation pgvector |
| `DOCAGENT_CHUNK_SIZE` | `1200` | Taille des chunks |
| `DOCAGENT_CHUNK_OVERLAP` | `150` | Chevauchement des chunks |

> **Fournisseur compatible OpenAI** : renseigner `OPENAI_BASE_URL` pour utiliser
> Gemini, OpenRouter, Groq, etc. Exemple avec Gemini :
> `OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/` et
> `OPENAI_MODEL=gemini-4-hydrogen`. Les embeddings `text-embedding-3-small`
> n'existant pas chez Gemini, mettre `DOCAGENT_ENABLE_RAG=False` (le RAG est
> optionnel et n'affecte pas le traitement principal).

---

## 5. Choix techniques

- **Asynchrone** : la requête `POST` ne fait que créer le document et publier
  la tâche ; les appels OpenAI (plusieurs dizaines de secondes) se font dans
  Celery. `CELERY_TASK_PUBLISH_RETRY=False` évite de bloquer l'API si Redis est
  indisponible.
- **Robustesse** : chaque agent est exécuté isolément par le superviseur. Une
  erreur produit une valeur de repli et une trace (`metadonnees.agents`).
- **JSON fiable** : le vérificateur et le structureur utilisent le mode JSON
  d'OpenAI, avec repli en texte libre et parsing tolérant (fences Markdown,
  texte parasite).
- **pgvector** : `ChunkDocument.embedding` est un `VectorField(dimensions=1536)`
  avec index HNSW (distance cosinus), prêt pour la recherche sémantique.
- **Idempotence** : `process_document_task` ignore un document déjà terminé ;
  une relance manuelle réinitialise le statut.

---

## 6. Tests

Avec PostgreSQL démarré (le runner crée une base de test et applique la
migration pgvector) :

```bash
python manage.py test
```

Les tests de l'usine multi-agents (`documents/tests/test_agents.py`) utilisent
un LLM factice : ni clé OpenAI, ni réseau, ni Redis ne sont nécessaires.

---

## 7. Dépannage

| Symptôme | Cause / solution |
|---|---|
| `connection timeout expired` | `.env` absent : Django retombe sur le port `5433` (Docker). Créer `.env` et démarrer `docker compose up -d`. |
| `extension "vector" is not available` | Utiliser l'image `pgvector/pgvector` (fournie) et vérifier `docker compose up -d`. |
| `'VectorExtension' object has no attribute 'hints'` | pgvector 0.3.6 incompatible avec Django 6.1 ; la migration utilise `CreateExtension("vector")`. |
| Redis `6379` déjà utilisé | Le compose publie Redis sur `6380` ; adapter `CELERY_BROKER_URL` si besoin. |
| `OPENAI_API_KEY est absente` | Renseigner `.env`, redémarrer API et worker. |
| Document bloqué en `en_attente` | Worker Celery non démarré ou Redis injoignable. |
| `celery: command not found` | Activer le venv ; sous Windows ajouter `--pool=solo`. |
| Port 5433 déjà utilisé | Changer le mapping dans `docker-compose.yml` et `DATABASE_URL`. |
| `statut=echec` sans détail | Consulter `erreur` sur le document et les logs du worker. |
| Quota OpenAI dépassé | Le superviseur renvoie un résultat partiel ; relancer plus tard via `/relancer/`. |
