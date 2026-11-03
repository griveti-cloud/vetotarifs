"""
courriels.py — Adresses de contact des cliniques, pour le lien « Écrire »
=========================================================================
Les adresses viennent de scripts/collecter_courriels.py (data/courriels.json).
Ce sont des adresses génériques, affichées par la clinique sur son propre
site, et la clinique est une société.

Elles ne sont jamais écrites en clair dans les pages : elles y sont encodées,
puis révélées au clic par static/js/courriel.js, pour ne pas les livrer aux
robots qui ramassent les adresses. Un retrait (data/courriels_retires.json)
s'applique dès la génération suivante, sans attendre un nouveau relevé.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

REP_DONNEES = Path(__file__).parent.parent / 'data'

_ADRESSES: dict[str, str] | None = None


def cle(c: dict) -> str:
    """Même clé que le relevé (actualiser_tarifs.cle)."""
    return c.get('place_id') or str(c.get('osm_id'))


def encoder(adresse: str) -> str:
    return base64.b64encode(adresse[::-1].encode('ascii')).decode('ascii')


def decoder(code: str) -> str:
    return base64.b64decode(code).decode('ascii')[::-1]


def charger(rep: Path = REP_DONNEES) -> dict[str, str]:
    """clé de clinique → adresse, retraits déduits."""
    global _ADRESSES
    chemin, retraits = rep / 'courriels.json', rep / 'courriels_retires.json'
    adresses = json.loads(chemin.read_text(encoding='utf-8')) if chemin.exists() else {}
    r = json.loads(retraits.read_text(encoding='utf-8')).get('retraits', []) if retraits.exists() else []
    cles = {str(x['cle']) for x in r if x.get('cle')}
    exclues = {x['courriel'].lower() for x in r if x.get('courriel')}
    _ADRESSES = {k: v['courriel'] for k, v in adresses.items()
                 if k not in cles and v['courriel'].lower() not in exclues}
    return _ADRESSES


def code(c: dict) -> str:
    """Adresse encodée de la clinique, ou chaîne vide."""
    if _ADRESSES is None:
        charger()
    a = _ADRESSES.get(cle(c))
    return encoder(a) if a else ''
