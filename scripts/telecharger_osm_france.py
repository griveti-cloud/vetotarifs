"""
telecharger_osm_france.py
=========================
Télécharge toutes les cliniques vétérinaires de France via Overpass API,
département par département, avec reprise sur interruption.

Usage :
    python scripts/telecharger_osm_france.py
    python scripts/telecharger_osm_france.py --dep 75  # un seul département
"""
import argparse
import json
import math
import re
import time
from pathlib import Path

import requests

REP_DATA = Path(__file__).parent.parent / 'data'
FICHIER_OSM = REP_DATA / 'cliniques_osm_france.json'
FICHIER_PROGRESS = REP_DATA / 'osm_progress.json'

HEADERS = {'User-Agent': 'VetoTarifs/1.0 (contact@vetotarifs.fr)'}

# Tous les départements métropolitains + Corse
DEPARTEMENTS = (
    [f"{i:02d}" for i in range(1, 20)] +
    ['2A', '2B'] +
    [f"{i:02d}" for i in range(21, 96)]
)

def requete_overpass(dep: str, tentatives: int = 3) -> list:
    """Requête Overpass pour un département donné."""
    # Utiliser l'INSEE pour requêter par département
    # Format : ref:INSEE commence par le code département
    query = f"""
[out:json][timeout:30];
(
  node["amenity"="veterinary"]["addr:postcode"~"^{dep}"];
  node["amenity"="veterinary"]["addr:city"]["addr:country"="FR"];
);
out body;
"""
    # Fallback plus large si le premier est vide
    query_large = f"""
[out:json][timeout:30];
area["ref:INSEE"~"^{dep}\\d{{3}}$"]["admin_level"="8"]->.communes;
node["amenity"="veterinary"](area.communes);
out body;
"""
    url = 'https://overpass-api.de/api/interpreter'
    
    for tentative in range(tentatives):
        try:
            r = requests.post(url, data={'data': query_large}, timeout=40, headers=HEADERS)
            if r.status_code == 200 and r.text.strip().startswith('{'):
                elements = r.json().get('elements', [])
                if elements:
                    return elements
            # Essayer requête par code postal si la première échoue
            r2 = requests.post(url, data={'data': query}, timeout=40, headers=HEADERS)
            if r2.status_code == 200 and r2.text.strip().startswith('{'):
                return r2.json().get('elements', [])
        except Exception as e:
            print(f"    Tentative {tentative+1}/{tentatives} échouée : {e}")
            time.sleep(5 * (tentative + 1))
    return []


def normaliser_element(e: dict, dep: str) -> dict | None:
    """Convertit un élément OSM en fiche clinique."""
    lat = e.get('lat')
    lon = e.get('lon')
    if not lat or not lon:
        return None
    tags = e.get('tags', {})
    return {
        'osm_id':      e.get('id'),
        'nom':         tags.get('name', 'Cabinet vétérinaire'),
        'adresse':     ' '.join(filter(None, [
                           tags.get('addr:housenumber', ''),
                           tags.get('addr:street', ''),
                       ])),
        'ville':       tags.get('addr:city', tags.get('addr:town', tags.get('addr:village', ''))),
        'code_postal': tags.get('addr:postcode', ''),
        'telephone':   tags.get('phone', tags.get('contact:phone', '')),
        'site':        tags.get('website', tags.get('contact:website', '')),
        'departement': dep,
        'lat':         lat,
        'lon':         lon,
    }


def charger_existants() -> tuple[list, set, set]:
    """Charge les cliniques déjà téléchargées et les départements traités."""
    cliniques = []
    deps_faits = set()
    osm_ids = set()
    
    if FICHIER_OSM.exists():
        with open(FICHIER_OSM, encoding='utf-8') as f:
            cliniques = json.load(f)
        osm_ids = {c.get('osm_id') for c in cliniques if c.get('osm_id')}
    
    if FICHIER_PROGRESS.exists():
        with open(FICHIER_PROGRESS) as f:
            deps_faits = set(json.load(f))
    
    return cliniques, deps_faits, osm_ids


def sauvegarder(cliniques: list, deps_faits: set):
    with open(FICHIER_OSM, 'w', encoding='utf-8') as f:
        json.dump(cliniques, f, ensure_ascii=False, indent=2)
    with open(FICHIER_PROGRESS, 'w') as f:
        json.dump(sorted(deps_faits), f)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dep', type=str, default=None, help='Département unique à traiter')
    args = parser.parse_args()
    
    cliniques, deps_faits, osm_ids = charger_existants()
    print(f"Reprise : {len(cliniques)} cliniques, {len(deps_faits)} départements déjà traités")
    
    deps_a_traiter = [args.dep] if args.dep else DEPARTEMENTS
    deps_a_traiter = [d for d in deps_a_traiter if d not in deps_faits]
    
    if not deps_a_traiter:
        print("Tous les départements déjà traités.")
        return
    
    print(f"{len(deps_a_traiter)} départements à traiter\n")
    total_ajoutes = 0
    
    for i, dep in enumerate(deps_a_traiter):
        print(f"[{i+1}/{len(deps_a_traiter)}] Département {dep}...", end=' ', flush=True)
        elements = requete_overpass(dep)
        
        ajoutes = 0
        for e in elements:
            osm_id = e.get('id')
            if osm_id in osm_ids:
                continue
            fiche = normaliser_element(e, dep)
            if fiche:
                cliniques.append(fiche)
                osm_ids.add(osm_id)
                ajoutes += 1
        
        deps_faits.add(dep)
        total_ajoutes += ajoutes
        print(f"{len(elements)} trouvées, {ajoutes} nouvelles → total {len(cliniques)}")
        
        # Sauvegarder tous les 5 départements
        if (i + 1) % 5 == 0:
            sauvegarder(cliniques, deps_faits)
        
        time.sleep(2)  # Respecter l'API Overpass
    
    sauvegarder(cliniques, deps_faits)
    print(f"\n✓ Terminé : {len(cliniques)} cliniques au total ({total_ajoutes} nouvelles)")
