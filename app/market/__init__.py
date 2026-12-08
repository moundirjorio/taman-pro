"""Suivi du marché : prix réels des annonces collectées par le scraper, comparés aux annonces du site.

data.py     lecture du CSV du scraper et historique daté dans MongoDB (collection market_ads)
analysis.py prix du marché par type de voiture, évolution sur 30 jours, contrôle des annonces
refresh.py  la commande à lancer après chaque scrape : python -m app.market.refresh
"""
