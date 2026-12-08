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

FastAPI · SQLAlchemy 2 · Jinja2 · SQLite en développement (PostgreSQL en production) · bcrypt · sessions signées

## Lancer le projet (Windows / PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

python -m app.seed                      # (optionnel) 15 annonces de démo
uvicorn app.main:app --reload --port 8010
```

Ouvrir http://127.0.0.1:8010. Compte de démo : `demo@tamanpro.ma` / `demo1234`.

## Estimation du prix (IA)

**Régression linéaire** (ridge) sur le logarithme du prix, entraînée sur `cars_dataframe(in).csv` (~64 000 annonces exploitables après nettoyage). Chaque caractéristique multiplie le prix par un facteur fixe (ex. Dacia ×0,72, boîte automatique ×1,08 par rapport à la moyenne). Le code est dans `app/pricing/` et les coefficients dans `app/pricing/model/linear_model.json`.

```powershell
python -m app.pricing.train                   # réentraîner (≈ 10 s), ou : python -m app.pricing.train autre.csv
```

- **Colonnes du modèle** : année et kilométrage (avec leur carré), puissance fiscale, première main, plus une colonne 0/1 par marque, modèle, carburant, boîte, état et ville. Une marque, un modèle (moins de 5 annonces) ou une ville (moins de 20) inconnus sont simplement ignorés : un modèle inconnu est estimé à partir de sa marque.
- **Fourchette** : écarts réellement observés entre prix et estimation (15ᵉ et 85ᵉ centiles), plus larges quand la fiabilité est faible.

- **Caractéristiques utilisées** : marque, modèle, année, kilométrage, carburant, boîte, puissance fiscale, état, première main, ville.
- **Pas encore utilisées** : couleur, carrosserie et puissance (ch). Elles sont saisies et enregistrées avec l'annonce, mais le CSV ne contient pas ces colonnes. Si un futur CSV contient `Color`, `Body Type` ou `Horsepower`, le script d'entraînement les prend en compte automatiquement.
- **Précision** (sur 15 % des données gardées de côté) : erreur médiane de 11 %, 74 % des estimations à moins de 20 % du prix réel. La fourchette affichée contient le vrai prix dans environ 70 % des cas. Le détail est dans `app/pricing/model/linear_model.json` (`metrics`).

## Alertes de prix

**Acheteurs** : bouton « 🔔 Suivre le prix » sur une annonce ; une notification arrive quand le vendeur change son prix.

**Vendeurs — conseils de prix d'après le marché** : après chaque scrape, lancer

```powershell
python -m app.market.refresh              # ou double-clic sur actualiser-marche.cmd
python -m app.market.refresh --dry-run    # simulation : affiche les alertes sans rien écrire
```

1. **Import** du CSV du scraper dans `market_ads`, avec la date de chaque prix (doublons et prix hors 10 000 – 5 000 000 MAD écartés).
2. **Prix du marché** sur les 30 jours qui précèdent le dernier scrape, par type de voiture (modèle + tranche de 3 ans, sinon modèle, sinon marque ; 15 annonces minimum), enregistré dans `market_snapshots`. L'évolution compare aux 30 jours précédents, en rapport prix réel / estimation du modèle pour ne pas confondre « plus de voitures récentes cette semaine » et « hausse du marché ».
3. **Prix du marché de chaque annonce en ligne** : prix médian d'au moins 5 annonces comparables (même modèle, année ±1, kilométrage proche) ; sinon estimation du modèle corrigée par le marché du même modèle (jamais de la marque seule).
4. **Alerte au vendeur** si son prix est hors de la fourchette habituelle **et** à 10 % ou plus du prix du marché ; au plus une fois tous les 14 jours, puis seulement si l'écart grandit de 5 points. L'évolution du marché est mentionnée quand elle dépasse 5 % sur 30 jours.

Le vendeur voit l'alerte dans « Alertes » (compteur dans l'en-tête) avec deux choix : **Ajuster** (formulaire pré-rempli, rien n'est changé sans son accord) ou **Garder mon prix**. Sa page d'annonce affiche aussi le prix du marché. Seuils dans `app/market/analysis.py`.

Pour un suivi hebdomadaire automatique : Planificateur de tâches Windows → lancer `scrap\scrape_marketplaces.py` puis `actualiser-marche.cmd`.

## Tests

```powershell
pip install -r requirements-dev.txt
pytest
```

## Configuration (variables d'environnement)

| Variable | Défaut | Rôle |
|---|---|---|
| `DATABASE_URL` | `sqlite:///taman.db` | ex. `postgresql+psycopg://user:mdp@localhost/taman` (décommenter `psycopg` dans `requirements.txt`) |
| `SECRET_KEY` | générée dans `.secret_key` | clé de signature des sessions, **obligatoire en production** |
| `UPLOAD_DIR` | `uploads/` | dossier des photos |
| `HTTPS_ONLY` | `0` | mettre `1` en production (cookie de session envoyé uniquement en HTTPS) |

## Structure

```
app/
  main.py          application, middlewares, gestion des erreurs
  models.py        User, Listing, ListingPhoto
  forms.py         validation des formulaires
  search.py        filtres et recherche (partagés entre les pages et l'API)
  photos.py        upload (vérification du vrai format de l'image, 5 Mo max)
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
