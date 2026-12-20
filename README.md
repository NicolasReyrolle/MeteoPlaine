# MeteoPlaine

Outil Python d'aide à la décision pour le parapente sur 28 sites de plaine et reliefs doux (France, Allemagne, Luxembourg, Belgique). Il récupère les prévisions horaires multi-modèles via Open-Meteo et calcule un classement prudent en intégrant le vent, les rafales, l'orientation des sites, le brouillard/plafond bas, la dispersion inter-modèles et le temps de trajet.

## Structure du projet

- `sites-parapente.json` : référentiel des 28 sites (coordonnées, pays, `drive_min`, `sectors`, `official`, `xc_star`, `note`).
- `fetch_meteo_plaine.py` : téléchargement des prévisions horaires depuis Open-Meteo (`meteofrance_arome_france`, `icon_d2`, `ecmwf_ifs025`, `gfs_seamless`).
- `score_meteo_plaine.py` : scoring horaire, filtrage des créneaux clairs / plafonds limites / brouillard et affichage des recommandations.
- `meteo_plaine_YYYY-MM-DD.json` : fichiers de prévisions générés localement (ignorés par Git).

## Installation

Environnement Python 3 avec bibliothèque standard uniquement (`certifi` recommandé pour les certificats SSL) :

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install certifi
```

## Utilisation

### 1. Récupérer les prévisions

```bash
python fetch_meteo_plaine.py --date 2026-12-20
```

Options principales :

- `--start 10` / `--end 17` : fenêtre horaire (fuseau `Europe/Paris`, défaut `10h-17h`).
- `--models ...` : liste des modèles Open-Meteo.
- `--sites-file PATH` : chemin vers le fichier de sites (défaut `sites-parapente.json`).
- `--max-drive MIN` : filtre sur le temps de trajet maximal.
- `-o / --output PATH` : chemin du JSON de sortie (défaut `meteo_plaine_<date>.json`).

### 2. Scorer et classer les sites

```bash
python score_meteo_plaine.py meteo_plaine_2026-12-20.json
```

Options utiles :

- `--verbose` : détail horaire complet par site.
- `-o / --output PATH` : export des scores détaillés en JSON.
- `--end-hour H` : borne supérieure exclusive sur l'heure.
- `--include-soup-only` : inclut les créneaux `SOUP_ONLY` dans les recommandations.
- `--fog-lock-pct`, `--fog-hard-pct`, `--fog-mult`, `--gust-warn`, `--hard-max-gust`, `--drive-penalty-per-min`, etc. : ajustement fin des paramètres de `ScoringConfig` (voir `python score_meteo_plaine.py --help`).

## Améliorations prévues

### Priorité haute — fiabilité et corrections de bugs

- [ ] **Fiabiliser `fetch_meteo_plaine.py`** : remplacer les 112 appels séquentiels (`28 × 4`) sans retry par des requêtes concurrentes bornées et/ou du batching Open-Meteo (multi-modèles / multi-coordonnées) avec retry et backoff exponentiel pour éliminer les timeouts SSL.
- [ ] **Valider les arguments CLI dans `fetch_meteo_plaine.py`** : vérifier le format `--date` (`YYYY-MM-DD`) et `--start <= --end`.
- [ ] **Rendre `SOUP_ONLY` atteignable dans `score_hour`** : aujourd'hui, avec les valeurs par défaut (`fog_combined_multiplier=0.45`, `fog_vis_cap=12.0`, `visibility_penalty_weight=0.50`, `min_combined_score=25.0`), le test `combined < 25.0` → `NO_GO` est évalué avant `elif fog_locked and aerology_score >= 60.0: status = "SOUP_ONLY"`. Il faudrait un `aerology_score >= 99.1` (avec couverture complète et `cloud_eff < 88%`) pour atteindre `SOUP_ONLY`, ce qui rend `--include-soup-only` pratiquement inopérant.
- [ ] **Corriger la logique `PLAFOND_LIMITE` / `clear_hours` dans `summarize_site` et `print_recommendations`** : le tag `PLAFOND_LIMITE` est actuellement du code mort (affiché uniquement dans `recommended`, qui exige déjà `has_clear_window`). Séparer proprement les sites à plafond limite (non `fog_locked` mais `cloud_eff > 80%` ou `vis < 15`) des sites réellement verrouillés sous brouillard.

### Priorité moyenne — modèle de scoring et données

- [ ] **Traiter la disponibilité de `boundary_layer_height` (`pbl_m`)** : `meteofrance_arome_france`, `icon_d2` et `ecmwf_ifs025` renvoient `null` ; seul `gfs_seamless` fournit `pbl_m`. Documenter ou expliciter le rôle de GFS dans `is_transition_established` (qui passe silencieusement `pbl_rising = True` si GFS échoue, et autorise une baisse de 10 %).
- [ ] **Réévaluer la pénalité cumulée sur les rafales dans `wind_score`** : la multiplication entre l'écart vent/rafale et la rampe `gust_warn_kmh` fait tomber un 15/30 km/h à `29.4/100`, ce qui est peut-être trop sévère en conditions hivernales.
- [ ] **Aligner les scores `best_*` du JSON exporté** : `score_dataset` calcule `best_feasibility_score` / `best_combined_score` / `best_aerology_score` sur *toutes* les heures y compris `NO_GO`, ce qui peut diverger des valeurs affichées par `print_recommendations` (calculées sur les fenêtres volables).
- [ ] **Compter les modèles absents dans `low_confidence`** : dans `score_dataset`, un modèle omis des clés `forecasts` figure dans `missing_expected_models` mais n'est pas comptabilisé dans `failed_models` ni `low_confidence`.
- [ ] **Renseigner `elevation_m` dans `sites-parapente.json`** : le champ est déjà géré par `fetch_meteo_plaine.py` mais absent des 28 fiches ; il sera utile pour intégrer la hauteur de plafond / base nuageuse par rapport au décollage.

### Structuration du projet Python

- [ ] Initialiser le dépôt Git et ajouter une configuration `pyproject.toml` (métadonnées, dépendances, `ruff`, `pytest`).
- [ ] Réorganiser le code en package Python (`src/meteoplaine/`).
- [ ] Ajouter une suite de tests unitaires couvrant `sector_score`, `wind_score`, `effective_low_cloud`, `score_hour`, `merge_flyable_windows` et `summarize_site`.
- [ ] Nettoyer les détails mineurs (ex. retour à la ligne en fin de `score_meteo_plaine.py`).
