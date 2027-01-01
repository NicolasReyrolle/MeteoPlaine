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
│       ├── run.py           # Commande unifiée fetch+score (meteoplaine-run)
│       ├── render_html.py   # Génération HTML statique mobile-first (meteoplaine-render)
│       └── templates/
│           └── index.html.j2 # Template Jinja2 autonome
├── forecasts/               # Prévisions mises en cache (ignorées par Git)
└── tests/
    ├── fixtures/
    │   └── flights/         # Journal de vols, snapshots figés et README dédié
    ├── test_fetch.py        # Tests unitaires batching / retry / concurrence
    ├── test_flight_journal.py   # Validation terrain hors ligne
    ├── test_integration_live.py # Test réseau optionnel (RUN_LIVE_TESTS=1)
    ├── test_render_html.py  # Tests unitaires du rendu HTML
    └── test_score.py        # Tests unitaires (unittest / compatible pytest)
```

## Installation

Python 3.11+ recommandé (bibliothèque standard + `certifi` pour les certificats SSL + `Jinja2` pour le rendu HTML) :

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Pour installer le package en mode éditable (et disposer des commandes `meteoplaine-run` / `meteoplaine-fetch` / `meteoplaine-score` / `meteoplaine-render`) :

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

# Dans 2 jours
meteoplaine-run --date D+2

# Date explicite
meteoplaine-run --date 2026-12-20
```

Le fetch n'est déclenché que si le fichier `forecasts/meteo_plaine_<date>.json` est absent ou plus vieux que 3 heures. Pour forcer un re-fetch : `--max-age 0`.

Options principales :

- `--date DATE` : date cible (`YYYY-MM-DD`, `today`, `tomorrow`, `D`, ou `D+N` comme `D+2` pour dans 2 jours, défaut `today`).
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

- `--date DATE` : date cible (`YYYY-MM-DD`, `today`, `tomorrow`, `D`, ou `D+N`).
- `--start 10` / `--end 17` : fenêtre horaire (fuseau `Europe/Paris`, défaut `10h-17h`).
- `--models ...` : liste des modèles Open-Meteo (`meteofrance_arome_france`, `icon_d2`, `ecmwf_ifs025`, `gfs_seamless`).
- `--sites-file PATH` : chemin vers le fichier de sites (défaut `sites-parapente.json` à la racine du dépôt).
- `--max-drive MIN` : filtre sur le temps de trajet maximal.
- `--batch-size N` : nombre de sites par requête batch Open-Meteo (défaut `30`).
- `--max-workers N` : nombre maximal de requêtes concurrentes (défaut `4`).
- `--timeout SEC` / `--retries N` / `--backoff SEC` : timeout HTTP, retry et backoff exponentiel (défauts `20s`, `3`, `1s`).
- `-o / --output PATH` : chemin du JSON de sortie (défaut `meteo_plaine_<date>.json`).

Options de `meteoplaine-score` :

- `--verbose` : détail horaire complet par site (inclut désormais les raisons expliquant pourquoi une heure est `MARGINAL`).
- `-o / --output PATH` : export des scores détaillés en JSON (inclut `marginal_reasons` sur chaque heure et fenêtre).
- `--end-hour H` : borne supérieure exclusive sur l'heure.
- `--include-soup-only` : inclut les créneaux `SOUP_ONLY` dans les recommandations.
- `--fog-lock-pct`, `--fog-hard-pct`, `--fog-mult`, `--gust-warn`, `--hard-max-gust`, `--drive-penalty-per-min`, `--ceiling-margin-ideal`, `--ceiling-margin-marginal`, `--transition-pbl-min-ratio`, etc. : ajustement fin des paramètres de `ScoringConfig` (voir `meteoplaine-score --help`).

### Fonctionnement du scoring et statut `MARGINAL`

Le fonctionnement détaillé du scoring (modèles, vent, orientation, dispersion, brouillard, rafales, plafond, transition, scores combinés, arbre de décision des statuts et raisons `MARGINAL` météo vs fiabilité) est documenté dans [docs/scoring.md](docs/scoring.md).

### Marge de plafond par rapport au décollage

- `meteoplaine-fetch` enregistre l'altitude de la maille Open-Meteo (`model_elevation_m`) ainsi que `temperature_2m` et `dew_point_2m` (en plus de `boundary_layer_height` / `pbl_m`, exprimés en AGL par Open-Meteo).
- `meteoplaine-score` estime la base nuageuse relative au décollage via le niveau de condensation (LCL $\approx 125 \times (T - T_d)$, avec repli sur `pbl_m` si `T`/`Td` sont absents) :
  - `marge_deco_m = (model_elevation_m + hauteur_agl) - elevation_m`
  - `>= 100 m` (défaut `--ceiling-margin-ideal`) : neutre.
  - `50 m ≤ marge < 100 m` : pénalité sur le score combiné, statut plafonné à `MARGINAL`, flag `ceiling_limit` et classement dans la section `Plafond limite uniquement` (`PLAFOND_LIMITE`).
  - `< 50 m` (défaut `--ceiling-margin-marginal`) : `NO_GO`.
- **Rétrocompatibilité** : si `elevation_m` (sur un site) ou `model_elevation_m` (sur un modèle) est absent d'un fichier de prévision existant, le calcul reste neutre et un avertissement explicite indique quels sites ou modèles sont concernés.

### Disponibilité de `boundary_layer_height` (`pbl_m`)

- Dans les données Open-Meteo, seul `gfs_seamless` fournit actuellement `boundary_layer_height` (`pbl_m`) ; `meteofrance_arome_france`, `icon_d2` et `ecmwf_ifs025` renvoient `null`.
- Dans `is_transition_established`, la transition horaire vérifie que la hauteur moyenne de couche limite reste supérieure ou égale à `transition_pbl_min_ratio` fois celle de l'heure précédente (défaut `0.9`, soit une tolérance de baisse de `10 %`, configurable via `--transition-pbl-min-ratio`).
- Lorsque `pbl_m` est indisponible (ex. échec ou absence de `gfs_seamless`) ou à la première heure de la fenêtre :
  - le critère PBL reste neutre (non bloquant) : `pbl_rising` vaut `None` (et `pbl_available` vaut `False` si aucune valeur valide n'est présente sur l'heure) ;
  - les sites concernés sont listés dans `sites_missing_pbl` (`pbl_missing: true`) et un `[AVERTISSEMENT]` explicite est affiché en sortie console (ainsi que `NO_PBL` / `pbl=n/a` en `--verbose`).

### 3. Générer la page HTML locale (`meteoplaine-render`)

À partir d'un ou plusieurs fichiers JSON scorés (générés via `-o`), `meteoplaine-render` produit un fichier `index.html` autonome et mobile-first (4 onglets : `Aujourd'hui`, `Demain`, `J+2`, `Tous les sites`, bascule automatique à `Demain` à partir de 19h locale, thème clair/sombre auto, heures en `Europe/Paris`) :

```bash
# Exporter les scores des 3 jours
meteoplaine-run --date today -o forecasts/scored_today.json
meteoplaine-run --date tomorrow -o forecasts/scored_tomorrow.json
meteoplaine-run --date D+2 -o forecasts/scored_d2.json

# Générer index.html
meteoplaine-render \
  forecasts/scored_today.json \
  forecasts/scored_tomorrow.json \
  forecasts/scored_d2.json \
  -o forecasts/index.html

# Ouvrir dans le navigateur (macOS)
open forecasts/index.html
```

Options de `meteoplaine-render` :

- `inputs` : un ou plusieurs fichiers JSON scorés (classés automatiquement par date dans `Aujourd'hui` / `Demain` / `J+2`).
- `-o / --output PATH` : fichier HTML de sortie (défaut `index.html`).
- `--sites PATH` : catalogue JSON de référence pour l'onglet `Tous les sites` (défaut `sites-parapente.json`).
- `--reference-date YYYY-MM-DD` : date de référence pour mapper `Aujourd'hui` / `Demain` / `J+2` (utile pour tester d'anciennes prévisions ; défaut : date du jour `Europe/Paris`).
- `--include-soup-only` : inclut les créneaux `SOUP_ONLY` dans les résumés et le classement.

### 4. Publication quotidienne sur GitHub Pages

Le workflow [`.github/workflows/publish.yml`](.github/workflows/publish.yml) récupère, score et publie automatiquement les prévisions `J`, `J+1` et `J+2` sur GitHub Pages :

- **URL publiée** : https://nicolasreyrolle.github.io/MeteoPlaine/
- **Planification** : chaque jour à 8h00 et 19h00 heure de Paris (`Europe/Paris`), avec gestion automatique de l'heure d'été/hiver (double cron UTC + vérification de l'horaire planifié actif).
- **Déclenchement manuel** : disponible via `workflow_dispatch` dans l'onglet Actions.
- **Robustesse** : un échec ponctuel sur un modèle ou une journée (par ex. absence de modèles méso-échelle à `J+2`) n'empêche pas la publication des autres journées disponibles.

### 5. Lancer les tests

```bash
python -m unittest discover -s tests -v
# ou, avec les dépendances dev :
pytest

# Test d'intégration live Open-Meteo (optionnel)
RUN_LIVE_TESTS=1 PYTHONPATH=src python -m unittest tests/test_integration_live.py -v
```

La stratégie de validation sur les journées de vol réelles (journal de vols, snapshots figés, plan de backfill) est documentée dans [tests/fixtures/flights/README.md](tests/fixtures/flights/README.md).

## Améliorations et suivi des problèmes

Les améliorations prévues, anomalies et demandes d'évolution sont suivies dans les [issues GitHub du dépôt](https://github.com/NicolasReyrolle/MeteoPlaine/issues).

Toute anomalie, amélioration ou nouvelle demande doit être ouverte sous forme d'issue GitHub.

## Licence

MeteoPlaine est distribué sous licence [GNU AGPL v3.0 ou ultérieure](LICENSE).

La dépendance d'exécution `certifi` est sous MPL-2.0. `pywin32`, utilisé
uniquement pour le développement sous Windows, comporte plusieurs licences ;
ses propres fichiers de licence et notices s'appliquent à ses composants.
