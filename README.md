# MeteoPlaine

Outil Python d'aide à la décision pour le parapente sur 28 sites de plaine et reliefs doux (France, Allemagne, Luxembourg, Belgique). Il récupère les prévisions horaires multi-modèles via Open-Meteo et calcule un classement prudent en intégrant le vent, les rafales, l'orientation des sites, le brouillard/plafond bas, la dispersion inter-modèles et le temps de trajet.

## Structure du projet

```text
MeteoPlaine/
├── pyproject.toml           # Métadonnées, scripts CLI, config ruff/pytest
├── requirements.txt         # Dépendances d'exécution
├── sites-parapente.json     # Référentiel des 28 sites
├── src/
│   └── meteoplaine/
│       ├── __init__.py
│       ├── fetch.py         # Téléchargement des prévisions Open-Meteo
│       ├── score.py         # Scoring horaire et recommandations
│       └── run.py           # Commande unifiée fetch+score (meteoplaine-run)
├── forecasts/               # Prévisions mises en cache (ignorées par Git)
└── tests/
    ├── fixtures/
    │   └── flights/         # Journal de vols, snapshots figés et README dédié
    ├── test_fetch.py        # Tests unitaires batching / retry / concurrence
    ├── test_flight_journal.py   # Validation terrain hors ligne
    ├── test_integration_live.py # Test réseau optionnel (RUN_LIVE_TESTS=1)
    └── test_score.py        # Tests unitaires (unittest / compatible pytest)
```

## Installation

Python 3.11+ recommandé (bibliothèque standard + `certifi` pour les certificats SSL) :

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Pour installer le package en mode éditable (et disposer des commandes `meteoplaine-run` / `meteoplaine-fetch` / `meteoplaine-score`) :

```bash
pip install -e .
```

Pour les outils de développement (`pytest`, `ruff`) :

```bash
pip install -e ".[dev]"
```

## Utilisation

### 1. Commande unifiée (usage courant)

```bash
# Aujourd'hui (défaut)
meteoplaine-run

# Demain
meteoplaine-run --date tomorrow

# Date explicite
meteoplaine-run --date 2026-12-20
```

Le fetch n'est déclenché que si le fichier `forecasts/meteo_plaine_<date>.json` est absent ou plus vieux que 3 heures. Pour forcer un re-fetch : `--max-age 0`.

Options principales :

- `--date DATE` : date cible (`YYYY-MM-DD`, `today` ou `tomorrow`, défaut `today`).
- `--max-age H` : re-fetch si le fichier est plus vieux que `H` heures (défaut `3`).
- `--forecasts-dir PATH` : répertoire de cache des prévisions (défaut `forecasts/`).
- `--max-drive MIN` : filtre sur le temps de trajet maximal.
- `--verbose` : détail horaire complet par site.
- `--include-soup-only` : inclut les créneaux `SOUP_ONLY` dans les recommandations.
- `-o / --output PATH` : export des scores détaillés en JSON.

### 2. Commandes séparées (tuning de paramètres)

Pour tester plusieurs jeux de paramètres de scoring sur un fichier déjà récupéré :

```bash
# Récupérer une fois
meteoplaine-fetch --date 2026-12-20 -o forecasts/meteo_plaine_2026-12-20.json

# Scorer avec différents paramètres
meteoplaine-score forecasts/meteo_plaine_2026-12-20.json --gust-warn 22
meteoplaine-score forecasts/meteo_plaine_2026-12-20.json --fog-lock-pct 80 --verbose
```

Options de `meteoplaine-fetch` :

- `--start 10` / `--end 17` : fenêtre horaire (fuseau `Europe/Paris`, défaut `10h-17h`).
- `--models ...` : liste des modèles Open-Meteo (`meteofrance_arome_france`, `icon_d2`, `ecmwf_ifs025`, `gfs_seamless`).
- `--sites-file PATH` : chemin vers le fichier de sites (défaut `sites-parapente.json` à la racine du dépôt).
- `--max-drive MIN` : filtre sur le temps de trajet maximal.
- `--batch-size N` : nombre de sites par requête batch Open-Meteo (défaut `30`).
- `--max-workers N` : nombre maximal de requêtes concurrentes (défaut `4`).
- `--timeout SEC` / `--retries N` / `--backoff SEC` : timeout HTTP, retry et backoff exponentiel (défauts `20s`, `3`, `1s`).
- `-o / --output PATH` : chemin du JSON de sortie (défaut `meteo_plaine_<date>.json`).

Options de `meteoplaine-score` :

- `--verbose` : détail horaire complet par site.
- `-o / --output PATH` : export des scores détaillés en JSON.
- `--end-hour H` : borne supérieure exclusive sur l'heure.
- `--include-soup-only` : inclut les créneaux `SOUP_ONLY` dans les recommandations.
- `--fog-lock-pct`, `--fog-hard-pct`, `--fog-mult`, `--gust-warn`, `--hard-max-gust`, `--drive-penalty-per-min`, etc. : ajustement fin des paramètres de `ScoringConfig` (voir `meteoplaine-score --help`).

### 3. Lancer les tests

```bash
python -m unittest discover -s tests -v
# ou, avec les dépendances dev :
pytest

# Test d'intégration live Open-Meteo (optionnel)
RUN_LIVE_TESTS=1 PYTHONPATH=src python -m unittest tests/test_integration_live.py -v
```

La stratégie de validation sur les journées de vol réelles (journal de vols, snapshots figés, plan de backfill) est documentée dans [tests/fixtures/flights/README.md](tests/fixtures/flights/README.md).

## Améliorations prévues

### Priorité haute — fiabilité et corrections de bugs

- [x] **Fiabiliser `meteoplaine.fetch`** : remplacer les 112 appels séquentiels (`28 × 4`) sans retry par des requêtes concurrentes bornées et/ou du batching Open-Meteo (multi-modèles / multi-coordonnées) avec retry et backoff exponentiel pour éliminer les timeouts SSL.
- [ ] **Valider les arguments CLI dans `meteoplaine.fetch`** : vérifier le format `--date` (`YYYY-MM-DD`) et `--start <= --end`.
- [ ] **Rendre `SOUP_ONLY` atteignable dans `score_hour`** : aujourd'hui, avec les valeurs par défaut (`fog_combined_multiplier=0.45`, `fog_vis_cap=12.0`, `visibility_penalty_weight=0.50`, `min_combined_score=25.0`), le test `combined < 25.0` → `NO_GO` est évalué avant `elif fog_locked and aerology_score >= 60.0: status = "SOUP_ONLY"`. Il faudrait un `aerology_score >= 99.1` (avec couverture complète et `cloud_eff < 88%`) pour atteindre `SOUP_ONLY`, ce qui rend `--include-soup-only` pratiquement inopérant.
- [ ] **Corriger la logique `PLAFOND_LIMITE` / `clear_hours` dans `summarize_site` et `print_recommendations`** : le tag `PLAFOND_LIMITE` est actuellement du code mort (affiché uniquement dans `recommended`, qui exige déjà `has_clear_window`). Séparer proprement les sites à plafond limite (non `fog_locked` mais `cloud_eff > 80%` ou `vis < 15`) des sites réellement verrouillés sous brouillard.

### Priorité moyenne — modèle de scoring et données

- [ ] **Traiter la disponibilité de `boundary_layer_height` (`pbl_m`)** : `meteofrance_arome_france`, `icon_d2` et `ecmwf_ifs025` renvoient `null` ; seul `gfs_seamless` fournit `pbl_m`. Documenter ou expliciter le rôle de GFS dans `is_transition_established` (qui passe silencieusement `pbl_rising = True` si GFS échoue, et autorise une baisse de 10 %).
- [ ] **Réévaluer la pénalité cumulée sur les rafales dans `wind_score`** : la multiplication entre l'écart vent/rafale et la rampe `gust_warn_kmh` fait tomber un 15/30 km/h à `29.4/100`, ce qui est peut-être trop sévère en conditions hivernales.
- [ ] **Aligner les scores `best_*` du JSON exporté** : `score_dataset` calcule `best_feasibility_score` / `best_combined_score` / `best_aerology_score` sur *toutes* les heures y compris `NO_GO`, ce qui peut diverger des valeurs affichées par `print_recommendations` (calculées sur les fenêtres volables).
- [ ] **Compter les modèles absents dans `low_confidence`** : dans `score_dataset`, un modèle omis des clés `forecasts` figure dans `missing_expected_models` mais n'est pas comptabilisé dans `failed_models` ni `low_confidence`.
- [ ] **Renseigner `elevation_m` dans `sites-parapente.json`** : le champ est déjà géré par `meteoplaine.fetch` mais absent des 28 fiches ; il sera utile pour intégrer la hauteur de plafond / base nuageuse par rapport au décollage.

### Structuration du projet Python

- [x] Initialiser le dépôt Git et ajouter `requirements.txt` ainsi qu'une configuration `pyproject.toml` (métadonnées, dépendances, `ruff`, `pytest`).
- [x] Réorganiser le code en package Python (`src/meteoplaine/`).
- [x] Ajouter une suite de tests unitaires couvrant `sector_score`, `wind_score`, `effective_low_cloud`, `score_hour`, `merge_flyable_windows` et `summarize_site`.
- [x] Nettoyer les détails mineurs (retour à la ligne en fin de `score.py`).
