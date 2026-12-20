"""
recherche_nouvelles_pages.py — Nouveau passage sur les sites sans prix
======================================================================
Relance chercher_pages_tarifs.py puis explorer_tarifs.py sur toutes les
cliniques qui ont un site mais aucune page de tarifs connue : un site a pu
publier ses prix depuis le dernier passage (octobre 2026).
Extrait ensuite les prix des seules pages nouvelles, sans toucher à
cliniques_france.json : l'intégration se fait après relecture.

Sorties : data/recherche_nouvelles_pages.json et rapport-recherche.md

Usage (doit joindre les sites des cliniques, donc par GitHub) :
    python3 scripts/recherche_nouvelles_pages.py
"""
import json, subprocess, sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

RACINE = Path(__file__).parent.parent
REP = RACINE / 'data'
sys.path.insert(0, str(RACINE / 'scripts'))
from collecte_tarifs import collecter_clinique  # noqa: E402

cle = lambda c: c.get('place_id') or str(c.get('osm_id'))
cliniques = json.load(open(REP / 'cliniques_france.json', encoding='utf-8'))
pages = json.load(open(REP / 'pages_tarifs.json', encoding='utf-8'))
avant = set(pages)

# Ne sont sautées que les cliniques déjà dotées d'une page de tarifs.
deja = sorted({cle(c) for c in cliniques if c.get('url_tarifs') or c.get('tarifs')} | avant)
for nom in ('tarifs_pages_faites.json', 'explore_faites.json'):
    json.dump(deja, open(REP / nom, 'w'))
a_tester = sum(1 for c in cliniques if c.get('site', '').startswith('http') and cle(c) not in set(deja))
print(f"{a_tester} cliniques avec un site et sans page de tarifs", flush=True)

for script in ('chercher_pages_tarifs.py', 'explorer_tarifs.py'):
    subprocess.run([sys.executable, str(RACINE / 'scripts' / script)], check=True)

pages = json.load(open(REP / 'pages_tarifs.json', encoding='utf-8'))
nouvelles = {k: v for k, v in pages.items() if k not in avant}
print(f"{len(nouvelles)} pages nouvelles : extraction", flush=True)

def traiter(item):
    k, p = item
    try:
        res = collecter_clinique(p['url_tarifs'], p['nom'], p.get('ville', ''), p.get('code_postal', ''))
    except Exception as e:  # une page en panne ne doit pas arrêter le passage
        res = {'statut': 'erreur', 'message': str(e)[:80], 'tarifs': []}
    res.update({'nom': p['nom'], 'ville': p.get('ville', ''), 'code_postal': p.get('code_postal', ''),
                'url_tarifs': p['url_tarifs'], 'nb_montants': p.get('nb_montants')})
    return k, res

resultats = {}
with ThreadPoolExecutor(max_workers=12) as pool:
    for t in as_completed([pool.submit(traiter, i) for i in nouvelles.items()]):
        k, res = t.result()
        resultats[k] = res
json.dump(resultats, open(REP / 'recherche_nouvelles_pages.json', 'w', encoding='utf-8'),
          ensure_ascii=False, indent=1)

avec_prix = {k: r for k, r in resultats.items() if r.get('statut') == 'ok' and r.get('tarifs')}
actes = Counter(t.get('acte') or t.get('acte_id') or '?' for r in avec_prix.values() for t in r['tarifs'])
lignes = [
    '# Recherche de nouvelles pages de tarifs', '',
    f'- Cliniques testées (site, sans page connue) : {a_tester}',
    f'- Pages nouvelles trouvées : {len(nouvelles)}',
    f'- Pages avec au moins un prix extrait : {len(avec_prix)}',
    f'- Prix extraits : {sum(len(r["tarifs"]) for r in avec_prix.values())}', '',
    '## Prix par acte', '', *[f'- {a} : {n}' for a, n in actes.most_common()], '',
    '## Pages', '',
    *[f'- {r["nom"]} ({r.get("ville","")}) : {len(r.get("tarifs") or [])} prix, statut {r.get("statut")} — {r["url_tarifs"]}'
      for r in sorted(resultats.values(), key=lambda r: -len(r.get('tarifs') or []))],
]
(RACINE / 'rapport-recherche.md').write_text('\n'.join(lignes) + '\n', encoding='utf-8')
print('\n'.join(lignes[:8]))
