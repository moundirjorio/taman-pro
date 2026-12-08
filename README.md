# Taman Pro — Plateforme d'annonces auto (Phase 1)

### Interface automobile « Drive »

L’interface active utilise `app/static/css/drive.css` : accueil automobile panoramique, recherche compacte, catalogue avec filtres latéraux et vue grille/liste mémorisée dans le navigateur. Le visuel d’accueil généré est un véhicule conceptuel ; les annonces conservent leurs propres photos, ou affichent explicitement « Photo non fournie ». Les pages de connexion, d’estimation et de détail utilisent la même identité. Ouvrir http://127.0.0.1:8010 après lancement de `lancer-site.cmd` ; actualiser avec Ctrl+F5 pour recharger les styles.

## Refonte de l’interface — décembre 2026

Nouvelle identité bleu nuit et vert, navigation mobile, thèmes clair/sombre, cartes et formulaires harmonisés. La page `/estimation` permet une estimation sans inscription. La recherche accepte maintenant plusieurs mots répartis entre marque, modèle et titre, ainsi que le filtre `body_type`. La pagination est ramenée à la dernière page disponible.

Le code actuel utilise **MongoDB / Motor et GridFS** (les références SQLite/SQLAlchemy plus bas décrivent la version initiale). Installez les dépendances avec `python -m pip install -r requirements.txt`, configurez `MONGODB_URL`, puis lancez `python -m uvicorn app.main:app --reload --port 8010`.

Pour tester sans serveur MongoDB local, dans PowerShell :

```powershell
python -m pip install -r requirements-dev.txt
$env:TAMAN_TEST_MEMORY = "1"
python -m pytest -q
```

Ce mode utilise une base et un stockage de photos en mémoire : il vérifie les parcours applicatifs, mais ne valide pas la connexion Atlas ni les entrées/sorties GridFS réelles. Sans cette variable, les tests utilisent leur base MongoDB locale isolée habituelle.

Plateforme d'achat-vente de voitures d'occasion au Maroc. Cette version couvre la **Phase 1 — Fondations** du plan directeur : dépôt d'annonces, recherche avancée, comptes utilisateurs. Les modules IA (prix, assistant, matching) viendront se brancher dessus.

## Fonctionnalités

- **Comptes** : inscription, connexion et déconnexion, modification du profil et du mot de passe
- **Annonces** : dépôt avec jusqu'à 10 photos, modification, suppression, marquage « vendue »
- **Recherche** : texte libre et filtres (marque, ville, carburant, boîte, prix, année, kilométrage), tri, pagination
- **Page annonce** : galerie photo, caractéristiques, contact du vendeur par téléphone ou WhatsApp (réservé aux membres connectés), conseils anti-arnaque, annonces similaires
- **Mes annonces** : tableau de bord avec statistiques (annonces en ligne, vendues, vues)
- **Estimation IA du prix** : bouton « Estimer le prix » dans le formulaire de dépôt — prix estimé, fourchette probable, comparaison avec le prix saisi et bouton « Utiliser ce prix » (`POST /api/estimate`)
- **API JSON** en lecture : `GET /api/listings` et `GET /api/listings/{id}`, prête pour la future app React Native (documentation interactive sur `/docs`)
- **Mobile-first** : interface pensée d'abord pour le smartphone

## Stack

FastAPI · MongoDB Atlas (Motor, photos dans GridFS) · Jinja2 · bcrypt · sessions signées

## Lancer le projet (Windows / PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Connexion à la base : une ligne dans atlas-credentials.env (fichier ignoré par git)
#   MONGODB_URI=mongodb+srv://utilisateur:motdepasse@cluster.xxxxx.mongodb.net/
python -m app.seed                      # (optionnel) 15 annonces de démo
uvicorn app.main:app --reload --port 8010
```

Ouvrir http://127.0.0.1:8010. Compte de démo : `demo@tamanpro.ma` / `demo1234`.

## Estimation du prix (IA)

Modèles **LightGBM** (gradient boosting) entraînés sur les deux CSV de `scrap/` pour prédire le log du prix : `cars_dataframe(in).csv` (~60 000 annonces retenues, marché 2024) et `marketplace_listings.csv` (~16 000 annonces collectées par `scrap/` en 2026). L'année du marché fait partie des caractéristiques : le modèle apprend l'écart de prix entre les deux périodes et estime toujours au prix du marché le plus récent. Le code est dans `app/pricing/` et les modèles entraînés dans `app/pricing/model/`. Les anciens modèles sont conservés dans `pricing_xgboost_backup/`, `pricing_mlp_backup/` et `pricing_lightgbm_backup/`.

```powershell
python -m app.pricing.train                   # réentraîner (environ 5 minutes), ou : python -m app.pricing.train autre.csv autre_marketplace.csv
```

Chaque problème a sa solution, retenue parce qu'elle a gagné à l'essai sur des voitures jamais vues :

| Problème | Solution |
|---|---|
| Prix aberrants (prix d'appel, mensualités, `1 111 111`…) | Prix en centimes corrigés (`3 000 000` → 30 000 MAD), prix qu'aucune voiture comparable ne confirme écartés de l'entraînement, erreur de Huber étroite |
| Kilométrages impossibles | Deviennent inconnus plutôt que faux (`999 999`, 2 000 km sur une voiture de 15 ans) |
| Une même voiture sous plusieurs noms | Table de noms dans `features.py` : `Golf 7` → `Golf` (l'année distingue les générations), `19` → `R19`, marques en code (`73` → Abarth). Finitions reconnues : `C 220 d` → Classe C, `320d` → Série 3 |
| Prix illogiques | Plus de kilomètres ou d'âge ne rend jamais une voiture plus chère, plus de puissance jamais moins chère (règles imposées au modèle). L'année est remise en ordre à l'estimation jusqu'à 25 ans ; au-delà, une voiture de collection peut valoir plus qu'une récente |
| Modèle absent ou trop rare (moins de 5 annonces) | Modèle dédié, sans le nom du modèle, évalué sur des modèles entièrement cachés. Fiabilité toujours faible. Un nom qui ne fait que commencer comme un modèle connu reste inconnu (BMW « X » n'est pas traité comme un X1) |
| Marque absente des données ou « Autre » | Pas d'estimation : `POST /api/estimate` répond 422 avec un message |
| Champs facultatifs laissés vides | Le modèle s'entraîne sur chaque annonce avec et sans ces champs, et reste bon dans les deux cas |
| Fourchette trop étroite sur les voitures chères | Quantiles 15 et 85 pour la forme, calibrés sur les annonces 2026 pour que 70 % des prix réels y tombent |
| Fiabilité qui ne disait pas grand-chose | Haute, moyenne ou faible selon la largeur de la fourchette et le nombre d'annonces de la même voiture (modèle, carburant, boîte, à 2 ans près) |

- **Caractéristiques utilisées** : marque, modèle, année, âge, année du marché, kilométrage, carburant, boîte, puissance fiscale (obligatoire pour estimer), état, première main. En option : origine et équipements, acceptés par `POST /api/estimate` mais pas encore demandés dans le formulaire.
- **Essayé sans gain** : XGBoost, CatBoost, mélange de plusieurs modèles, prix des annonces comparables en entrée, nombre de portes.
- **Ville non utilisée** : à voiture égale, elle ne change le prix que de -2 à +4 %, et le modèle était un peu moins précis avec elle.
- **Pas encore utilisées** : couleur, carrosserie et puissance (ch). Elles sont saisies et enregistrées avec l'annonce, mais le CSV ne contient pas ces colonnes. Si un futur CSV contient `Color`, `Body Type` ou `Horsepower`, le script d'entraînement les prend en compte automatiquement.

**Précision** mesurée sur 2 319 voitures du marché 2026 mises de côté avant tout essai, sans doublon d'une voiture dans l'entraînement, aux prix tels que publiés. Ce sont des prix demandés, pas des prix de vente. Le modèle livré a ensuite été réentraîné sur toutes les annonces ; ses métriques de validation sont dans `app/pricing/model/meta.json`.

| | Formulaire actuel | Avec origine et équipements |
|---|---|---|
| Erreur médiane | 8,1 % | 7,4 % |
| Estimations à moins de 10 % du prix réel | 58,6 % | 60,6 % |
| Estimations à moins de 20 % du prix réel | 82,8 % | 84,0 % |
| Prix réel dans la fourchette | 72,2 % | 71,3 % |

| Fiabilité affichée | Part des estimations | Erreur médiane | À moins de 20 % du prix réel |
|---|---|---|---|
| Haute | 53 % | 6,2 % | 92,5 % |
| Moyenne | 34 % | 10,4 % | 79,3 % |
| Faible | 13 % | 19,7 % | 51,6 % |

Sur un modèle absent des données, l'erreur médiane est de 15,5 %. Les voitures de plus de 500 000 MAD restent les moins bien estimées : erreur médiane d'environ 22 %, en partie à cause de prix aberrants dans cette tranche.

## Alertes de prix

**Acheteurs** : bouton « 🔔 Suivre le prix » sur une annonce ; une notification arrive quand le vendeur change son prix.

**Vendeurs — conseils de prix d'après le marché** : après chaque scrape, lancer

```powershell
python -m app.market.refresh              # ou double-clic sur actualiser-marche.cmd
python -m app.market.refresh --dry-run    # simulation : affiche les alertes sans rien écrire
```

Le modèle LightGBM prend environ 30 ms par voiture : l'estimation de chaque annonce du marché est donc gardée dans `market_ads` et calculée une seule fois (refaite automatiquement après un réentraînement). Le premier lancement prend environ 8 minutes, les suivants seulement le temps d'estimer les nouvelles annonces. `--dry-run` n'enregistre rien, donc recalcule tout à chaque fois.

1. **Import** du CSV du scraper dans `market_ads`, avec la date de chaque prix (doublons et prix hors 10 000 – 5 000 000 MAD écartés).
2. **Prix du marché** sur les 30 jours qui précèdent le dernier scrape, par type de voiture (modèle + tranche de 3 ans, sinon modèle, sinon marque ; 15 annonces minimum), enregistré dans `market_snapshots`. L'évolution compare aux 30 jours précédents, en rapport prix réel / estimation du modèle pour ne pas confondre « plus de voitures récentes cette semaine » et « hausse du marché ».
3. **Prix du marché de chaque annonce en ligne** : prix médian d'au moins 5 annonces comparables (même modèle, année ±1, kilométrage proche) ; sinon estimation du modèle corrigée par le marché du même modèle (jamais de la marque seule).
4. **Alerte au vendeur** si son prix est hors de la fourchette habituelle **et** à 10 % ou plus du prix du marché ; au plus une fois tous les 14 jours, puis seulement si l'écart grandit de 5 points. L'évolution du marché est mentionnée quand elle dépasse 5 % sur 30 jours.

Le vendeur voit l'alerte dans « Alertes » (compteur dans l'en-tête) avec deux choix : **Ajuster** (formulaire pré-rempli, rien n'est changé sans son accord) ou **Garder mon prix**. Sa page d'annonce affiche aussi le prix du marché. Seuils dans `app/market/analysis.py`.

Pour un suivi hebdomadaire automatique : voir « Agent d'alertes » ci-dessous (`installer-planification.cmd`). Lancez aussi le scraper régulièrement (`scrap\scrape_marketplaces.py`) pour que le marché reste à jour.

### Recherches enregistrées (« Me prévenir »)

Après une recherche, le bouton **« 🔔 Me prévenir »** (aussi proposé quand une recherche ne donne rien) enregistre les critères. Un visiteur doit se connecter ou créer un compte : il revient ensuite directement sur la page de l'alerte. Zone au choix : **ma ville**, **ma région** (régions administratives, par défaut) ou **tout le Maroc**.

Dès qu'une annonce est publiée, modifiée (ex. baisse de prix) ou remise en ligne, elle est comparée aux recherches enregistrées (`app/saved_searches.py`) :
- **correspondance exacte** : tous les critères, dans la zone choisie ;
- **voiture proche** : au plus 2 écarts — prix ou kilométrage jusqu'à 10 % au-delà, année à 1 an près, autre ville de la région — chacun expliqué dans l'alerte. Marque, carburant, boîte, carrosserie et mots recherchés : aucun écart.

Une seule alerte par personne et par annonce. Une recherche dure 30 jours (prolongeable), 10 au plus par personne, gérées dans « Alertes ».

### Agent d'alertes par e-mail (gratuit)

L'agent (`app/agent/`) envoie à chaque utilisateur qui l'a demandé (« Mon compte » → Alertes par e-mail) **un seul e-mail groupant ses nouvelles alertes** : voitures pour ses recherches, prix modifiés sur les annonces qu'il suit, conseils de prix pour ses annonces. Envoi par **Gmail (SMTP), sans service payant** : environ 500 e-mails par jour, l'agent s'arrête à 450.

1. Créez un compte Gmail pour le site, activez la **validation en deux étapes**, puis créez un **mot de passe d'application** (Compte Google → Sécurité → Mots de passe des applications).
2. Copiez `email-credentials.example.env` en `email-credentials.env` (ignoré par Git) et remplissez l'adresse et ce mot de passe.
3. Testez : `envoyer-alertes.cmd --dry-run` (affiche les e-mails sans rien envoyer), puis `envoyer-alertes.cmd --test-to votre@adresse.com` (tout part à votre adresse, rien n'est marqué envoyé).
4. **Envoi immédiat :** dès qu'une alerte est créée (nouvelle annonce, prix modifié, annonce remise en ligne), le site envoie l'e-mail en tâche de fond, sans ralentir la page (`app/agent/instant.py`). Il revérifie toutes les 15 minutes pour les conseils de prix du marché et les envois échoués. Le site doit donc tourner pour que les e-mails partent. Journal : `logs\agent-alertes.log`. `EMAIL_INSTANT=0` désactive l'envoi depuis le site.
5. Double-cliquez sur **`installer-planification.cmd`** : il crée dans le Planificateur de tâches Windows le prix du marché (dimanche 22 h, journal `logs\marche.log`). `installer-planification.cmd --supprimer` retire la tâche.

Règles : seules les alertes **créées après l'activation** sont envoyées, chacune une seule fois, même si elles ont déjà été vues sur le site. Chaque e-mail contient un lien de désinscription en un clic. Une fois le site hébergé, mettez `SITE_URL` à son adresse.

## Offres payantes (plan Go-to-Market)

Gratuit pour les particuliers ; les professionnels paient pour l'audience (`app/billing.py`, page `/offres`) :

| Offre | Prix | Contenu |
|---|---|---|
| Particulier | gratuit | 3 annonces en ligne, estimation IA, alertes |
| Pro Essentiel | 990 MAD/mois | 15 annonces, badge « Garage vérifié » avec le nom du garage, statistiques de vues ; **1 mois d'essai gratuit**, une fois |
| Pro Plus | 1 990 MAD/mois | annonces illimitées, 5 annonces en vedette en continu, rapport de prix du stock (modèle d'IA) |
| Boost | 49 MAD / 7 jours | l'annonce passe en tête des résultats avec le badge « En vedette » |

**Paiement sans service payant :** le client choisit son offre sur le site et règle par virement, CashPlus / Wafacash ou en espèces. Un admin valide la demande dans **`/admin`** et l'offre s'active pour 30 jours. Sans renouvellement, le compte redevient gratuit et les annonces restent en ligne, mais aucune nouvelle annonce au-delà du quota. Un paiement en ligne (CMI) n'aura qu'à appeler `billing.activate()`. Coordonnées de paiement affichées aux clients : variable `TAMAN_PAYMENT_INFO`.

**Espace admin (`/admin`) :** demandes à valider, abonnés (prolonger de 30 jours, arrêter), et les indicateurs du plan de lancement face aux objectifs de fin du mois 3 : estimations (1 000), inscrits (200), annonces en ligne (300), Pros payants (5), plus le chiffre d'affaires du mois. Pour donner l'accès admin à un membre inscrit : `definir-admin.cmd moi@exemple.com` (`--liste`, `--retirer`).

**Espace Pro (`/pro/statistiques`) :** vues par jour sur 14 jours et par annonce sur 7 et 30 jours ; avec Pro Plus, le prix de chaque voiture face à l'estimation du modèle.

## Mise en ligne (GitHub + Render, gratuit)

Le code reste sur GitHub ; **Render** héberge le site et le redéploie à chaque push sur `main` (`render.yaml`). **GitHub Actions** lance les tests à chaque pull request (`.github/workflows/tests.yml`) et envoie les alertes par e-mail toutes les 30 minutes (`.github/workflows/alertes-email.yml`), car Render gratuit bloque l'envoi par SMTP.

1. **Atlas** → Network Access → autoriser `0.0.0.0/0` (Render et GitHub n'ont pas d'adresse fixe ; l'accès reste protégé par le mot de passe).
2. **Render** → New → Blueprint → choisir ce dépôt. Saisir `MONGODB_URL` (URI Atlas **avec** le nom de la base, ex. `…mongodb.net/taman_pro?retryWrites=true&w=majority`) et, si besoin, `TAMAN_PAYMENT_INFO`. `SECRET_KEY` est générée par Render.
3. **GitHub** → Settings → Secrets and variables → Actions : `MONGODB_URL`, `EMAIL_ADDRESS`, `EMAIL_APP_PASSWORD`, `SITE_URL` (adresse Render du site).
4. Fusionner dans `main` : Render déploie, les e-mails partent toutes les 30 minutes.

Limites de l'offre gratuite : le site s'endort après 15 minutes sans visite (environ une minute pour se réveiller) ; e-mails toutes les 30 minutes au lieu d'immédiatement. Le prix du marché (`actualiser-marche.cmd`) reste lancé depuis un PC, car il dépend du scraper.

## Tests

Les tests utilisent une base jetable sur un MongoDB **local** (jamais la base Atlas), supprimée à la fin :

```powershell
docker run -d -p 27017:27017 --name taman-mongo mongo   # ou MongoDB Community installé localement
pip install -r requirements-dev.txt
pytest
```

Autre serveur : `TEST_MONGODB_URL=mongodb://hôte:27017/taman_test`.

## Configuration (variables d'environnement)

| Variable | Défaut | Rôle |
|---|---|---|
| `MONGODB_URL` | lue dans `atlas-credentials.env`, sinon `mongodb://localhost:27017/taman_pro` | URI MongoDB complète, nom de base inclus ; prioritaire sur le fichier |
| `UPLOAD_DIR` | `uploads/` | anciennes photos locales, envoyées dans GridFS par `python -m app.migrate_photos` |
| `SECRET_KEY` | générée dans `.secret_key` | clé de signature des sessions, **obligatoire en production** |
| `HTTPS_ONLY` | `0` | mettre `1` en production (cookie de session envoyé uniquement en HTTPS) |
| `TAMAN_PAYMENT_INFO` | « Notre équipe vous appelle sous 24 h… » | coordonnées de paiement affichées aux clients (RIB, numéro CashPlus…) |

## Structure

```
app/
  main.py          application, middlewares, gestion des erreurs
  database.py      connexion MongoDB (Motor)
  models.py        schémas User, Listing, ListingPhoto
  forms.py         validation des formulaires
  search.py        filtres et recherche (partagés entre les pages et l'API)
  photos.py        upload vers GridFS (vérification du vrai format de l'image, 5 Mo max)
  security.py      mots de passe (bcrypt), CSRF, redirections sûres
  routers/         auth, listings, account, api
  templates/       pages HTML (Jinja2)
  static/          CSS, JS, images
tests/             tests de bout en bout (pytest)
```

## Sécurité en place

Mots de passe hachés avec bcrypt · jeton CSRF sur tous les formulaires · cookie de session `SameSite=Lax` · nouvelle session à chaque connexion · vérification du propriétaire avant toute modification · uploads validés par leur contenu et renommés aléatoirement · redirections `next` limitées au site.

## Prochaines étapes

- **Avant la mise en ligne** : migrations Alembic, limitation des tentatives de connexion, vérification de l'email et du téléphone, redimensionnement et compression des photos, stockage objet (S3 / MinIO)
- **Fonctionnalités** : favoris, messagerie interne, alertes de recherche
- **Phase 2** : afficher le badge « Bonne affaire / Prix juste / Trop cher » sur les cartes
