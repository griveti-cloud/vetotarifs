"""
extraire_tarifs.py — Extrait les prix depuis les pages tarifaires repérées
===========================================================================
Reprend la logique de collecte_tarifs.py, appliquée aux pages trouvées par
chercher_pages_tarifs.py, en parallèle et avec reprise automatique.

Usage :
    python3 scripts/extraire_tarifs.py --lot 120
"""
import argparse, json, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from collecte_tarifs import collecter_clinique

REP = Path(__file__).parent.parent / 'data'
PAGES   = REP / 'pages_tarifs.json'
SORTIE  = REP / 'tarifs_france.json'


def main():
    p = argparse.ArgumentParser(); p.add_argument('--lot', type=int, default=0)
    args = p.parse_args()

    pages = json.load(open(PAGES, encoding='utf-8'))
    faits = json.load(open(SORTIE, encoding='utf-8')) if SORTIE.exists() else {}

    cibles = [(k, v) for k, v in pages.items() if k not in faits]
    if args.lot:
        cibles = cibles[:args.lot]
    print(f"{len(cibles)} pages à analyser — {len(faits)} déjà traitées")

    def traiter(item):
        cle, p = item
        try:
            res = collecter_clinique(p['url_tarifs'], p['nom'],
                                     p.get('ville', ''), p.get('code_postal', ''))
        except Exception as e:
            res = {'statut': 'erreur', 'message': str(e)[:80], 'tarifs': []}
        res.update({'lat': p['lat'], 'lon': p['lon'],
                    'telephone': p.get('telephone', ''),
                    'url_tarifs': p['url_tarifs']})
        return cle, res

    n_ok = n_tarifs = 0
    with ThreadPoolExecutor(max_workers=16) as pool:
        taches = [pool.submit(traiter, c) for c in cibles]
        for i, t in enumerate(as_completed(taches)):
            cle, res = t.result()
            faits[cle] = res
            if res.get('statut') == 'ok' and res.get('tarifs'):
                n_ok += 1
                n_tarifs += len(res['tarifs'])
            if (i + 1) % 15 == 0:
                json.dump(faits, open(SORTIE, 'w', encoding='utf-8'),
                          ensure_ascii=False, indent=1)
                print(f"  {i+1}/{len(cibles)} — {n_ok} cliniques, {n_tarifs} tarifs", flush=True)

    json.dump(faits, open(SORTIE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    total_ok = sum(1 for v in faits.values() if v.get('statut') == 'ok' and v.get('tarifs'))
    print(f"\n✓ {total_ok} cliniques avec tarifs sur {len(faits)} pages analysées")


if __name__ == '__main__':
    main()
