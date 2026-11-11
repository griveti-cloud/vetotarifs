# VétoTarifs

Comparateur de tarifs vétérinaires en France — site statique généré programmatiquement.

**Production :** https://vetotarifs.fr

---

## Architecture

```
data/                          Données sources versionnées (~2 Mo)
  villes.json                  1038 villes avec coordonnées GPS
  communes_france.json         Toutes les communes (geo.api.gouv.fr) : la recherche
                               propose chacune et mène à la ville dotée d'une page
                               la plus proche ; rafraîchi chaque 15 janvier par
                               .github/workflows/communes.yml
  actes.json                   18 actes vétérinaires (3 nationaux seulement : vaccin-rage, passeport, test-fiv-felv)
  cliniques_france.json        4021 cliniques : contacts, notes Google, tarifs
  cliniques_osm_france.json    Cartographie OpenStreetMap brute (source)
  crematoriums.json            43 crématoriums pour animaux et les grilles de prix
                               qu'ils publient (relevé manuel daté, page source)
  departements.json            Départements (geo.api.gouv.fr) pour les pages crémation
  euthanasie.json              Prix de l'euthanasie publiés par des cliniques (relevé
                               manuel daté, page source), affichés sur ces pages

gabarits/                      Templates Jinja2
static/css/style.css           Feuille de style unique

scripts/
  generation.py                Génère les 14 745 pages ville × acte
  pages_annexes.py             Accueil, index des actes, sitemap, mentions légales
  cremation.py                 Pages /cremation-animaux/ : nationale et départements
  verifier_crematoriums.py     Revérification mensuelle des grilles de crémation
                               (.github/workflows/verification-crematoriums.yml)
  telecharger_osm_france.py    Cartographie via l'API Overpass
  decouvrir_places.py          Découverte des cliniques via Google Places
  enrichir_places.py           Contacts et notes Google pour les cliniques OSM
  chercher_pages_tarifs.py     Repère les pages tarifaires des cliniques
  extraire_tarifs.py           Extrait les prix de ces pages
  collecte_tarifs.py           Fonctions d'extraction partagées

dist/                          Sortie générée — NON versionnée
```

## Contrôles avant déploiement

```bash
python3 scripts/test_generation.py
```

20 contrôles de non-régression, chacun correspondant à un incident réellement
survenu : script échappé dans la balise `<title>`, tarif aberrant issu d'un
seuil de poids, virgule orpheline dans une adresse, collision de classes CSS,
identifiant Formspree vide, page sans prix proposée à l'indexation.

Ces contrôles s'exécutent dans `build.sh` : un déploiement échoue plutôt que
de mettre en ligne une régression.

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

### Prix : automatique, chaque mois

`.github/workflows/actualisation-tarifs.yml` lance le 2 de chaque mois
`scripts/actualiser_tarifs.py`, qui relit les ~400 pages de tarifs connues,
fusionne les prix selon `scripts/regles_tarifs.py`, passe les contrôles de
non-régression puis pousse `data/` sur `main` (Cloudflare reconstruit le site).

- Chaque prix porte `date_releve` (dernière fois vu) et `date_modif` (dernière
  variation). Les pages, le JSON-LD et le sitemap n'affichent que ces dates.
- Variation de plus de 50 % : ancien prix conservé, écart signalé dans le rapport.
- Page illisible : rien ne change. Prix non revu depuis 365 jours : plus affiché.
- Garde-fous : moins de 60 % de pages lues, ou plus de 50 % de prix modifiés,
  ou contrôle en échec → rien n'est publié, un ticket GitHub est ouvert.
- Historique des variations : `data/historique_tarifs.jsonl`.
- Rapport de chaque exécution : onglet *Actions* du dépôt.

Lancement manuel (avec option simulation) : onglet *Actions*, « Actualisation
des tarifs », *Run workflow*. En local :

```bash
python3 scripts/actualiser_tarifs.py --lot 20 --simulation
```

### Prix déclarés par les visiteurs : automatique, chaque nuit

Le bouton « + Mon prix » de chaque fiche de clinique ouvre un formulaire envoyé
au site lui-même, avec la clé de la fiche (`contributions.cle_clinique` :
`o` + identifiant OpenStreetMap, sinon `g` + identifiant Google)
(`functions/api/signalement.js`, fonction Cloudflare Pages) : contrôle de forme,
piège à robots, une soumission par minute et par IP (empreinte, jamais l'IP en
clair), enregistrement dans l'espace de stockage Workers KV lié au projet sous
le nom `SIGNALEMENTS`, et copie par courriel via Formspree.
`.github/workflows/signalements.yml` lit chaque nuit `/api/signalements` et
importe. Sans stockage lié, seule la copie par courriel est faite.

Les déclarations sont affichées sur la fiche de la clinique (« … € payés en
2026, selon un visiteur du site », non vérifié ; rien ne prouve que l'auteur
soit client), jamais mêlées aux prix, fourchettes,
titres ni classements, après filtrage (`scripts/contributions.py` : clinique
connue et sans demande de retrait, acte connu, année récente, prix entre 0,4 et
3 fois la médiane nationale et, si la clinique publie un prix, entre la moitié
de son prix le plus bas et le double de son prix le plus haut ; une par jour,
clinique et acte). Adresse électronique jamais conservée.

Retrait demandé par une clinique : ajouter sa clé dans
`data/signalements_retires.json`. Les règles publiques sont sur `/methode/#declarations`.

Import manuel, toujours possible :

```bash
# Depuis le courriel de notification
python3 scripts/importer_contributions.py --ajouter date=2026-10-01 \
    acte=vaccination-chien prix=60 annee=2026 clinique=o1219738409
# Ou depuis un export Formspree (offres payantes : onglet Submissions, Export)
python3 scripts/importer_contributions.py --fichier export.json
```

Pour écarter un signalement : `"ecarte": true, "motif": "…"` sur sa ligne de
`data/contributions.json`. L'import automatique demanderait l'API Formspree
(offres Professional et Business).

### Cartographie et découverte de nouvelles pages : manuelle

```bash
python3 scripts/telecharger_osm_france.py    # cartographie (long)
python3 scripts/chercher_pages_tarifs.py     # nouvelles pages de tarifs
python3 scripts/explorer_tarifs.py
git add data/ && git commit -m "Mise à jour des données" && git push
```

## Sources

- Cartographie : OpenStreetMap (licence ODbL), via l'API Overpass
- Adresses : Base Adresse Nationale
- Tarifs : sites publics des cliniques + contributions d'utilisateurs


## Intégration continue

`.github/workflows/controles.yml` exécute à chaque poussée : les contrôles de
non-régression, la validation syntaxique du JavaScript, la génération complète
et une vérification du nombre de fichiers produits — Cloudflare Pages plafonne
à 20 000 par déploiement.

## Sécurité

Le fichier `static/_headers`, copié à la racine de `dist/` au build, définit
les en-têtes appliqués par Cloudflare Pages : HSTS, politique de sécurité du
contenu, protection contre l'encadrement, et durée de cache des ressources
versionnées par empreinte.

La politique de sécurité n'autorise **aucun code en ligne** : ni `<script>`,
ni attribut `style`, ni gestionnaire `onclick`. Le JavaScript vit dans
`static/js/`, les styles dans `static/css/`, et les valeurs variables passent
par des attributs `data-`. Toute nouvelle fonctionnalité doit respecter cette
contrainte, sous peine d'être bloquée silencieusement par le navigateur.

Les polices sont hébergées localement dans `static/polices/` : le site ne
dépend d'aucun domaine tiers pour son rendu.

Aucun secret n'est stocké dans le dépôt. Les clés d'API transitent uniquement
par variables d'environnement :

| Variable | Usage |
|---|---|
| `GOOGLE_PLACES_KEY` | Collecte via Google Places |

## Mesure d'audience

Cloudflare Web Analytics, activé depuis *Analytics → Web Analytics → Activer*.
Le script est injecté automatiquement, sans intervention dans le code.

⚠️ Choisir « Activer » et non « Activer, à l'exclusion des visiteurs de l'UE » :
l'audience du site étant française, cette dernière option ne mesurerait rien.
L'outil ne pose ni cookie ni identifiant persistant, aucun bandeau de
consentement n'est donc requis.

Le domaine `static.cloudflareinsights.com` est autorisé dans la politique de
sécurité du contenu, faute de quoi le navigateur bloquerait le script.

## Sauvegarde

Les fichiers de collecte — `places.json`, `cliniques_places.json`,
`tarifs_france.json`, `pages_tarifs.json` — sont versionnés délibérément.
Ils représentent environ 5 800 requêtes Google Places et l'exploration de
2 400 sites : les perdre imposerait de tout recollecter.
