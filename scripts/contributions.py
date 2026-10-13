"""
contributions.py — Prix signalés par les propriétaires
======================================================
Les formulaires « Vous connaissez un tarif ? » envoient, via Formspree, un
prix payé, un acte, une ville et une année. Ces signalements sont anonymes et
invérifiables : ils sont affichés à part, sous le nom « prix signalés par des
propriétaires », et ne sont jamais mêlés aux prix publiés par les cliniques,
aux fourchettes ni au baromètre.

Données : data/contributions.json, une contribution par ligne, alimenté par
scripts/importer_contributions.py. Champs : date (du signalement), acte, prix,
ville, annee (du paiement), page (adresse d'où le formulaire a été envoyé,
facultative), clinique (jamais affichée), ecarte / motif (modération manuelle).

Un signalement est publié s'il désigne un acte tarifé du comparateur, une
commune française reconnue, une année récente, et un prix compris entre 0,4 et
3 fois la médiane de l'acte : les mêmes bornes que les ajouts automatiques.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from datetime import date
from pathlib import Path

from regles_tarifs import BORNES_AJOUT, date_fr

FICHIER = Path(__file__).parent.parent / 'data' / 'contributions.json'
FICHIER_COMMUNES = Path(__file__).parent.parent / 'data' / 'communes_france.json'
ANCIENNETE_MAX_ANS = 2        # un prix payé il y a plus de deux ans n'aide plus personne
MAX_PAR_PAGE = 10
# Au-delà, une même journée, un même acte et une même commune ressemblent à un
# envoi en rafale : seuls les premiers signalements sont retenus.
MAX_PAR_JOUR_COMMUNE = 3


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


class Localisateur:
    """Retrouve la commune d'un signalement : d'abord la page d'envoi, puis le nom."""

    def __init__(self, villes: list[dict], chemin_communes: Path = FICHIER_COMMUNES):
        self.par_slug = {v['slug']: v for v in villes if v.get('lat')}
        self.par_nom: dict[str, list[tuple[int, str, float, float]]] = {}
        # Les villes dotées d'une page passent devant leurs homonymes
        for v in villes:
            if v.get('lat'):
                self.par_nom.setdefault(normaliser(v['nom']), []).append(
                    (10 ** 9, v['nom'], v['lat'], v['lon']))
        if chemin_communes.exists():
            for insee, nom, _, lat, lon, pop in json.loads(chemin_communes.read_text(encoding='utf-8')):
                self.par_nom.setdefault(normaliser(nom), []).append((pop, nom, lat, lon))

    def localiser(self, contribution: dict) -> tuple[str, float, float] | None:
        m = re.match(r'/tarifs/[a-z0-9-]+/([a-z0-9-]+)/', contribution.get('page') or '')
        if m and m.group(1) in self.par_slug:
            v = self.par_slug[m.group(1)]
            # La page pré-remplit sa ville ; un visiteur peut l'avoir corrigée
            if normaliser(contribution.get('ville', '')) in ('', normaliser(v['nom'])):
                return v['nom'], v['lat'], v['lon']
        candidats = self.par_nom.get(normaliser(contribution.get('ville', '')))
        if not candidats:
            return None
        _, nom, lat, lon = max(candidats, key=lambda c: c[0])
        return nom, lat, lon


def motif_rejet(c: dict, actes: dict, medianes: dict, lieu, aujourd: date) -> str | None:
    """Raison de ne pas publier un signalement, ou None."""
    if c.get('ecarte'):
        return c.get('motif') or 'écarté à la relecture'
    acte = actes.get(c.get('acte'))
    if not acte or acte.get('sans_tarif'):
        return 'acte inconnu'
    prix, med = c.get('prix'), medianes.get(c['acte'])
    if not isinstance(prix, int) or not med:
        return 'prix illisible'
    bas, haut = BORNES_AJOUT
    if not bas * med <= prix <= haut * med:
        return f"prix hors de [{bas} ; {haut}] fois la médiane ({med} €)"
    jour = date.fromisoformat(c['date'])
    annee = c.get('annee')
    if not isinstance(annee, int) or annee > jour.year or annee < aujourd.year - ANCIENNETE_MAX_ANS:
        return 'année de paiement invraisemblable ou trop ancienne'
    if not lieu:
        return 'commune introuvable'
    return None


def publiables(contributions: list[dict], actes: list[dict], medianes: dict,
               localisateur: Localisateur, aujourd: date) -> list[dict]:
    """Signalements publiables, localisés et datés pour l'affichage."""
    par_id = {a['id']: a for a in actes}
    out, par_jour = [], {}
    for c in sorted(contributions, key=lambda c: c['date']):
        lieu = localisateur.localiser(c)
        if motif_rejet(c, par_id, medianes, lieu, aujourd) is None:
            groupe = (c['acte'], lieu[0], c['date'][:10])
            par_jour[groupe] = par_jour.get(groupe, 0) + 1
            if par_jour[groupe] > MAX_PAR_JOUR_COMMUNE:
                continue
            out.append({'acte': c['acte'], 'prix': c['prix'], 'annee': c['annee'],
                        'date': c['date'], 'date_fr': date_fr(c['date']),
                        'commune': lieu[0], 'lat': lieu[1], 'lon': lieu[2]})
    return out


def autour(signalements: list[dict], acte_id: str, lat: float, lon: float,
           rayon_km: float) -> list[dict]:
    """Signalements d'un acte dans un rayon, les plus récents d'abord."""
    proches = []
    for s in signalements:
        if s['acte'] != acte_id:
            continue
        d = distance_km(lat, lon, s['lat'], s['lon'])
        if d <= rayon_km:
            proches.append({**s, 'distance_km': round(d)})
    return sorted(proches, key=lambda s: s['date'], reverse=True)[:MAX_PAR_PAGE]
