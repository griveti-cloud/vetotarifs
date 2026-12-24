"""
generation.py — Générateur de pages statiques VétoTarifs
=========================================================
Génère les pages ville × acte à partir de :
  - data/villes.json                 (1038 villes avec lat/lon)
  - data/actes.json                  (15 actes vétérinaires)
  - data/cliniques_france.json       (4021 cliniques : contacts, notes, tarifs)

Usage :
    python scripts/generation.py                              # toutes les pages
    python scripts/generation.py --acte castration-chat       # un acte
    python scripts/generation.py --ville le-vesinet           # une ville
    python scripts/generation.py --acte X --ville Y           # une page
"""
import argparse
import json
import logging
import hashlib
import math
import os
import re
import shutil
from datetime import date
from pathlib import Path
from typing import Optional

from jinja2 import Environment, FileSystemLoader, pass_context, select_autoescape

import sys
sys.path.insert(0, str(Path(__file__).parent))
from regles_tarifs import (ACTES_MENTION_ANESTHESIE, a_confirmer, a_confirmer_tarif, bilan_anesthesie, date_fr, mention_anesthesie,
                           hors_champ, medianes_par_acte, periode_fr, stats_acte,
                           tarifs_affichables, tarifs_non_compares, SEUIL_MEDIANE, motif_non_compare)
import contributions
import poids_chien
import courriels
import pages_garde
from francais import a_lieu, de_lieu, un_une
import affiliation
import budget
from types_actes import type_tarif

# ── Configuration ──────────────────────────────────────────────────────────────

REP_PROJET   = Path(__file__).parent.parent
REP_DONNEES  = REP_PROJET / 'data'
REP_GABARITS = REP_PROJET / 'gabarits'
REP_STATIC   = REP_PROJET / 'static'
REP_SORTIE   = Path(os.environ.get('VETO_SORTIE', REP_PROJET / 'dist'))

# Rayons proposés à l'utilisateur. Toutes les cliniques du plus grand palier
# sont écrites dans la page ; le filtrage se fait ensuite côté navigateur.
PALIERS_RAYON  = (10, 20, 30, 50, 80)
RAYON_DEFAUT   = 30
RAYON_CLINIQUES_KM = RAYON_DEFAUT
RAYON_TARIFS_KM = PALIERS_RAYON[-1]
SEUIL_MATCH_KM    = 0.35  # distance max pour associer un tarif à un nœud OSM
CARTES_PAR_PAGE   = 20
MAX_SANS_TARIF    = 30   # cliniques sans tarif écrites dans la page : les plus proches
# Cliniques tarifées écrites dans la page : toutes celles du plus grand palier
# (72 au plus en octobre 2026, consultation à Paris). Ce plafond valait 30 et
# retenait les moins chères : sur 1 453 pages d'Île-de-France surtout, la page
# cachait les prix élevés et parfois la clinique tarifée la plus proche.
MAX_AVEC_TARIF    = 150
# Fourchette nationale affichée sous la synthèse à partir de ce nombre de prix
SEUIL_NATIONAL    = 10

DOMAINE = 'https://vetotarifs.fr'   # même valeur que dans pages_annexes.py
FICHIER_DATES = '_dates_pages.json'  # même valeur que dans pages_annexes.py

FORMSPREE_CONTRIBUTION = 'xnpabpqe'

CSS_INLINE = ''
CSS_VERSION = ''
JS_VERSION = ''
FACTEURS: dict = {}
SIGNALEMENTS: dict = {}         # prix déclarés par des visiteurs : (clé de fiche, acte) → liste
NATIONAL: dict[str, dict] = {}  # fourchette nationale par acte (mêmes chiffres que /tarifs/<acte>/)
MOINS_CHERES_FRANCE: dict[str, list[dict]] = {}  # cliniques au prix national le plus bas, par acte
# Liste nationale de chaque acte pour le cran « Toute la France » : un fichier
# par acte (/donnees/france-<acte>.json), chargé seulement quand le visiteur
# choisit ce cran. acte → (contenu JSON, empreinte pour le cache)
LISTES_FRANCE: dict[str, tuple[str, str]] = {}
# Prix publiés sans l'anesthésie que l'acte exige : affichés sur la fiche de la
# clinique, hors de toute comparaison. acte → (lat, lon) → {prix, libelle}
NON_COMPARES: dict[str, dict[tuple, dict]] = {}
BILANS_ANESTHESIE: dict[str, dict] = {}   # acte → nombre de prix « comprise », « exclue », « non précisée »

logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(message)s',
                    datefmt='%H:%M:%S')
logger = logging.getLogger(__name__)


# ── Utilitaires ────────────────────────────────────────────────────────────────

def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance entre deux points GPS (formule de Haversine)."""
    R = 6371.0
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return R * 2 * math.asin(math.sqrt(a))


def normaliser_tel(tel: str) -> str:
    """Formate un numéro français en 01 23 45 67 89."""
    if not tel:
        return ''
    t = re.sub(r'[\s.\-()]', '', tel)
    if t.startswith('+33'):
        t = '0' + t[3:]
    t = re.sub(r'\D', '', t)
    if len(t) == 10:
        return f"{t[0:2]} {t[2:4]} {t[4:6]} {t[6:8]} {t[8:10]}"
    return tel


def moins_cheres_france(acte_id: str, cliniques: list[dict], prix_min: int) -> list[dict]:
    """
    Cliniques affichant le prix national le plus bas d'un acte (premier tarif de
    l'acte, comme stats_acte). Plusieurs à égalité : chaque page retient la
    plus proche.
    """
    res = []
    for c in cliniques:
        if c.get('statut') != 'ok' or not c.get('lat'):
            continue
        t = next((t for t in c.get('tarifs', []) if t.get('acte_id') == acte_id), None)
        if t and t['prix_bas'] == prix_min:
            res.append({'nom': c['nom'], 'ville': c.get('ville', ''), 'lat': c['lat'], 'lon': c['lon'],
                        'tel': normaliser_tel(c.get('telephone', '')), 'prix': t['prix_bas'],
                        'site': c.get('site', '') if str(c.get('site', '')).startswith('http') else '',
                        'type': (type_tarif(acte_id, t.get('libelle_brut', '')) or {}).get('nom') or ''})
    return res


def listes_france(actes: list[dict], cliniques: list[dict]) -> dict[str, tuple[str, str]]:
    """
    Toutes les cliniques tarifées de France, acte par acte (premier tarif de
    l'acte, comme stats_acte : mêmes cliniques que la page nationale). Clés
    courtes : le fichier de la consultation compte environ 300 cliniques.
    """
    res = {}
    for a in actes:
        lignes = []
        for c in cliniques:
            if c.get('statut') != 'ok' or not c.get('lat'):
                continue
            t = next((t for t in c.get('tarifs', []) if t.get('acte_id') == a['id']), None)
            if not t:
                continue
            ligne = {'k': contributions.cle_clinique(c),     # rapproche la fiche choisie dans l'outil de devis
                     'n': c['nom'], 'a': c.get('adresse', ''), 'v': c.get('ville', ''),
                     'cp': c.get('code_postal', ''), 't': normaliser_tel(c.get('telephone', '')),
                     's': c.get('site', ''), 'la': round(c['lat'], 6), 'lo': round(c['lon'], 6),
                     'p': t['prix_bas'], 'ph': t.get('prix_haut'),
                     'ty': (type_tarif(a['id'], t.get('libelle_brut', '')) or {}).get('nom'),
                     'an': mention_anesthesie(a['id'], t.get('libelle_brut', '')),
                     'r': date_fr(t['date_releve']), 'ac': a_confirmer_tarif(t),
                     'e': courriels.code(c),
                     'u': c.get('url_tarifs', '') if str(c.get('url_tarifs', '')).startswith('http') else '',
                     'g': poids_chien.resume_tranches(t)}
            lignes.append({k: v for k, v in ligne.items() if v or k == 'p'})
        if lignes:
            lignes.sort(key=lambda x: (x['p'], x['n']))
            # Enveloppe de provenance : chaque fichier dit d'où il vient et ce
            # qu'il est permis d'en faire. Une copie qui l'oublie se trahit ;
            # une copie qui la garde cite sa source.
            doc = {'source': 'https://vetotarifs.fr', 'acte': a['id'],
                   'conditions': 'Base de données protégée (CPI, art. L. 342-1 et L. 342-2). '
                                 'Extraction interdite ; citation ponctuelle avec lien bienvenue : '
                                 'https://vetotarifs.fr/mentions-legales/#base-de-donnees',
                   'v': lignes}
            texte = json.dumps(doc, ensure_ascii=False, separators=(',', ':'))
            res[a['id']] = (texte, hashlib.md5(texte.encode('utf-8')).hexdigest()[:8])
    return res


def km_fr(d: float) -> str:
    """Distance à la française : « 18,2 » et non « 18.2 »."""
    return f"{d:.1f}".replace('.', ',')


def mediane(valeurs: list[int]) -> int:
    if not valeurs:
        return 0
    t = sorted(valeurs)
    n = len(t)
    return t[n // 2] if n % 2 else (t[n // 2 - 1] + t[n // 2]) // 2


# ── Chargement des données ─────────────────────────────────────────────────────

def charger_donnees() -> tuple[list, list, list, list]:
    """Retourne (villes, actes, cliniques_tarifs, cliniques_osm)."""
    with open(REP_DONNEES / 'villes.json', encoding='utf-8') as f:
        villes = json.load(f)
    with open(REP_DONNEES / 'actes.json', encoding='utf-8') as f:
        actes = json.load(f)
    with open(REP_DONNEES / 'facteurs.json', encoding='utf-8') as f:
        global FACTEURS
        FACTEURS = json.load(f)

    # Base unifiée : coordonnées, contacts, notes Google et tarifs
    with open(REP_DONNEES / 'cliniques_france.json', encoding='utf-8') as f:
        osm = [c for c in json.load(f) if not hors_champ(c)]   # cabinets pour chevaux

    # Les cliniques porteuses de tarifs alimentent les statistiques de prix.
    # Un prix non revu depuis un an n'est plus publié : il a pu changer.
    aujourd = date.today()
    cliniques = []
    NON_COMPARES.clear()
    for c in osm:
        valides = tarifs_affichables(c, aujourd)
        if valides:
            cliniques.append(dict(c, statut='ok', tarifs=valides))
        for t in tarifs_non_compares(c, aujourd):
            if c.get('lat'):
                NON_COMPARES.setdefault(t['acte_id'], {}).setdefault(
                    (c['lat'], c['lon']), {'prix': t['prix_bas'], 'libelle': t.get('libelle_brut', ''),
                                           'motif': motif_non_compare(t), 'libelle': (t.get('libelle_brut') or '')[:60]})
    BILANS_ANESTHESIE.update({a: bilan_anesthesie(a, osm, aujourd) for a in ACTES_MENTION_ANESTHESIE})

    return villes, actes, cliniques, osm


def charger_css() -> str:
    p = REP_STATIC / 'css' / 'style.css'
    return p.read_text(encoding='utf-8') if p.exists() else ''


def empreinte_js() -> str:
    """Empreinte combinée des scripts, pour invalider le cache navigateur."""
    h = hashlib.md5()
    rep = REP_STATIC / 'js'
    for f in sorted(rep.glob('*.js')) if rep.exists() else []:
        h.update(f.read_bytes())
    return h.hexdigest()[:8]


def empreinte_css() -> str:
    """Empreinte courte du CSS, utilisée pour invalider le cache navigateur."""
    p = REP_STATIC / 'css' / 'style.css'
    if not p.exists():
        return '0'
    return hashlib.md5(p.read_bytes()).hexdigest()[:8]


# ── Fusion OSM + tarifs ────────────────────────────────────────────────────────

# Cache : acte_id → liste des tarifs de cet acte (toutes cliniques)
_CACHE_TARIFS: dict[str, list[dict]] = {}


def _index_tarifs(acte_id: str, cliniques_tarifs: list[dict]) -> list[dict]:
    """Liste des cliniques ayant un tarif pour cet acte. Mise en cache."""
    if acte_id in _CACHE_TARIFS:
        return _CACHE_TARIFS[acte_id]
    index = []
    for c in cliniques_tarifs:
        if c.get('statut') != 'ok' or not c.get('lat'):
            continue
        for t in c.get('tarifs', []):
            if t.get('acte_id') == acte_id:
                index.append({
                    'cle':           contributions.cle_clinique(c),
                    'nom_source':    c['nom'],
                    'ville_source':  c.get('ville', ''),
                    'lat':           c['lat'],
                    'lon':           c['lon'],
                    'prix_bas':      t['prix_bas'],
                    'prix_haut':     t.get('prix_haut'),
                    'poids':         poids_chien.resume_tranches(t),
                    'date_releve':   t['date_releve'],
                    'date_modif':    t.get('date_modif', t['date_releve']),
                    # Preuve : la page de la clinique où le prix a été lu
                    'url_tarifs':    (c.get('url_tarifs') or '') if str(c.get('url_tarifs', '')).startswith('http') else '',
                    # « Échographie cardiaque » et « de gestation » n'ont pas le même prix
                    'type_nom':      (type_tarif(acte_id, t.get('libelle_brut', '')) or {}).get('nom'),
                    'type_phrase':   (type_tarif(acte_id, t.get('libelle_brut', '')) or {}).get('phrase'),
                    # Détartrage : anesthésie comprise ou non précisée (None ailleurs)
                    'anesthesie':    mention_anesthesie(acte_id, t.get('libelle_brut', '')),
                })
                break
    _CACHE_TARIFS[acte_id] = index
    return index


# Cache : slug de ville → liste des nœuds OSM dans le rayon, avec distance
_CACHE_ZONES: dict[str, list[dict]] = {}


def zone_osm(ville: dict, cliniques_osm: list[dict]) -> list[dict]:
    """Nœuds OSM dans le plus grand palier autour de la ville. Mis en cache."""
    slug = ville['slug']
    if slug in _CACHE_ZONES:
        return _CACHE_ZONES[slug]
    lat_v, lon_v = ville.get('lat'), ville.get('lon')
    zone = []
    if lat_v and lon_v:
        for o in cliniques_osm:
            d = distance_km(lat_v, lon_v, o['lat'], o['lon'])
            if d <= PALIERS_RAYON[-1]:
                zone.append({**o, '_dist': d})
        zone.sort(key=lambda x: x['_dist'])
    _CACHE_ZONES[slug] = zone
    return zone


def fusionner_cliniques_zone(
    acte_id: str,
    ville: dict,
    cliniques_tarifs: list[dict],
    cliniques_osm: list[dict],
) -> tuple[list[dict], list[dict], int, dict]:
    """
    Pour chaque clinique ayant un tarif, on attribue ses données au nœud OSM
    le plus proche (≤ SEUIL_MATCH_KM). Les autres nœuds OSM de la zone
    deviennent "sans tarif".

    Retourne (avec_tarif triées par prix, sans_tarif triées par distance,
    rayon présélectionné, nombres exacts par palier). Les nombres sont comptés
    avant la limite d'affichage : la page annonce le nombre réel de cliniques
    du rayon, même quand elle n'écrit que les plus proches.
    """
    lat_v, lon_v = ville.get('lat'), ville.get('lon')
    if not lat_v or not lon_v:
        return [], [], RAYON_CLINIQUES_KM, {p: {'avec': 0, 'sans': 0} for p in PALIERS_RAYON}

    osm_zone = zone_osm(ville, cliniques_osm)

    # Tarifs de cet acte (index précalculé), filtrés par distance
    tarifs_acte = [
        t for t in _index_tarifs(acte_id, cliniques_tarifs)
        if distance_km(lat_v, lon_v, t['lat'], t['lon']) <= RAYON_TARIFS_KM
    ]

    # Attribution : un nœud OSM = un tarif maximum
    attribues: dict[int, dict] = {}
    orphelins: list[dict] = []

    for tarif in tarifs_acte:
        candidats = [
            (distance_km(tarif['lat'], tarif['lon'], o['lat'], o['lon']), i)
            for i, o in enumerate(osm_zone) if i not in attribues
        ]
        if candidats:
            d_min, idx = min(candidats)
            if d_min <= SEUIL_MATCH_KM:
                attribues[idx] = tarif
                continue
        orphelins.append(tarif)

    avec_tarif, sans_tarif = [], []

    for i, o in enumerate(osm_zone):
        fiche = {
            'cle':         contributions.cle_clinique(o),   # déclarations des visiteurs
            'nom':         o['nom'],
            'adresse':     o.get('adresse', ''),
            'ville':       o.get('ville', ''),
            'code_postal': o.get('code_postal', ''),
            'telephone':   normaliser_tel(o.get('telephone', '')),
            'site':        o.get('site', ''),
            'courriel':    courriels.code(o),     # encodé, révélé au clic
            'lat':         o['lat'],
            'lon':         o['lon'],
            'distance_km': round(o['_dist'], 1),
        }
        if i in attribues:
            t = attribues[i]
            générique = o['nom'].lower() in ('cabinet vétérinaire', 'clinique vétérinaire')
            fiche['nom']           = t['nom_source'] if générique else o['nom']
            fiche['prix_bas']      = t['prix_bas']
            fiche['prix_haut']     = t.get('prix_haut')
            fiche['poids']         = t.get('poids', '')
            fiche['date_releve']   = t['date_releve']
            fiche['date_modif']    = t['date_modif']
            fiche['releve_fr']     = date_fr(t['date_releve'])
            fiche['a_confirmer']   = a_confirmer_tarif(t)
            fiche['url_tarifs']    = t.get('url_tarifs', '')
            fiche['type_nom']      = t.get('type_nom')
            fiche['type_phrase']   = t.get('type_phrase')
            fiche['anesthesie']    = t.get('anesthesie')
            avec_tarif.append(fiche)
        else:
            # Prix « hors anesthésie » ou « à partir de » : montré sur la fiche, mais la clinique
            # compte parmi les « sans prix » et n'entre dans aucun chiffre
            fiche['non_compare'] = NON_COMPARES.get(acte_id, {}).get((o['lat'], o['lon']))
            sans_tarif.append(fiche)

    # Cliniques avec tarif hors zone d'affichage mais dans le rayon élargi
    for t in orphelins:
        avec_tarif.append({
            'cle':           t['cle'],
            'nom':           t['nom_source'],
            'adresse':       '',
            'ville':         t['ville_source'],
            'code_postal':   '',
            'telephone':     '',
            'site':          '',
            'lat':           t['lat'],
            'lon':           t['lon'],
            'distance_km':   round(distance_km(lat_v, lon_v, t['lat'], t['lon']), 1),
            'prix_bas':      t['prix_bas'],
            'prix_haut':     t.get('prix_haut'),
            'poids':         t.get('poids', ''),
            'date_releve':   t['date_releve'],
            'date_modif':    t['date_modif'],
            'releve_fr':     date_fr(t['date_releve']),
            'a_confirmer':   a_confirmer_tarif(t),
            'url_tarifs':    t.get('url_tarifs', ''),
            'type_nom':      t.get('type_nom'),
            'type_phrase':   t.get('type_phrase'),
            'anesthesie':    t.get('anesthesie'),
        })

    # Rayon effectivement retenu : le plus petit palier qui contient un tarif.
    # Les cliniques tarifées au-delà sont écartées : afficher « rayon de 20 km »
    # tout en listant un établissement à 50 km serait trompeur.
    # Rayon présélectionné : RAYON_DEFAUT, élargi seulement si aucun tarif
    # ne s'y trouve. Les cliniques plus lointaines restent dans la page,
    # masquées, pour que l'élargissement soit instantané.
    rayon = RAYON_DEFAUT
    for palier in PALIERS_RAYON:
        if palier >= RAYON_DEFAUT and any(f['distance_km'] <= palier for f in avec_tarif):
            rayon = palier
            break
    else:
        rayon = PALIERS_RAYON[-1]

    comptes = {
        p: {'avec': sum(1 for f in avec_tarif if f['distance_km'] <= p),
            'sans': sum(1 for f in sans_tarif if f['distance_km'] <= p)}
        for p in PALIERS_RAYON
    }

    # Poids des pages : toutes les cliniques tarifées (les plus proches d'abord
    # si un jour elles dépassaient le plafond), et seulement les cliniques sans
    # tarif les plus proches ; la page dit combien elle n'en liste pas.
    avec_tarif.sort(key=lambda x: x['distance_km'])
    avec_tarif = sorted(avec_tarif[:MAX_AVEC_TARIF], key=lambda x: x['prix_bas'])
    sans_tarif.sort(key=lambda x: x['distance_km'])
    return avec_tarif, sans_tarif[:MAX_SANS_TARIF], rayon, comptes


# ── Contexte de page ───────────────────────────────────────────────────────────

_CACHE_PROCHES: dict[str, list[dict]] = {}


def villes_proches(ville: dict, villes: list[dict], n: int = 10) -> list[dict]:
    """Les n villes les plus proches. Mise en cache par ville."""
    slug = ville['slug']
    if slug in _CACHE_PROCHES:
        return _CACHE_PROCHES[slug]
    lat, lon = ville.get('lat'), ville.get('lon')
    if not lat:
        _CACHE_PROCHES[slug] = []
        return []
    # On ne garde que le minimum nécessaire au gabarit (nom + slug)
    dists = []
    for v in villes:
        if not v.get('lat') or v['slug'] == slug:
            continue
        dists.append((distance_km(lat, lon, v['lat'], v['lon']), v['slug'], v['nom']))
    dists.sort(key=lambda x: x[0])
    proches = [{'slug': s, 'nom': nom} for _, s, nom in dists[:n]]
    _CACHE_PROCHES[slug] = proches
    return proches



def titre_page(acte: dict, ville: str, prix_min: int, prix_max: int, nb: int,
               nb_tel: int = 0) -> str:
    """
    Titre le plus informatif tenant dans la limite d'affichage de Google
    (environ 60 caractères). On dégrade par paliers plutôt que de laisser
    tronquer : un titre coupé perd son information la plus utile, le prix.
    """
    long, court = acte.get('libelle_seo', acte['libelle']), acte['libelle']
    if acte.get('sans_tarif') and nb_tel:
        # Garde : la page ne connaît pas la clinique de permanence, elle donne
        # les numéros à appeler. « 30 cliniques » ne disait pas ce qu'on y trouve
        # (1,8 % de clics, contre 3,4 % pour les pages avec prix).
        essais = [
            f"{long} {ville} : {nb_tel} numéros à appeler",
            f"{long} {ville} : {nb_tel} numéros",
            f"{long} {ville}",
        ]
    elif prix_min:
        # Une seule clinique tarifée : « 40 à 40 € » est absurde
        montant = f"{prix_min} €" if prix_min == prix_max else f"{prix_min} à {prix_max} €"
        essais = [f"{long} {ville} : {montant}, cliniques à appeler"] if acte['id'] == 'consultation-urgence' else []
        essais += [
            f"{long} {ville} : {montant}",
            f"{court} {ville} : {montant}",
            f"{court} {ville} : dès {prix_min} €",
            f"{court} {ville}",   # la ville prime : c'est le mot-clé local
        ]
    else:
        essais = [
            f"{long} {ville} : {nb} cliniques",
            f"{court} {ville} : {nb} cliniques",
            f"{court} {ville}",
        ]
    for e in essais:
        if len(e) <= 60:
            return e
    return essais[-1]


def faq_locale(acte: dict, ville: dict, ctx: dict) -> list[tuple[str, str]]:
    """
    Questions-réponses d'une page ville × acte, en couples (question, réponse).

    Même source pour le JSON-LD et pour la section visible de la page : Google
    n'admet le balisage FAQPage que si les réponses figurent telles quelles
    dans le contenu. Elles étaient balisées sans être affichées.
    """
    nom, cp = ville['nom'], ville.get('code_postal', '')
    lib = acte.get('libelle_national', acte['libelle'].lower())
    art = un_une(lib)
    n, rayon = ctx['nb_avec_tarif'], ctx['rayon_km']
    faq: list[tuple[str, str]] = []

    if n:
        pmin, pmax, pmed = ctx['prix_min'], ctx['prix_max'], ctx['prix_median']
        if pmin == pmax:
            chiffres = (f"{'Un seul tarif a pu être relevé' if n == 1 else f'Les {n} tarifs relevés sont identiques'} "
                        f"autour {de_lieu(nom)} : {pmin} €.")
        elif not ctx.get('mediane_ok'):
            chiffres = (f"Les {n} tarifs relevés autour {de_lieu(nom)} vont de {pmin} € "
                        f"à {pmax} €, dans un rayon de {rayon} km. Trop peu de prix "
                        f"pour une médiane fiable : comparez les fiches une à une.")
        else:
            chiffres = (f"Les tarifs relevés autour {de_lieu(nom)} vont de {pmin} € "
                        f"à {pmax} €, pour une médiane de {pmed} €, sur "
                        f"{n} clinique{'s' if n > 1 else ''} publiant "
                        f"{'leurs' if n > 1 else 'ses'} prix dans un rayon de "
                        f"{rayon} km.")
        faq.append((f"Combien coûte {art} {lib} {a_lieu(nom)} ?", chiffres))

        c = ctx.get('clinique_moins_chere')
        if c:
            ou = (f"{a_lieu(nom)} même" if c.get('distance_km', 0) < 1
                  else f"{a_lieu(c.get('ville', ''))}, soit {km_fr(c['distance_km'])} km {de_lieu(nom)}")
            faq.append((
                f"Quelle est la clinique la moins chère près {de_lieu(nom)} ?",
                f"Le tarif le plus bas relevé est de {c['prix_bas']} €"
                f"{' (' + c['type_phrase'] + ')' if c.get('type_phrase') else ''}, {ou}. "
                f"Un tarif bas ne présume ni de la qualité des soins ni des "
                f"prestations comprises : vérifiez ce que le forfait inclut."))
    else:
        faq.append((
            f"Combien coûte {art} {lib} {a_lieu(nom)} ?",
            f"Aucune clinique autour {de_lieu(nom)} ne publie son tarif pour cet acte. "
            f"Les {ctx['nb_total']} établissement"
            f"{'s' if ctx['nb_total'] > 1 else ''} référencé"
            f"{'s' if ctx['nb_total'] > 1 else ''} dans un rayon de {rayon} km "
            f"renseignent leur prix par téléphone : demandez un devis avant "
            f"de prendre rendez-vous."))

    faq.append((
        f"Comment trouver un vétérinaire {a_lieu(nom)}{f' ({cp})' if cp else ''} ?",
        f"Cette page rassemble les {ctx['nb_total']} clinique"
        f"{'s' if ctx['nb_total'] > 1 else ''} vétérinaire"
        f"{'s' if ctx['nb_total'] > 1 else ''} situé"
        f"{'es' if ctx['nb_total'] > 1 else 'e'} dans un rayon de {rayon} km "
        f"autour {de_lieu(nom)}, avec adresse, téléphone et itinéraire. Le rayon de "
        f"recherche est ajustable de 10 à 80 km."))
    faq.append((
        "D'où proviennent ces tarifs ?",
        "Les prix sont relevés sur les sites internet publics des cliniques "
        "vétérinaires. Les honoraires étant libres en France, ils varient d'un "
        "praticien à l'autre. Ils sont indicatifs et non contractuels : "
        "demandez toujours un devis écrit avant intervention."))
    return faq


def donnees_structurees_locales(acte: dict, ville: dict, ctx: dict) -> dict:
    """
    JSON-LD d'une page ville × acte. Construit en Python plutôt qu'écrit dans
    le gabarit : l'échappement HTML de Jinja transformait les apostrophes en
    « &#39; » à l'intérieur du JSON, qui partait ainsi vers Google.
    """
    graphe = [
        {
            '@type': 'WebPage',
            'name': ctx['titre_page'],
            'description': (f"Tarifs et coordonnées de {ctx['nb_total']} clinique"
                            f"{'s' if ctx['nb_total'] > 1 else ''} vétérinaire"
                            f"{'s' if ctx['nb_total'] > 1 else ''} autour "
                            f"{de_lieu(ville['nom'])}"),
            'inLanguage': 'fr-FR',
        },
        {
            '@type': 'BreadcrumbList',
            'itemListElement': [
                {'@type': 'ListItem', 'position': 1, 'name': 'Accueil',
                 'item': f'{DOMAINE}/'},
                {'@type': 'ListItem', 'position': 2, 'name': 'Tarifs vétérinaires',
                 'item': f'{DOMAINE}/tarifs/'},
                {'@type': 'ListItem', 'position': 3, 'name': acte['libelle'],
                 'item': f"{DOMAINE}/tarifs/{acte['id']}/"},
                {'@type': 'ListItem', 'position': 4, 'name': ville['nom']},
            ],
        },
        {
            '@type': 'FAQPage',
            'mainEntity': [
                {'@type': 'Question', 'name': q,
                 'acceptedAnswer': {'@type': 'Answer', 'text': r}}
                for q, r in ctx['faq']
            ],
        },
    ]
    # Date de la dernière variation d'un prix affiché, jamais la date de
    # construction : Google n'accorde de crédit qu'aux dates exactes.
    if ctx['date_maj']:
        graphe[0]['dateModified'] = ctx['date_maj']
    return {'@context': 'https://schema.org', '@graph': graphe}


# Montant d'accroche du lien commercial de l'encadré (choix de Gilles, 24/12/2026) :
# le prix le plus haut d'un acte de soin près de la ville, tiré de nos relevés.
# Un acte de soin, pas une stérilisation : une assurance couvre rarement la
# prévention, le chiffre laisserait croire à une prise en charge.
ACTE_ACCROCHE = 'echographie'
MIN_PRIX_ACCROCHE = 3   # sous 3 prix dans le rayon, le chiffre national


def accroche_soin(ville: dict, cliniques: list[dict], osm: list[dict]) -> dict:
    avec, _, rayon, _ = fusionner_cliniques_zone(ACTE_ACCROCHE, ville, cliniques, osm)
    prix = [c['prix_bas'] for c in avec if c['distance_km'] <= rayon]
    if len(prix) >= MIN_PRIX_ACCROCHE:
        return {'prix': max(prix), 'lieu': f"Près de {ville['nom']}"}
    nat = NATIONAL.get(ACTE_ACCROCHE)
    return {'prix': nat['max'], 'lieu': 'En France'} if nat and nat.get('max') else {}


def preparer_contexte(
    acte: dict, ville: dict,
    cliniques: list[dict], osm: list[dict],
    actes: list[dict], villes: list[dict],
) -> dict:
    aujourd_hui = date.today()   # année proposée dans le formulaire de contribution
    avec, sans, rayon, comptes = fusionner_cliniques_zone(acte['id'], ville, cliniques, osm)

    dans_rayon = [c for c in avec if c['distance_km'] <= rayon]
    prix = [c['prix_bas'] for c in dans_rayon]
    # Numéros réellement donnés par la page (titre « 30 numéros à appeler ») :
    # les cliniques listées, pas les centaines d'un rayon de 80 km en ville
    nb_tel = len([c for c in avec + sans if c['distance_km'] <= rayon and c.get('telephone')])
    nb_sans = comptes[rayon]['sans']
    nb_total = len(dans_rayon) + nb_sans
    actes_connexes = [a for a in actes if a['id'] != acte['id'] and not a.get('national_seul')][:6]
    national = NATIONAL.get(acte['id'], {})
    if national.get('n', 0) < SEUIL_NATIONAL or acte.get('sans_tarif'):
        national = None
    # Cran « Toute la France » du curseur : chiffres nationaux et clinique la
    # moins chère de France (la plus proche s'il y a égalité), distance comprise
    france_json = ''
    candidates = MOINS_CHERES_FRANCE.get(acte['id']) if national else None
    if candidates:
        m = min(candidates, key=lambda c: distance_km(ville['lat'], ville['lon'], c['lat'], c['lon']))
        france_json = json.dumps({
            'min': national['min'], 'med': national['med'], 'max': national['max'], 'n': national['n'],
            'nom': m['nom'], 'ville': m['ville'], 'tel': m['tel'], 'prix': m['prix'], 'type': m['type'],
            'site': m.get('site', ''),
            'lat': m['lat'], 'lon': m['lon'],
            'dist': round(distance_km(ville['lat'], ville['lon'], m['lat'], m['lon']), 1),
        }, ensure_ascii=False, separators=(',', ':'))

    ctx = {
        'acte':                  acte,
        'ville':                 ville,
        'cliniques_avec_tarif':  avec,
        'cliniques_sans_tarif':  sans,
        'clinique_moins_chere':  dans_rayon[0] if dans_rayon else None,
        'nb_avec_tarif':         len(dans_rayon),
        'nb_sans_tarif':         nb_sans,
        'nb_sans_listees':       len([c for c in sans if c['distance_km'] <= rayon]),
        'nb_total':              nb_total,
        'nb_zone':               comptes[PALIERS_RAYON[-1]]['avec'] + comptes[PALIERS_RAYON[-1]]['sans'],
        # Pour le curseur : [avec tarif, sans tarif] par palier, nombres exacts
        'comptes_json':          json.dumps({str(p): [len([c for c in avec if c['distance_km'] <= p]),
                                                      v['sans']] for p, v in comptes.items()},
                                            separators=(',', ':')),
        'national':              national,
        'france_json':           france_json,
        'bilan_anesthesie':      BILANS_ANESTHESIE.get(acte['id']),
        'france_url':            (f"/donnees/france-{acte['id']}.json?v={LISTES_FRANCE[acte['id']][1]}"
                                  if france_json and acte['id'] in LISTES_FRANCE else ''),
        'paliers':               list(PALIERS_RAYON),
        # Pages de garde : seulement les villes de data/garde_indexees.json (pages_garde.py)
        'indexable':             (bool(dans_rayon) or (
            acte.get('sans_tarif', False)
            and any(c.get('telephone') for c in sans + avec)))
                                 and pages_garde.indexable(acte, ville['slug']),
        'page_annuaire':         acte.get('sans_tarif', False),
        'nb_tel':                nb_tel,
        'facteurs':              FACTEURS.get(acte['id'], []),
        'titre_page':            titre_page(acte, ville['nom'],
                                             min(prix) if prix else 0,
                                             max(prix) if prix else 0,
                                             nb_total, nb_tel),
        'rayon_km':              rayon,
        'prix_min':              min(prix) if prix else 0,
        'prix_max':              max(prix) if prix else 0,
        'prix_median':           mediane(prix),
        # Sous SEUIL_MEDIANE prix dans le rayon : prix observés, pas de médiane
        'mediane_ok':            len(prix) >= SEUIL_MEDIANE,
        'actes_connexes':        actes_connexes,
        'villes_proches':        villes_proches(ville, villes),
        'annee':                 aujourd_hui.year,
        # Dates des prix affichés dans le rayon : période des relevés et
        # dernière variation. Aucune sans prix (pages annuaire).
        'periode_releve':        periode_fr([c['date_releve'] for c in dans_rayon]),
        'date_maj':              max((c['date_modif'] for c in dans_rayon), default=None),
        'cartes_par_page':       CARTES_PAR_PAGE,
        'css_inline':            CSS_INLINE,
        'css_version':           CSS_VERSION,
        'js_version':            JS_VERSION,
        'formspree_contribution': FORMSPREE_CONTRIBUTION,
        'url_canonique':         f"/tarifs/{acte['id']}/{ville['slug']}/",
        'domaine':               DOMAINE,
    }
    # La FAQ nourrit à la fois le JSON-LD et la section visible : construite
    # une seule fois, après le contexte dont elle tire ses chiffres.
    # Prix déclarés par des visiteurs : sur la fiche de la clinique, marqués
    # « non vérifié », jamais mêlés aux prix, fourchettes, titres ni classements
    # ci-dessus (ils sont rattachés après ces calculs).
    declares = []
    for f in avec + sans:
        f['declarations'] = SIGNALEMENTS.get((f.get('cle'), acte['id']), [])
        declares += f['declarations']
    if declares:
        ctx['date_maj'] = max(filter(None, [ctx['date_maj']] + [s['date'] for s in declares]))
    ctx['faq'] = faq_locale(acte, ville, ctx)
    ctx['donnees_structurees'] = donnees_structurees_locales(acte, ville, ctx)
    return ctx


# ── Génération ─────────────────────────────────────────────────────────────────

def minifier(html: str) -> str:
    """Minification HTML légère : supprime les espaces superflus entre balises."""
    html = re.sub(r'\n\s+', '\n', html)      # indentation
    html = re.sub(r'>\s+<', '><', html)      # espaces entre balises
    html = re.sub(r'\n{2,}', '\n', html)     # lignes vides
    html = re.sub(r'<!--(?!\[if).*?-->', '', html, flags=re.DOTALL)  # commentaires
    return html.strip()


def generer(
    env: Environment,
    villes: list[dict], actes: list[dict],
    cliniques: list[dict], osm: list[dict],
    filtre_acte: Optional[str] = None,
    filtre_ville: Optional[str] = None,
) -> int:
    gabarit = env.get_template('page_tarif.html')
    compteur = 0
    dates_pages: dict[str, str] = {}

    actes_t  = [a for a in actes  if (not filtre_acte or a['id'] == filtre_acte) and not a.get('national_seul')]
    villes_t = [v for v in villes if not filtre_ville or v['slug'] == filtre_ville]
    villes_t = [v for v in villes_t if v.get('lat')]  # skip villes sans GPS

    for ville in villes_t:
        accroche = accroche_soin(ville, cliniques, osm)
        for acte in actes_t:
            ctx = preparer_contexte(acte, ville, cliniques, osm, actes, villes)
            offre = affiliation.pour_acte(env.globals['affiliation'], acte['id'])
            html = minifier(gabarit.render(**ctx, ref_page='ville', affiliation=offre, accroche=accroche))

            dossier = REP_SORTIE / 'tarifs' / acte['id'] / ville['slug']
            dossier.mkdir(parents=True, exist_ok=True)
            (dossier / 'index.html').write_text(html, encoding='utf-8')
            if ctx['date_maj']:
                dates_pages[ctx['url_canonique']] = ctx['date_maj']
            compteur += 1

            if compteur % 1000 == 0:
                logger.info(f"  {compteur} pages générées...")

        _CACHE_ZONES.pop(ville['slug'], None)   # libère la mémoire
        _CACHE_PROCHES.pop(ville['slug'], None)

    # Relu puis supprimé par pages_annexes.py : le sitemap reprend pour chaque
    # page la date de son JSON-LD, au lieu de la date du jour pour toutes.
    REP_SORTIE.mkdir(parents=True, exist_ok=True)
    (REP_SORTIE / FICHIER_DATES).write_text(
        json.dumps(dates_pages, separators=(',', ':')), encoding='utf-8')
    return compteur


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--acte',  type=str, default=None)
    parser.add_argument('--ville', type=str, default=None)
    args = parser.parse_args()

    global CSS_INLINE, CSS_VERSION, JS_VERSION
    logger.info("=== Générateur VétoTarifs ===")

    CSS_INLINE = charger_css()
    CSS_VERSION = empreinte_css()
    JS_VERSION = empreinte_js()
    logger.info(f"CSS chargé : {len(CSS_INLINE)} caractères")

    villes, actes, cliniques, osm = charger_donnees()
    global SIGNALEMENTS, NATIONAL
    NATIONAL = {a['id']: stats_acte(a['id'], cliniques) for a in actes}
    MOINS_CHERES_FRANCE.update({a['id']: moins_cheres_france(a['id'], cliniques, NATIONAL[a['id']]['min'])
                                for a in actes if NATIONAL[a['id']]['n']})
    publies = contributions.publiables(
        contributions.charger(), actes, medianes_par_acte(cliniques),
        contributions.index_cliniques(osm, date.today()), date.today())
    SIGNALEMENTS = contributions.par_fiche(publies)
    logger.info(f"{len(publies)} prix déclarés par des visiteurs publiables")
    n_tarifs = sum(1 for c in cliniques if c.get('statut') == 'ok' and c.get('lat'))
    logger.info(f"Données : {len(villes)} villes, {len(actes)} actes, "
                f"{n_tarifs} cliniques avec tarifs, {len(osm)} cliniques OSM")

    env = Environment(
        loader=FileSystemLoader(REP_GABARITS),
        autoescape=select_autoescape(['html']),
        trim_blocks=True, lstrip_blocks=True,
    )
    env.filters['a_lieu'] = a_lieu
    env.filters['de_lieu'] = de_lieu
    env.filters['km'] = km_fr
    env.globals['affiliation'] = affiliation.charger()
    env.globals['seuil_mediane'] = SEUIL_MEDIANE
    # Le type de page (ref_page, passé au rendu) précède l'emplacement dans la
    # référence de clic : « ville-bandeau », « nat-carte », « accueil-carte »…
    # Le partenaire est celui de la page (variable « affiliation » du rendu) :
    # les actes du jeune animal peuvent avoir le leur (affiliation.pour_acte).
    env.globals['lien_affiliation'] = pass_context(
        lambda ctx, especes, emplacement='': affiliation.lien(
            ctx.get('affiliation') or {}, especes,
            affiliation.reference(ctx.get('ref_page'), emplacement)))
    env.globals['espece_affiliation'] = affiliation.espece
    env.globals['jeune_affiliation'] = pass_context(
        lambda ctx, acte_id: affiliation.jeune(ctx.get('affiliation') or {}, acte_id))
    _budget = budget.budget(cliniques)
    env.globals['imprevu'] = _budget['imprevu']
    env.globals['budget_resume'] = budget.resume(_budget)

    # Copier les fichiers statiques (CSS, images...) dans dist/
    if REP_STATIC.exists():
        dest = REP_SORTIE / 'static'
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(REP_STATIC, dest)
        logger.info("Fichiers statiques copiés.")

    LISTES_FRANCE.update(listes_france(actes, cliniques))
    rep_donnees = REP_SORTIE / 'donnees'
    rep_donnees.mkdir(parents=True, exist_ok=True)
    for acte_id, (texte, _) in LISTES_FRANCE.items():
        (rep_donnees / f'france-{acte_id}.json').write_text(texte, encoding='utf-8')
    logger.info(f"{len(LISTES_FRANCE)} listes nationales écrites dans /donnees/")

    n = generer(env, villes, actes, cliniques, osm, args.acte, args.ville)
    logger.info(f"=== {n} pages générées → {REP_SORTIE} ===")


if __name__ == '__main__':
    main()
