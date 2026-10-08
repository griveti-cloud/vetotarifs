"""
telecharger_communes.py — Liste officielle des communes françaises
==================================================================
Télécharge depuis geo.api.gouv.fr (service public de l'État) toutes les
communes avec leurs codes postaux, leur centre et leur population. La recherche
du site s'en sert pour trouver n'importe quelle commune, même sans page dédiée :
elle mène alors à la page de la ville la plus proche.

Lancé par .github/workflows/communes.yml (chaque 15 janvier, les fusions de
communes prenant effet au 1er janvier) ou à la main.

Écrit data/communes_france.json, une commune par ligne :
    [code INSEE, nom, [codes postaux], latitude, longitude, population]

Usage :
    python3 scripts/telecharger_communes.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import requests

SORTIE = Path(__file__).parent.parent / 'data' / 'communes_france.json'
API = ('https://geo.api.gouv.fr/departements/{}/communes'
       '?fields=nom,code,codesPostaux,centre,population&format=json')
DEPARTEMENTS = ([f'{i:02d}' for i in range(1, 96) if i != 20]
                + ['2A', '2B', '971', '972', '973', '974', '976'])
# La France compte environ 34 900 communes : en dessous, le téléchargement
# est incomplet et l'ancien fichier est conservé.
MINIMUM = 34_000


def telecharger(dep: str) -> list[dict]:
    for essai in range(5):
        try:
            r = requests.get(API.format(dep), timeout=30)
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            attente = 2 ** essai
            print(f"  {dep} : {e} — nouvel essai dans {attente} s", flush=True)
            time.sleep(attente)
    raise RuntimeError(f"département {dep} introuvable après 5 essais")


def main() -> int:
    communes = []
    for dep in DEPARTEMENTS:
        lot = telecharger(dep)
        for c in lot:
            centre = (c.get('centre') or {}).get('coordinates')
            if not centre or not c.get('codesPostaux'):
                continue
            communes.append([c['code'], c['nom'], sorted(c['codesPostaux']),
                             round(centre[1], 4), round(centre[0], 4),
                             c.get('population') or 0])
        time.sleep(0.2)
    communes.sort(key=lambda c: c[0])
    print(f"{len(communes)} communes téléchargées")
    if len(communes) < MINIMUM:
        print(f"Moins de {MINIMUM} communes : fichier existant conservé.")
        return 1
    SORTIE.write_text('[\n' + ',\n'.join(json.dumps(c, ensure_ascii=False) for c in communes)
                      + '\n]\n', encoding='utf-8')
    print(f"✓ {SORTIE}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
