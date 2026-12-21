# Journal de vols & stratégie de tests d'intégration

Ce dossier rassemble les **retours terrain réels** et les **snapshots de prévisions figés** permettant de vérifier dans la durée que `meteoplaine.score` reste cohérent avec les conditions effectivement rencontrées en vol.

---

## Pourquoi séparer tests hors ligne et tests live ?

L'endpoint `/v1/forecast` d'Open-Meteo n'est pas une archive immuable : les runs changent avec le temps et les dates passées finissent par ne plus être servies. On distingue donc trois niveaux de tests :

| Niveau | Fichier | Réseau | Rôle |
| --- | --- | --- | --- |
| Unitaire | `tests/test_fetch.py`, `tests/test_score.py` | Non | Vérifie chaque fonction isolément (batching, retry, vent, secteurs, brouillard, fenêtres). |
| Régression "journal de vols" | `tests/test_flight_journal.py` | Non | Rejoue `score_dataset` sur des **snapshots figés** annotés avec les retours terrain. |
| Intégration live `fetch → score` | `tests/test_integration_live.py` | Oui (`RUN_LIVE_TESTS=1`) | Vérifie de bout en bout que l'API Open-Meteo répond et que `score_dataset` accepte le JSON réel. |

> **Nommage et `.gitignore`** : le `.gitignore` racine ignore `meteo_plaine_*.json`. Les snapshots versionnés ici sont donc nommés `YYYY-MM-DD.json`.

---

## Journées enregistrées

| Date | Site | Créneau | Retour terrain | Donnée | Constat modèle actuel |
| --- | --- | --- | --- | --- | --- |
| `2026-12-20` | `Klüsserath (S/SE)` | `12:00–15:00` | Volait plus ou moins entre 12h et 15h | `2026-12-20.json` (`forecast_snapshot`, 28 sites, 0 erreur) | `12:00 NO_GO` (`aero=30.4 < 32`, `trans=False`), `13:00 NO_GO` (brouillard verrouillé), `14:00 MARGINAL` (`aero=44.3`), `15:00 NO_GO` (brouillard verrouillé). Devance `Klüsserath (SW)` (`NO_GO` toute la journée). |
| `2026-12-12` | `Sion-Vaudémont (Colline de Sion)` | `11:00–13:00` | Faible avant 14h30 | `2026-12-12.json` (`forecast_snapshot`, 27 sites, 1 erreur) | `11:00–13:00 MARGINAL` (`aero` de `40.3` à `61.8`), pas de `GO`, pas de brouillard verrouillé. |
| `2026-12-12` | `Sion-Vaudémont (Colline de Sion)` | `14:00–15:00` | Plus fort et volable mais brouillard, impossible de décoller | `2026-12-12.json` (`forecast_snapshot`) | `14:00 NO_GO` (`aero=73.5`, `fog_lock=True`, `cloud=88.7%`), `15:00 NO_GO` (`aero=69.6`, `fog_lock=True`, `fog_hard=True`, `cloud=94.0%`). **Cas idéal pour calibrer `SOUP_ONLY`.** |
| `2026-11-28` | `Volmerange-les-Mines` | `12:00–17:00` | Très bien volé toute l'après-midi | `2026-11-28.json` (`historical_archive`, 28 sites, 0 erreur) | **#1** (`GO` à `10h`, `feas=63.6`). `11h–12h`, `15h` et `17h` `MARGINAL` (`17h` corrigé via `effective_gusts`, GFS `36.7` ignoré) ; `13h–14h` `NO_GO` (ICON `36.0–37.4` + ECMWF `33.5`) ; `16h` `NO_GO` (`aero=28.4`, `trans=False`). |
| `2026-11-14` | `Volmerange-les-Mines` | `12:00–17:00` | Très bien volé toute l'après-midi | `2026-11-14.json` (`historical_archive`, 28 sites, 0 erreur) | **#3** (`MARGINAL`, `feas=66.1`). `10h–17h` `MARGINAL` continu (zéro `NO_GO` : `17h` corrigé via `effective_gusts`, GFS `38.9` ignoré) ; aucun `GO` encore (`gust_max` ECMWF/AROME/ICON ou `aero` insuffisant). |
| `2026-10-31` | `Létanne` | `10:00–12:00` et `15:00–17:00` | Très bien volé avant midi, puis après 15h | `2026-10-31.json` (`historical_archive`, `08h–18h`, 28 sites, 0 erreur) | **#2** (`MARGINAL`, `feas=69.4`, `aero=63.6`, derrière `Volmerange` `GO`). **`08h–18h` entièrement `MARGINAL`** (zéro `NO_GO` : les pics GFS `37.1–51.8` du matin sont ignorés via `effective_gusts`). |
| `2026-10-31` | `Létanne` | `13:00–14:00` | Ne volait pas, trop faible (reprise vers 14h–15h) | `2026-10-31.json` (`historical_archive`) | `13:00–14:00 MARGINAL` (`aero=58.1` puis `63.6`, `feas=65.7` puis `69.4` — **meilleures heures du modèle sur la journée**, pas de `GO`). Les modèles prévoient `10.7–19.5 km/h` alors que le terrain était trop faible. |

*Note : le `2026-12-21` est volontairement exclu tant qu'il n'y a pas de retour terrain.*

---

## Analyse des prédictions vs terrain (5 journées)

Les 8 assertions de `journal.json` passent (0 faux `GO` critique, tous les sites volés classés dans le top 3), mais l'examen heure par heure met en évidence **trois biais systémiques très nets** :

1. **Sur-estimation des rafales par `gfs_seamless` *(traité sur la branche `fix/gfs-gust-overestimation` via `effective_gusts`)*** :
   - `2026-10-31` Létanne (`08h–11h`) : GFS annonce `37.1–51.8 km/h` alors qu'AROME (`18.7–23.0`) et ICON-D2 (`13.0–25.9`) sont laminaires → toute la matinée passe `NO_GO` à cause de `max_gust > 36.0` sur un seul modèle global.
   - `2026-11-14` Volmerange (`17h`) : GFS seul monte à `38.9` (`24.1–29.9` ailleurs) → `NO_GO` ; et `gust_max > 26` empêche tout passage en `GO` sur l'après-midi pourtant parfaite.
   - `2026-11-28` Volmerange (`10h` et `17h`) : GFS seul monte à `39.6` et `36.7` (`16.2–28.8` ailleurs) → `NO_GO`. (En revanche, à `13h–14h`, ICON-D2 `36.0–37.4` et ECMWF `33.5` dépassent aussi 32–36 km/h.)
2. **Effet de bord `pbl_m` (GFS uniquement) en fin d'après-midi** :
   - `2026-11-28` Volmerange (`16h`) : les 4 modèles ont un vent établi (`11.2–17.0`), `0%` nuage et `95.3%` d'orientation, mais la baisse normale de `pbl_m` GFS (`555 → 345 m`) bascule `trans=False`, ce qui multiplie l'aérologie par `0.88` (`36.7 → 28.4 < 30.0`) et déclenche un faux `NO_GO`.
3. **Le filtre anti-brouillard GFS fonctionne exactement comme prévu** :
   - `2026-12-12` Sion (`15h`) : GFS prévoit `5%` de nuages bas pendant qu'AROME (`90%`), ICON (`100%`) et ECMWF (`92%`) verrouillent le brouillard → `fog_locked=True` et `NO_GO`, conforme au terrain.

*Piste prioritaire de calibration* : baser le garde-fou dur sur les rafales (`max_gust > 36`) et la condition `GO` (`max_gust <= 26`) sur les **modèles méso-échelle + médiane** (en ignorant un pic isolé GFS non confirmé), et découpler la chute normale de `pbl_m` en fin d'après-midi d'une transition non établie.

---

## Format de `journal.json`

Chaque entrée décrit une observation terrain sur un site et une fenêtre horaire (bornes inclusives), ainsi que des **invariants métier** plutôt que des scores numériques exacts (pour ne pas casser les tests à chaque réglage de poids) :

- `id` : identifiant unique lisible.
- `date` : date au format `YYYY-MM-DD`.
- `forecast_file` : nom du snapshot dans ce dossier (ou `null` si en attente de récupération ; le test sera alors marqué `skipped`).
- `source` :
  - `"forecast_snapshot"` : prévision capturée par `meteoplaine.fetch` (le plus fidèle au réel).
  - `"historical_archive"` : données reconstituées via l'API archive / historical forecast (utile pour le backfill, mais à distinguer d'un vrai run opérationnel).
  - `"pending_backfill"` : retour terrain noté, données météo pas encore récupérées.
- `site` : nom exact tel qu'il apparaît dans `sites-parapente.json`.
- `window` : `["HH:00", "HH:00"]` (bornes inclusives).
- `observed` : `{ "flyable": bool, "quality": "good|marginal|weak|no_go", "conditions": [...], "note": "..." }`.
- `expect` (toutes les clés sont optionnelles) :
  - `any_hour_status_in` : au moins une heure de la fenêtre a l'un de ces statuts.
  - `all_hours_status_in` : toutes les heures de la fenêtre ont l'un de ces statuts.
  - `forbidden_statuses` : aucune heure de la fenêtre ne doit avoir l'un de ces statuts.
  - `expect_fog_locked` : `true` si au moins une heure doit détecter `fog_locked`, `false` sinon.
  - `min_aerology_score` : au moins une heure doit atteindre ce score d'aérologie.
  - `outranks` : liste de sites témoins que le site cible doit devancer au classement.
  - `max_rank` : rang maximal autorisé (1 = meilleur site du jour).

En cas d'échec, `test_flight_journal.py` distingue :
- **`[FAUX POSITIF CRITIQUE]`** : le modèle prédit `GO` alors que `observed.flyable` est `false` (risque sécurité).
- **`[À CALIBRER]`** : écart de sévérité ou de classement sur une journée volable / limite.

---

## Lancer les tests

```bash
# Tests unitaires + journal de vols (hors ligne)
.venv/bin/python -m unittest discover -s tests -v

# Uniquement le journal de vols
.venv/bin/python -m unittest tests/test_flight_journal.py -v

# Test d'intégration réseau live (2 sites, date du lendemain)
RUN_LIVE_TESTS=1 .venv/bin/python -m unittest tests/test_integration_live.py -v
```

---

## Plan d'évolution

### 1. Compléter les dates passées (`pending_backfill`)
- [x] Récupérer les données météo pour **`2026-11-28`**, **`2026-11-14`** et **`2026-10-31`** (`--start 8 --end 18` pour Létanne) via `meteoplaine.fetch` (4 lots, 0 erreur par journée, marquées `source: "historical_archive"`).
- [x] Affiner les attentes `expect` (`max_rank: 5` pour Volmerange les 14/11 et 28/11 et Létanne le 31/10).
- [ ] Ajouter à terme des assertions plus strictes (ex. `GO` pour Volmerange le 14/11 et Létanne le 31/10 matin) une fois le biais rafales GFS et le `pbl_m` de fin de journée corrigés.

### 2. Prendre l'habitude de figer les futures journées de vol
La veille ou le matin d'une sortie :
```bash
meteoplaine-fetch --date YYYY-MM-DD -o tests/fixtures/flights/YYYY-MM-DD.json
```
Optionnel : filtrer le snapshot pour ne garder que le(s) site(s) volé(s) et 2–3 sites témoins si le volume des fichiers JSON grossit trop dans Git.

Ajouter ensuite l'entrée correspondante dans `journal.json` après le vol.

### 3. Utiliser le journal pour guider les corrections de scoring
- [ ] **Rendre `SOUP_ONLY` atteignable** : le cas `2026-12-12-sion-apres-14h30-brouillard` (`aero=73.5`, `fog_lock=True`) est un cas d'école pour valider ce correctif.
- [ ] **Corriger `PLAFOND_LIMITE` / `clear_hours`** : ajouter un cas terrain avec plafond limite mais sans brouillard verrouillé.
- [ ] **Réévaluer `wind_score` et `pbl_m`** : comparer le comportement avant/après sur les journées `good` (`2026-11-28`, `2026-11-14`, `2026-10-31`) et `marginal` (`2026-12-20`).

### 4. Rapport de calibration (à partir de ~10–20 journées variées)
- [ ] Ajouter un petit script d'évaluation qui parcourt `journal.json` et affiche une matrice de confusion (concordants / faux `GO` / faux `NO_GO`) pour comparer objectivement deux configurations de `ScoringConfig` avant de modifier les défauts.
