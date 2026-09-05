# VétoTarifs

Comparateur de tarifs vétérinaires en France — site statique généré programmatiquement.

**Production :** https://vetotarifs.fr

---

## Architecture

```
data/                          Données sources versionnées (~2 Mo)
  villes.json                  1038 villes avec coordonnées GPS
  actes.json                   15 actes vétérinaires
  cliniques_france.json        4021 cliniques : contacts, notes Google, tarifs
  cliniques_osm_france.json    Cartographie OpenStreetMap brute (source)

gabarits/                      Templates Jinja2
static/css/style.css           Feuille de style unique

scripts/
  generation.py                Génère les 14 745 pages ville × acte
  pages_annexes.py             Accueil, index des actes, sitemap, mentions légales
  telecharger_osm_france.py    Cartographie via l'API Overpass
  decouvrir_places.py          Découverte des cliniques via Google Places
  enrichir_places.py           Contacts et notes Google pour les cliniques OSM
  chercher_pages_tarifs.py     Repère les pages tarifaires des cliniques
  extraire_tarifs.py           Extrait les prix de ces pages
  collecte_tarifs.py           Fonctions d'extraction partagées

dist/                          Sortie générée — NON versionnée
```

## Génération locale

```bash
pip install -r requirements.txt
./build.sh
```

Durée : environ 25 secondes pour 14 786 fichiers.

Pour tester une seule page :

```bash
python3 scripts/generation.py --acte castration-chat --ville le-vesinet
```

## Déploiement

Automatique : chaque `git push` sur `main` déclenche un build Cloudflare Pages.

Configuration dans le tableau de bord Cloudflare :

| Réglage | Valeur |
|---|---|
| Build command | `./build.sh` |
| Build output directory | `dist` |
| Variable d'environnement | `PYTHON_VERSION` = `3.12` |

## Mise à jour des données

```bash
python3 scripts/telecharger_osm_france.py    # cartographie (long)
python3 scripts/collecte_tarifs.py           # tarifs
git add data/ && git commit -m "Mise à jour des données" && git push
```

## Sources

- Cartographie : OpenStreetMap (licence ODbL), via l'API Overpass
- Adresses : Base Adresse Nationale
- Tarifs : sites publics des cliniques + contributions d'utilisateurs
