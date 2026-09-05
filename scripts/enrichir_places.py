"""
enrichir_places.py — Complète les fiches cliniques via Google Places
=====================================================================
Pour chaque clinique d'OpenStreetMap, interroge Google Places et récupère
site web, téléphone, note et nombre d'avis. Une correspondance n'est retenue
que si le lieu trouvé se situe à moins d'un kilomètre du point OSM.

Reprise automatique : l'avancement est sauvegardé tous les 20 appels.

Usage :
    GOOGLE_PLACES_KEY=... python3 scripts/enrichir_places.py --lot 300
"""
import argparse
import json
import math
import os
import time
from pathlib import Path

import requests

REP = Path(__file__).parent.parent / 'data'
FICHIER_OSM = REP / 'cliniques_osm_france.json'
PLACES      = REP / 'places.json'

URL = "https://places.googleapis.com/v1/places:searchText"
CHAMPS = ('places.displayName,places.formattedAddress,places.websiteUri,'
          'places.nationalPhoneNumber,places.rating,places.userRatingCount,'
          'places.location,places.id')

SEUIL_KM = 1.0   # au-delà, on considère que ce n'est pas la même clinique


def distance_km(lat1, lon1, lat2, lon2):
    R = 6371.0
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    a = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return R * 2 * math.asin(math.sqrt(a))


def interroger(requete: str, cle: str):
    try:
        r = requests.post(URL, timeout=15,
                          headers={'Content-Type': 'application/json',
                                   'X-Goog-Api-Key': cle,
                                   'X-Goog-FieldMask': CHAMPS},
                          json={'textQuery': requete, 'languageCode': 'fr',
                                'maxResultCount': 1})
        if r.status_code != 200:
            return None, r.status_code
        return (r.json().get('places') or [None])[0], 200
    except Exception:
        return None, 'ERR'


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--lot', type=int, default=0, help='nombre de cliniques à traiter')
    p.add_argument('--pause', type=float, default=0.1)
    args = p.parse_args()

    cle = os.environ.get('GOOGLE_PLACES_KEY')
    if not cle:
        raise SystemExit("Variable GOOGLE_PLACES_KEY absente.")

    cliniques = json.load(open(FICHIER_OSM, encoding='utf-8'))
    resultats = json.load(open(PLACES, encoding='utf-8')) if PLACES.exists() else {}

    cibles = [c for c in cliniques if str(c.get('osm_id')) not in resultats]
    if args.lot:
        cibles = cibles[:args.lot]

    print(f"{len(cibles)} cliniques à traiter — {len(resultats)} déjà enrichies")
    n_ok = n_loin = n_vide = 0

    for i, c in enumerate(cibles):
        oid = str(c.get('osm_id'))
        requete = f"{c['nom']} {c.get('adresse','')} {c.get('ville','')}".strip()
        lieu, code = interroger(requete, cle)

        if not lieu:
            resultats[oid] = {'statut': 'aucun_resultat'}
            n_vide += 1
        else:
            loc = lieu.get('location', {})
            d = distance_km(c['lat'], c['lon'],
                            loc.get('latitude', 0), loc.get('longitude', 0))
            if d > SEUIL_KM:
                resultats[oid] = {'statut': 'trop_loin', 'distance_km': round(d, 2)}
                n_loin += 1
            else:
                resultats[oid] = {
                    'statut':      'ok',
                    'place_id':    lieu.get('id', ''),
                    'nom':         lieu.get('displayName', {}).get('text', ''),
                    'adresse':     lieu.get('formattedAddress', ''),
                    'site':        lieu.get('websiteUri', ''),
                    'telephone':   lieu.get('nationalPhoneNumber', ''),
                    'note':        lieu.get('rating'),
                    'nb_avis':     lieu.get('userRatingCount', 0),
                    'distance_km': round(d, 3),
                }
                n_ok += 1

        if (i + 1) % 20 == 0:
            json.dump(resultats, open(PLACES, 'w', encoding='utf-8'),
                      ensure_ascii=False, indent=1)
            print(f"  {i+1}/{len(cibles)} — {n_ok} valides, {n_loin} écartées, {n_vide} vides")
        time.sleep(args.pause)

    json.dump(resultats, open(PLACES, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print(f"\n✓ {n_ok} valides · {n_loin} écartées · {n_vide} sans résultat")
    print(f"  Total enrichi : {sum(1 for v in resultats.values() if v.get('statut')=='ok')}")


if __name__ == '__main__':
    main()
