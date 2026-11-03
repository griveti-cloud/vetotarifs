"""
pages_garde.py — Pages « vétérinaire de garde » proposées à Google
==================================================================
Une page de garde liste les numéros des cliniques proches : d'une ville à
l'autre, ce sont souvent les mêmes. Le 3 novembre 2026, les 985 pages du plan
du site (29 % de ses adresses) avaient rapporté 12 clics en 3 mois. Google
range « plusieurs pages qui ciblent des régions ou des villes spécifiques »
parmi les pages satellites, et recommande de concentrer l'exploration sur le
contenu unique.

Seules les villes de data/garde_indexees.json sont indexables et figurent au
plan du site ; les autres pages restent en ligne, en noindex. Règle partagée
par generation.py (balise robots) et pages_annexes.py (plan du site).
"""
from __future__ import annotations

import json
from pathlib import Path

FICHIER = Path(__file__).parent.parent / 'data' / 'garde_indexees.json'
VILLES: frozenset[str] = frozenset(
    json.loads(FICHIER.read_text(encoding='utf-8'))['villes'] if FICHIER.exists() else [])


def indexable(acte: dict, slug_ville: str) -> bool:
    """Vrai pour toute page qui n'est pas une page de garde, et pour les villes retenues."""
    return not acte.get('sans_tarif') or slug_ville in VILLES
