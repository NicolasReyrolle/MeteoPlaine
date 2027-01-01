# Fonctionnement du scoring MeteoPlaine

Ce document explique, de façon accessible, comment MeteoPlaine transforme des prévisions météorologiques numériques en un classement horaire des sites de parapente de plaine. Il reflète la logique implémentée dans `src/meteoplaine/score.py` (`ScoringConfig`).

> **Rappel :** ce scoring est un outil d’aide à la présélection. Il ne remplace jamais l’analyse météo complète du pilote, la lecture des balises, la vérification des espaces aériens (NOTAM) ni l’observation réelle sur site.

## 1. Modèles météorologiques utilisés

Pour chaque site et chaque heure de la fenêtre solaire (`Europe/Paris`), MeteoPlaine interroge 4 modèles via Open-Meteo :

| Modèle | Type | Rôle principal |
| :--- | :--- | :--- |
| `meteofrance_arome_france` | Méso-échelle (haute résolution) | Référence principale pour le vent, les rafales et le brouillard jusqu’à ~48 h |
| `icon_d2` | Méso-échelle (haute résolution) | Second modèle fin ; sert à confirmer AROME (brouillard, rafales, direction) |
| `ecmwf_ifs025` | Global | Fiabilité à moyen terme (`J+2`), tendance générale |
| `gfs_seamless` | Global | Tendance générale + **seule source** de hauteur de couche limite (`boundary_layer_height` / `pbl_m`) |

Les lignes entièrement vides (`null`) — fréquentes au-delà de 48 h pour AROME et ICON-D2 — sont ignorées et signalées comme `unavailable_models` (sans injecter de fausses valeurs nulles dans les moyennes).

## 2. Indicateurs calculés pour chaque heure

### Vent (`wind_score`, 0 à 100)
- **Vent moyen idéal** : entre `10` et `22 km/h` (`target_wind_min_kmh` .. `target_wind_max_kmh`) → note maximale (`100`).
- **Vent faible** (`< 10 km/h`) : note proportionnelle jusqu’à `72`.
- **Vent fort** (`> 22 km/h`) : pénalité de `-6` points par km/h au-dessus du seuil.
- **Écart rafales − vent** : facteur multiplicatif selon `max_gust_spread_kmh` (`14 km/h`).
- **Seuil d’alerte rafales** (`gust_warn_kmh = 26 km/h`) et **plafond dur** (`hard_max_gust_kmh = 32 km/h`) : pénalités progressives.

### Orientation (`sector_score`, 0 à 100)
- Compare la direction du vent aux secteurs déclarés pour le site (`primary`, `alt`, `tolerance`).
- Plus le vent est faible (`< 12 km/h`, `low_wind_dir_damping_kmh`), moins l’erreur de direction est sanctionnée.
- Si les 2 modèles méso-échelle sont simultanément à plus de `25°` hors secteur principal (`meso_off_primary_deg`), l’heure passe en `NO_GO` (`meso_both_off_sector`).

### Dispersion inter-modèles (`model_dispersion_penalty`)
- Mesure l’écart entre le vent le plus faible et le vent le plus fort des modèles disponibles.
- Au-delà de `8 km/h` d’écart, une pénalité multiplicative s’applique (plafonnée à `22 %`, `dispersion_penalty_max = 0.22`).

### Nuages bas et brouillard (`effective_low_cloud`)
- Si au moins 2 modèles méso-échelle (`fog_lock_min_models`) prévoient ≥ `85 %` de nuages bas (`fog_lock_threshold_pct`), la situation est **verrouillée en brouillard** (`fog_locked = True`).
- Dans ce cas, le dégagement optimiste éventuel de `gfs_seamless` est ignoré.
- Si la couverture effective atteint ≥ `92 %` (`fog_hard_threshold_pct`), `fog_hard = True` → `NO_GO`.

### Rafales effectives (`effective_gusts`)
- Si les 2 modèles méso-échelle confirment des rafales raisonnables mais que `gfs_seamless` affiche un pic isolé au-dessus de `26` ou `32 km/h`, le pic GFS est ignoré (`gfs_gust_ignored = True`) afin d’éviter de faux `NO_GO`.

### Marge de plafond par rapport au décollage (`compute_ceiling_clearance`)
- Estime la base nuageuse au-dessus du niveau de la mer à partir du niveau de condensation (LCL ≈ 125 × (T − Td)), avec repli sur `pbl_m` si `T`/`Td` sont absents :
  `marge = (model_elevation_m + hauteur_agl) − elevation_m`.
- `>= 100 m` (`ceiling_margin_ideal_m`) : neutre.
- `50 m ≤ marge < 100 m` : pénalité sur le score combiné, flag `ceiling_limit`, statut plafonné à `MARGINAL`.
- `< 50 m` (`ceiling_margin_marginal_m`) : `NO_GO`.
- Si `elevation_m` ou `model_elevation_m` est manquant, le contrôle reste neutre et un avertissement est affiché.

### Transition établie (`is_transition_established`)
- Vérifie qu’au moins `2` modèles (`transition_min_models`) atteignent ≥ `11 km/h` (`transition_wind_kmh`), dont au moins un modèle méso-échelle s’il est disponible.
- Vérifie également que la hauteur de couche limite (`pbl_m`) ne s’effondre pas (`curr_mean >= prev_mean × 0.9`, `transition_pbl_min_ratio`).
- **Exception de fin de journée** : si la PBL de l’heure précédente était déjà ≥ `400 m` (`transition_pbl_established_min_m`), une baisse est considérée comme le retrait normal de fin d’après-midi (contrôle neutre).
- Si `pbl_m` est indisponible (ex. absence de GFS), le contrôle PBL est neutre (`pbl_rising = None`).
- Si la transition n’est pas établie, le score aérologique subit un facteur `× 0.88` (`transition_aero_multiplier`).

### Scores agrégés (0 à 100)
1. **`aerology_score`** : `80 %` vent + `20 %` direction, puis pénalité de dispersion, puis pénalité de transition éventuelle.
2. **`visibility_score`** : pénalise les nuages bas effectifs et la pluie ; plafonné à `12` si `fog_locked`, mis à `0` si `fog_hard`.
3. **`combined_score`** : moyenne pondérée (`50 %` aérologie + `50 %` visibilité), multipliée par le facteur de couverture modèles (AROME absent : `-12 %`, 1 seul modèle : `× 0.80`, `low_confidence` : `× 0.88`), puis pénalités brouillard / plafond critique.
4. **`feasibility_score`** : `0.65 × combined_score + 0.35 × aerology_score`, moins une pénalité de temps de trajet (`0.08 pt/min`, plafonnée à `8.0 pt`).

## 3. Arbre de décision des statuts horaires

Chaque heure reçoit un seul statut, évalué dans l’ordre strict ci-dessous :

1. **`NO_GO`** (priorité `0`) si au moins une condition bloquante est vraie :
   - précipitations `max_precip >= 0.5 mm` ;
   - direction moyenne `< 15` (`min_dir_score`) ou `meso_both_off_sector` ;
   - `aerology_score < 30` (`min_aero_score`), ou `< 32` si transition non établie (`min_unestablished_aero`) ;
   - rafales excessives : `max_gust > 36 km/h` (`hard_max_gust_kmh + gust_hard_margin_kmh`), `median_gust > 32 km/h`, ou consensus de rafales `> 32 km/h` sur au moins 2 modèles ;
   - `fog_hard`, `visibility_score == 0`, ou `(fog_locked et cloud_eff >= 88 %)` ;
   - `ceiling_margin_critical` (marge plafond `< 50 m`).
2. **`SOUP_ONLY`** (priorité `1`) : brouillard verrouillé (`fog_locked`), mais `aerology_score >= 60` (potentiellement volable uniquement sous réserve de sortir au-dessus du stratus — exclu des recommandations par défaut sauf `--include-soup-only`).
3. **`NO_GO`** (filet de sécurité) : `combined_score < 25` (`min_combined_score`).
4. **`GO`** (priorité `3`) si **toutes** les conditions suivantes sont réunies :
   - pas de `fog_severe` ni de `ceiling_margin_low` ;
   - pas de `low_confidence` ;
   - `combined_score >= 65.0` ;
   - transition établie (`established == True`) ;
   - AROME présent (ou aucun modèle méso-échelle disponible à long terme, auquel cas un badge `CONFIANCE_REDUITE | SANS_MESO` est affiché) ;
   - `max_gust <= 26.0 km/h` (`gust_warn_kmh`).
5. **`MARGINAL`** (priorité `2`) : créneau **potentiellement volable mais à vérifier / avec prudence**, lorsqu’aucune condition bloquante de `NO_GO` n’est déclenchée mais qu’au moins un critère de `GO` manque.

## 4. Comprendre le statut `MARGINAL` et ses raisons (`marginal_reasons`)

Le statut `MARGINAL` ne signifie pas « mauvais » : il signifie **« non bloquant, mais un ou plusieurs points empêchent un `GO` franc »**. Pour éviter l’effet « boîte noire », chaque heure `MARGINAL` expose une liste ordonnée `marginal_reasons` dans le JSON, affichée de façon concise en console (`--verbose` et recommandations) et dans le rendu HTML (`À vérifier : ...`).

Les causes **météo** sont toujours listées avant les causes de **fiabilité / données** :

| Code (`marginal_reasons`) | Libellé affiché | Catégorie | Déclencheur |
| :--- | :--- | :--- | :--- |
| `fog_severe` | `brouillard` | Météo | Brouillard verrouillé / sévère (`fog_locked` ou `fog_hard`) non bloqué en `NO_GO` |
| `ceiling_margin_low` | `plafond limite` | Météo | Marge de plafond entre `50 m` et `100 m` au-dessus du décollage |
| `gust_warn` | `rafales` | Météo | Rafales effectives `> 26 km/h` (mais sous les seuils `NO_GO`) |
| `combined_below_go` | `score<65` | Météo | Score combiné entre `25` et `64.9` |
| `transition_unestablished` | `transition non établie` | Météo | Transition vent / PBL insuffisamment confirmée |
| `low_confidence` | `confiance faible` | Fiabilité / données | Au moins 2 modèles attendus en erreur ou absents (`low_conf_max_failed_models`) |
| `arome_missing` | `AROME absent` | Fiabilité / données | `meteofrance_arome_france` manquant alors qu’un autre modèle méso-échelle reste présent |

Lorsque le statut est `GO`, `SOUP_ONLY` ou `NO_GO`, `marginal_reasons` vaut toujours `[]`.

## 5. Regroupement en créneaux et classement des sites

- Les heures volables consécutives (`GO`, `MARGINAL`, et `SOUP_ONLY` si `--include-soup-only`) sont fusionnées en fenêtres horaires (`merge_flyable_windows`). Chaque fenêtre agrège aussi les `marginal_reasons` rencontrées sur ses heures `MARGINAL`.
- Les sites sont répartis en 5 catégories (`_classify_site` dans `src/meteoplaine/_output.py`) :
  1. **Recommandés** : au moins une fenêtre dégagée d’au moins `2 h` (`min_clear_window_hours`).
  2. **Créneaux isolés / à confirmer** : fenêtre dégagée de moins de `2 h`.
  3. **Plafond limite uniquement** : créneaux volables uniquement sous plafond limite (`ceiling_limit`).
  4. **Sous plafond / brouillard uniquement** : créneaux `SOUP_ONLY` ou `fog_locked`.
  5. **Données incomplètes (non classés)** : `low_confidence == True`.
- Le tri privilégie : meilleur statut (`GO > MARGINAL > SOUP_ONLY`), présence d’une fenêtre dégagée, `feasibility_score`, `combined_score`, `aerology_score`, puis temps de trajet le plus court.

## 6. Ajuster les paramètres en ligne de commande

La plupart des seuils de `ScoringConfig` peuvent être ajustés via `meteoplaine-score` (voir `meteoplaine-score --help`), par exemple :

- `--gust-warn`, `--hard-max-gust`, `--gust-consensus-threshold`
- `--fog-lock-pct`, `--fog-hard-pct`, `--fog-mult`
- `--ceiling-margin-ideal`, `--ceiling-margin-marginal`
- `--transition-wind`, `--transition-pbl-min-ratio`, `--transition-pbl-established-min-m`
- `--drive-penalty-per-min`, `--drive-penalty-cap`
- `--include-soup-only`
