"""
contributions.py — Prix déclarés par les visiteurs
==================================================
Un visiteur déclare, depuis la fiche d'une clinique (bouton « + Mon prix »),
le prix qu'il dit y avoir payé pour un acte. Ces déclarations sont invérifiables
(rien ne prouve que l'auteur soit client) : elles sont affichées sur la fiche de
la clinique, chacune comme un fait individuel (« … € payés en 2026, selon un
visiteur du site »), marquées « non vérifié », et n'entrent
jamais dans les prix comparés, les fourchettes, les titres, les classements ni
le baromètre.

Données : data/contributions.json, une déclaration par ligne, alimenté chaque
nuit par scripts/importer_contributions.py. Champs : date (de la déclaration),
nature (« devis » pour un prix proposé et non payé ; absent : prix payé), lot
(lignes envoyées ensemble depuis un devis ou une facture),
acte, prix, annee (du paiement), clinique (clé de la fiche, voir cle_clinique),
page (adresse d'où la déclaration a été envoyée, facultative), ville (anciennes
déclarations), ecarte / motif (modération manuelle).

Règles de publication (motif_rejet) : clinique connue et n'ayant pas demandé le
retrait, acte tarifé du comparateur, année de paiement récente, prix compris
entre 0,4 et 3 fois la médiane nationale de l'acte (mêmes bornes que les ajouts
automatiques) et, si la clinique publie un prix pour cet acte, entre la moitié
de son prix le plus bas et le double de son prix le plus haut. Une seule
déclaration par jour, par clinique et par acte.

Retrait : une clinique peut demander que les déclarations la concernant ne
soient plus affichées. Elle est alors inscrite dans data/signalements_retires.json
et aucune déclaration n'est plus publiée sur sa fiche.
"""
from __future__ import annotations

import json
import math
import os
import re
import unicodedata
from datetime import date
from pathlib import Path

from regles_tarifs import BORNES_AJOUT, date_fr, tarifs_affichables

REP = Path(__file__).parent.parent / 'data'
# Variable d'environnement : les contrôles de non-régression rendent une page
# avec des déclarations d'essai, sans toucher au fichier réel
FICHIER = Path(os.environ.get('VETO_CONTRIBUTIONS', REP / 'contributions.json'))
FICHIER_RETRAITS = REP / 'signalements_retires.json'
ANCIENNETE_MAX_ANS = 2        # un prix payé il y a plus de deux ans n'aide plus personne
# Écart toléré avec le prix publié par la clinique elle-même : un prix payé peut
# dépasser le tarif affiché (examens, poids de l'animal), pas le doubler.
BORNES_CLINIQUE = (0.5, 2.0)
MAX_PAR_JOUR_CLINIQUE = 1     # au-delà, une rafale sur une même fiche
MAX_PAR_FICHE = 3             # déclarations affichées par fiche, les plus récentes


def cle_clinique(c: dict) -> str:
    """
    Identifiant stable et unique d'une fiche : « o » + identifiant OpenStreetMap,
    sinon « g » + identifiant Google. La clé place_id seule (actualiser_tarifs.cle)
    est partagée par 55 paires de fiches : elle ne convient pas ici.
    """
    return f"o{c['osm_id']}" if c.get('osm_id') else f"g{c.get('place_id')}"


def normaliser(s: str) -> str:
    """« St-Germain-en-Laye » et « saint germain en laye » donnent la même clé."""
    s = unicodedata.normalize('NFD', s.lower().replace('œ', 'oe'))
    s = ''.join(c for c in s if not unicodedata.combining(c))
    jetons = [t for t in re.split(r'[^a-z0-9]+', s) if t]
    return ' '.join('saint' if t == 'st' else 'sainte' if t == 'ste' else t for t in jetons)


def distance_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * r * math.asin(math.sqrt(a))


def charger(chemin: Path = FICHIER) -> list[dict]:
    if not chemin.exists():
        return []
    return json.loads(chemin.read_text(encoding='utf-8'))


def ecrire(contributions: list[dict], chemin: Path = FICHIER) -> None:
    contributions = sorted(contributions, key=lambda c: (c['date'], c['acte'], c['prix']))
    chemin.write_text('[\n' + ',\n'.join(json.dumps(c, ensure_ascii=False) for c in contributions)
                      + '\n]\n', encoding='utf-8')


def retraits(chemin: Path = FICHIER_RETRAITS) -> set[str]:
    """Clés des cliniques qui ont demandé le retrait des déclarations."""
    if not chemin.exists():
        return set()
    return {r['cle'] for r in json.loads(chemin.read_text(encoding='utf-8')).get('retraits', [])
            if r.get('cle')}


def index_cliniques(cliniques: list[dict], aujourd: date) -> dict[str, dict]:
    """Clé de fiche → nom, ville et prix publiés par acte (bas, haut)."""
    index = {}
    for c in cliniques:
        prix = {}
        for t in tarifs_affichables(c, aujourd) if c.get('tarifs') else []:
            prix.setdefault(t['acte_id'], (t['prix_bas'], t.get('prix_haut') or t['prix_bas']))
        index[cle_clinique(c)] = {'nom': c.get('nom', ''), 'ville': c.get('ville', ''), 'prix': prix}
    return index


def motif_rejet(c: dict, actes: dict, medianes: dict, cliniques: dict, aujourd: date,
                retires: set[str] = frozenset()) -> str | None:
    """Raison de ne pas publier une déclaration, ou None."""
    if c.get('ecarte'):
        return c.get('motif') or 'écarté à la relecture'
    if not c.get('clinique'):
        return 'clinique non indiquée'
    fiche = cliniques.get(c['clinique'])
    if not fiche:
        return 'clinique introuvable dans la base'
    if c['clinique'] in retires:
        return 'retrait demandé par la clinique'
    acte = actes.get(c.get('acte'))
    if not acte or acte.get('sans_tarif'):
        return 'acte inconnu'
    prix, med = c.get('prix'), medianes.get(c['acte'])
    if not isinstance(prix, int) or not med:
        return 'prix illisible'
    bas, haut = BORNES_AJOUT
    if not bas * med <= prix <= haut * med:
        return f"prix hors de [{bas} ; {haut}] fois la médiane ({med} €)"
    publie = fiche['prix'].get(c['acte'])
    if publie:
        b, h = BORNES_CLINIQUE
        if not b * publie[0] <= prix <= h * publie[1]:
            fourchette = f"{publie[0]} €" if publie[0] == publie[1] else f"{publie[0]} à {publie[1]} €"
            return f"prix trop éloigné du tarif publié par la clinique ({fourchette})"
    jour = date.fromisoformat(c['date'])
    annee = c.get('annee')
    if not isinstance(annee, int) or annee > jour.year or annee < aujourd.year - ANCIENNETE_MAX_ANS:
        return 'année de paiement invraisemblable ou trop ancienne'
    return None


def publiables(contributions: list[dict], actes: list[dict], medianes: dict,
               cliniques: dict, aujourd: date, retires: set[str] | None = None) -> list[dict]:
    """Déclarations publiables, rattachées à leur fiche et datées pour l'affichage."""
    par_id = {a['id']: a for a in actes}
    retires = retraits() if retires is None else retires
    out, par_jour = [], {}
    for c in sorted(contributions, key=lambda c: c['date']):
        if motif_rejet(c, par_id, medianes, cliniques, aujourd, retires) is None:
            groupe = (c['clinique'], c['acte'], c['date'][:10])
            par_jour[groupe] = par_jour.get(groupe, 0) + 1
            if par_jour[groupe] > MAX_PAR_JOUR_CLINIQUE:
                continue
            out.append({'acte': c['acte'], 'prix': c['prix'], 'annee': c['annee'],
                        'date': c['date'], 'date_fr': date_fr(c['date']),
                        'clinique': c['clinique'],
                        # Posé à la main après lecture de la facture jointe (date de la vérification)
                        **({'verifie': c['verifie']} if c.get('verifie') else {}),
                        **({'nature': 'devis'} if c.get('nature') == 'devis' else {})})
    return out


def par_fiche(signalements: list[dict]) -> dict[tuple[str, str], list[dict]]:
    """(clé de fiche, acte) → déclarations, les plus récentes d'abord, limitées."""
    groupes: dict[tuple[str, str], list[dict]] = {}
    for s in signalements:
        groupes.setdefault((s['clinique'], s['acte']), []).append(s)
    return {k: sorted(v, key=lambda s: s['date'], reverse=True)[:MAX_PAR_FICHE]
            for k, v in groupes.items()}
