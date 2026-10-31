# Taman Pro — Plateforme d'annonces auto (Phase 1)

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

Modèle **XGBoost** (gradient boosting) entraîné sur les deux CSV de `scrap/` pour prédire le log du prix : `cars_dataframe(in).csv` (~63 000 annonces, marché 2024) et `marketplace_listings.csv` (~16 000 annonces collectées par `scrap/` en 2026). L'année du marché fait partie des caractéristiques : le modèle apprend l'écart de prix entre les deux périodes et estime toujours au prix du marché le plus récent. Les annonces incohérentes sont retirées avant l'entraînement (année très éloignée des autres annonces du modèle, électrique pour un modèle thermique ou l'inverse) et un kilométrage sous 1 000 km sur une voiture de 2 ans ou plus devient inconnu (saisi en milliers). Le code est dans `app/pricing/` et le modèle entraîné dans `app/pricing/model/price_xgb.json`. L'ancien réseau de neurones (MLP) est conservé dans `pricing_mlp_backup/`.

```powershell
python -m app.pricing.train                   # réentraîner, ou : python -m app.pricing.train autre.csv autre_marketplace.csv
```

- **Caractéristiques utilisées** : marque, modèle, année, âge, année du marché, kilométrage, carburant, boîte, puissance fiscale (obligatoire pour estimer), état, première main.
- **Ville non utilisée** : à voiture égale, elle ne change le prix que de -2 à +4 %, et le modèle était un peu moins précis avec elle.
- **Pas encore utilisées** : couleur, carrosserie et puissance (ch). Elles sont saisies et enregistrées avec l'annonce, mais le CSV ne contient pas ces colonnes. Si un futur CSV contient `Color`, `Body Type` ou `Horsepower`, le script d'entraînement les prend en compte automatiquement.
- **Fourchette** : écarts entre prix réels et estimés observés en validation, par groupe de voitures comparables (nombre d'annonces du même modèle : 0-4, 5-9, 10-19, 20-49, 50-199, 200+ ; et âge : 0-9, 10-19, 20+ ans). Elle est étroite pour un modèle courant et récent (environ ±12 %) et large pour un modèle rare ou ancien.
- **Précision** (sur 15 % des données gardées de côté) : erreur médiane de 8,9 % (8,8 % sur le marché 2024, 9,4 % sur les annonces 2026), 80 % des estimations à moins de 20 % du prix réel. La fourchette affichée contient le vrai prix dans environ 70 % des cas. Le détail est dans `app/pricing/model/meta.json`.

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
