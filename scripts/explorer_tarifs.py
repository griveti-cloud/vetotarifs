"""
explorer_tarifs.py — Exploration profonde des sites de cliniques
=================================================================
Cherche les pages tarifaires au-delà des adresses évidentes : beaucoup de
cliniques publient leurs prix sur « services-et-honoraires », « prestations »
ou une page interne sans « tarif » dans l'adresse.

Écarte boutiques en ligne, blogs et articles : ils contiennent des montants
sans être des tarifs de soins.

Usage :
    python3 scripts/explorer_tarifs.py --lot 400
"""
import argparse, json, re, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

REP      = Path(__file__).parent.parent / 'data'
CLINIQUES = REP / 'cliniques_france.json'
PAGES     = REP / 'pages_tarifs.json'
FAITES    = REP / 'explore_faites.json'

ENTETE = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) Chrome/120 Safari/537.36'}
MONTANT = re.compile(r'\d{2,4}\s*(?:€|[Ee]uros?)')

# Actes vétérinaires : leur présence distingue un tarif de soins d'un prix de croquettes
ACTES = ('consultation', 'vaccination', 'vaccin', 'stérilisation', 'sterilisation',
         'castration', 'détartrage', 'detartrage', 'identification', 'puce',
         'euthanasie', 'radiographie', 'échographie', 'echographie', 'chirurgie',
         'anesthésie', 'anesthesie', 'ovariectomie', 'honoraire')

# Adresses à écarter : elles portent des montants sans être des tarifs de soins
URL_EXCLUES = ('shop', 'boutique', 'produit', 'aliment', 'croquette', 'pharmacie',
               'blog', 'actualite', 'actualité', 'article', 'conseil', 'race-de',
               'recrutement', 'emploi', 'panier', 'commande', 'compte', 'connexion',
               'mentions', 'cgv', 'confidentialite', 'plan-du-site',
               # Outils de réseau (« coût d'un chien par an ») : estimations, pas une grille
               '/outils/', 'cout-chien', 'cout-chat')

# Adresses prometteuses, explorées en premier
URL_PRIORITAIRES = ('tarif', 'honoraire', 'prix', 'prestation', 'service')

HOTES_EXCLUS = ('vetorino.com', 'pagesjaunes', 'facebook', 'monrendezvousveto', 'sevetys.fr')


def est_tarif(texte: str) -> tuple[bool, int]:
    """Une page tarifaire cite plusieurs montants ET plusieurs actes vétérinaires."""
    n = len(MONTANT.findall(texte))
    if n < 5:
        return False, n
    bas = texte.lower()
    actes = sum(1 for a in set(ACTES) if a in bas)
    return actes >= 3, n


def explorer(clinique: dict):
    base = clinique['site'].rstrip('/').split('?')[0]
    try:
        r = requests.get(base, timeout=6, headers=ENTETE)
        if r.status_code != 200:
            return None
        ok, n = est_tarif(r.text)
        if ok:
            return base, n
        dom = urlparse(base).netloc
        soup = BeautifulSoup(r.text, 'lxml')
        vus, candidats = set(), []
        for a in soup.find_all('a', href=True)[:80]:
            u = urljoin(base, a['href']).split('#')[0]
            p = urlparse(u)
            if p.netloc != dom or u in vus or u.rstrip('/') == base:
                continue
            if any(x in u.lower() for x in URL_EXCLUES):
                continue
            vus.add(u)
            candidats.append(u)
        # Les adresses prometteuses d'abord
        candidats.sort(key=lambda u: 0 if any(x in u.lower() for x in URL_PRIORITAIRES) else 1)
        for u in candidats[:12]:
            try:
                p = requests.get(u, timeout=5, headers=ENTETE)
                if p.status_code == 200:
                    ok, n = est_tarif(p.text)
                    if ok:
                        return u, n
            except Exception:
                pass
    except Exception:
        pass
    return None


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--lot', type=int, default=0)
    args = ap.parse_args()

    cliniques = json.load(open(CLINIQUES, encoding='utf-8'))
    pages = json.load(open(PAGES, encoding='utf-8')) if PAGES.exists() else {}
    faites = set(json.load(open(FAITES))) if FAITES.exists() else set()

    cibles = [c for c in cliniques
              if c.get('site', '').startswith('http')
              and (c.get('place_id') or str(c.get('osm_id'))) not in pages
              and (c.get('place_id') or str(c.get('osm_id'))) not in faites
              and not any(h in c['site'] for h in HOTES_EXCLUS)]
    if args.lot:
        cibles = cibles[:args.lot]
    print(f"{len(cibles)} sites à explorer — {len(pages)} pages déjà connues", flush=True)

    def traiter(c):
        return (c.get('place_id') or str(c.get('osm_id'))), c, explorer(c)

    n = 0
    with ThreadPoolExecutor(max_workers=22) as pool:
        for i, t in enumerate(as_completed([pool.submit(traiter, c) for c in cibles])):
            cle, c, res = t.result()
            if res:
                url, nb = res
                pages[cle] = {'nom': c['nom'], 'ville': c.get('ville', ''),
                              'code_postal': c.get('code_postal', ''),
                              'lat': c['lat'], 'lon': c['lon'],
                              'telephone': c.get('telephone', ''),
                              'url_tarifs': url, 'nb_montants': nb}
                n += 1
                print(f"  ✓ {nb:3d} | {c['nom'][:30]:30s} {url[:56]}", flush=True)
            faites.add(cle)
            if (i + 1) % 15 == 0:
                json.dump(pages, open(PAGES, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
                json.dump(sorted(faites), open(FAITES, 'w'))

    json.dump(pages, open(PAGES, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    json.dump(sorted(faites), open(FAITES, 'w'))
    print(f"\n✓ {n} nouvelles — total {len(pages)} pages tarifaires")


if __name__ == '__main__':
    main()
