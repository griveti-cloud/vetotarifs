"""
decouvrir_places.py — Découvre les cliniques absentes d'OpenStreetMap
======================================================================
Interroge Google Places ville par ville et retient tout établissement
vétérinaire situé dans un rayon donné. La déduplication se fait sur
l'identifiant de lieu Google, puis sur la proximité géographique.

Reprise automatique : l'avancement est sauvegardé après chaque ville.

Usage :
    GOOGLE_PLACES_KEY=... python3 scripts/decouvrir_places.py --lot 90
"""
import argparse
import json
import math
import os
import time
from pathlib import Path

import requests

REP = Path(__file__).parent.parent / 'data'
FICHIER_VILLES = REP / 'villes.json'
DECOUVERTES    = REP / 'cliniques_places.json'
AVANCEMENT     = REP / 'places_villes_faites.json'

URL = "https://places.googleapis.com/v1/places:searchText"
CHAMPS = ('places.id,places.displayName,places.formattedAddress,places.websiteUri,'
          'places.nationalPhoneNumber,places.rating,places.userRatingCount,'
          'places.location,places.primaryType,places.addressComponents,nextPageToken')

RAYON_M   = 9000.0   # biais de recherche autour du centre-ville
RAYON_KM  = 11.0     # au-delà, on écarte : la clinique relève d'une autre commune
PAGES_MAX = 2        # 20 résultats par page


def distance_km(lat1, lon1, lat2, lon2):
    R = 6371.0
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    a = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return R * 2 * math.asin(math.sqrt(a))


def chercher_ville(ville: dict, cle: str) -> list[dict]:
    lieux, token = [], None
    for _ in range(PAGES_MAX):
        corps = {'textQuery': f"vétérinaire {ville['nom']}",
                 'languageCode': 'fr', 'maxResultCount': 20,
                 'locationBias': {'circle': {
                     'center': {'latitude': ville['lat'], 'longitude': ville['lon']},
                     'radius': RAYON_M}}}
        if token:
            corps['pageToken'] = token
        try:
            r = requests.post(URL, timeout=15,
                              headers={'Content-Type': 'application/json',
                                       'X-Goog-Api-Key': cle,
                                       'X-Goog-FieldMask': CHAMPS},
                              json=corps)
            if r.status_code != 200:
                break
            j = r.json()
            lieux += j.get('places', [])
            token = j.get('nextPageToken')
            if not token:
                break
            time.sleep(0.15)
        except Exception:
            break
    return lieux


def extraire_commune(lieu: dict) -> tuple[str, str]:
    """Retourne (commune, code_postal) depuis les composants d'adresse."""
    ville = cp = ''
    for comp in lieu.get('addressComponents', []):
        types = comp.get('types', [])
        if 'locality' in types and not ville:
            ville = comp.get('longText', '')
        if 'postal_code' in types and not cp:
            cp = comp.get('longText', '')
    return ville, cp


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--lot', type=int, default=0)
    args = p.parse_args()

    cle = os.environ.get('GOOGLE_PLACES_KEY')
    if not cle:
        raise SystemExit("Variable GOOGLE_PLACES_KEY absente.")

    villes = [v for v in json.load(open(FICHIER_VILLES, encoding='utf-8')) if v.get('lat')]
    trouvees = json.load(open(DECOUVERTES, encoding='utf-8')) if DECOUVERTES.exists() else {}
    faites = set(json.load(open(AVANCEMENT))) if AVANCEMENT.exists() else set()

    cibles = [v for v in villes if v['slug'] not in faites]
    if args.lot:
        cibles = cibles[:args.lot]
    print(f"{len(cibles)} villes à traiter — {len(trouvees)} cliniques déjà collectées")

    ajoutees = 0
    for i, v in enumerate(cibles):
        for lieu in chercher_ville(v, cle):
            pid = lieu.get('id')
            if not pid or pid in trouvees:
                continue
            # Places renvoie aussi pharmacies, animaleries et pensions :
            # on ne garde que les établissements de soins vétérinaires.
            if lieu.get('primaryType') != 'veterinary_care':
                continue
            loc = lieu.get('location', {})
            la, lo = loc.get('latitude'), loc.get('longitude')
            if la is None or distance_km(v['lat'], v['lon'], la, lo) > RAYON_KM:
                continue
            commune, cp = extraire_commune(lieu)
            trouvees[pid] = {
                'place_id':    pid,
                'nom':         lieu.get('displayName', {}).get('text', ''),
                'adresse':     lieu.get('formattedAddress', ''),
                'ville':       commune,
                'code_postal': cp,
                'telephone':   lieu.get('nationalPhoneNumber', ''),
                'site':        lieu.get('websiteUri', ''),
                'note':        lieu.get('rating'),
                'nb_avis':     lieu.get('userRatingCount', 0),
                'type':        lieu.get('primaryType', ''),
                'lat':         la,
                'lon':         lo,
            }
            ajoutees += 1
        faites.add(v['slug'])

        if (i + 1) % 20 == 0:
            json.dump(trouvees, open(DECOUVERTES, 'w', encoding='utf-8'),
                      ensure_ascii=False, indent=1)
            json.dump(sorted(faites), open(AVANCEMENT, 'w'))
            print(f"  {i+1}/{len(cibles)} villes — {len(trouvees)} cliniques ({ajoutees} ajoutées)")

    json.dump(trouvees, open(DECOUVERTES, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    json.dump(sorted(faites), open(AVANCEMENT, 'w'))
    print(f"\n✓ {ajoutees} nouvelles — total {len(trouvees)} cliniques Places")


if __name__ == '__main__':
    main()
