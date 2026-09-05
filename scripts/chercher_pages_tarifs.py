"""
chercher_pages_tarifs.py — Repère les pages tarifaires des cliniques
=====================================================================
Teste les adresses classiques (/tarifs, /nos-tarifs...) puis cherche un lien
« tarif » sur la page d'accueil. Une page n'est retenue que si elle contient
au moins trois montants en euros.

Reprise automatique.

Usage :
    python3 scripts/chercher_pages_tarifs.py --lot 120
"""
import argparse, json, re, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import requests
from bs4 import BeautifulSoup

REP = Path(__file__).parent.parent / 'data'
CLINIQUES = REP / 'cliniques_france.json'
TROUVEES  = REP / 'pages_tarifs.json'
FAITES    = REP / 'tarifs_pages_faites.json'

# Le caractère € ne constitue pas une frontière de mot : \b casserait la détection
MONTANT = re.compile(r'\d{2,4}\s*(?:€|[Ee]uros?)')
ENTETE  = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) Chrome/120 Safari/537.36'}
EXCLUS_HOTES = ('vetorino.com', 'pagesjaunes', 'facebook', 'monrendezvousveto')

SUFFIXES = ['/nos-tarifs', '/tarifs', '/les-tarifs',

            '/tarifs/', '/honoraires']


def compte(texte): return len(MONTANT.findall(texte))


# Le champ « site » peut être erroné dans les sources : on vérifie que la page
# parle bien de médecine vétérinaire avant de retenir ses montants.
MOTS_VETO = ('vétérinaire', 'veterinaire', 'vaccination', 'stérilisation',
             'castration', 'consultation', 'chien', 'chat')


def est_veterinaire(texte: str) -> bool:
    t = texte.lower()
    return sum(1 for m in MOTS_VETO if m in t) >= 2


def chercher(base: str):
    base = base.rstrip('/').split('?')[0]
    for sfx in SUFFIXES:
        try:
            r = requests.get(base + sfx, timeout=2, headers=ENTETE)
            if r.status_code == 200 and compte(r.text) >= 3 and est_veterinaire(r.text):
                return base + sfx, compte(r.text)
        except Exception:
            pass
    try:
        r = requests.get(base, timeout=2, headers=ENTETE)
        if r.status_code != 200:
            return None, 0
        if not est_veterinaire(r.text):
            return None, 0
        if compte(r.text) >= 6:
            return base, compte(r.text)
        soup = BeautifulSoup(r.text, 'lxml')
        for a in soup.find_all('a', href=True)[:60]:
            if 'tarif' in (a.get_text(strip=True) + a['href']).lower():
                href = a['href']
                url = href if href.startswith('http') else base + '/' + href.lstrip('/')
                try:
                    r2 = requests.get(url, timeout=2, headers=ENTETE)
                    if r2.status_code == 200 and compte(r2.text) >= 3 and est_veterinaire(r2.text):
                        return url, compte(r2.text)
                except Exception:
                    pass
    except Exception:
        pass
    return None, 0


def main():
    p = argparse.ArgumentParser(); p.add_argument('--lot', type=int, default=0)
    args = p.parse_args()

    cliniques = json.load(open(CLINIQUES, encoding='utf-8'))
    trouvees = json.load(open(TROUVEES, encoding='utf-8')) if TROUVEES.exists() else {}
    faites = set(json.load(open(FAITES))) if FAITES.exists() else set()

    cibles = [c for c in cliniques
              if c.get('site', '').startswith('http')
              and (c.get('place_id') or str(c.get('osm_id'))) not in faites]
    if args.lot:
        cibles = cibles[:args.lot]
    print(f"{len(cibles)} sites à tester — {len(trouvees)} pages déjà trouvées")

    cibles = [c for c in cibles if not any(h in c['site'] for h in EXCLUS_HOTES)]

    def traiter(c):
        cle = c.get('place_id') or str(c.get('osm_id'))
        url, nb = chercher(c['site'])
        return cle, c, url, nb

    n = 0
    with ThreadPoolExecutor(max_workers=24) as pool:
        taches = [pool.submit(traiter, c) for c in cibles]
        # as_completed plutôt que map : un site lent ne bloque plus la file
        for i, t in enumerate(as_completed(taches)):
            cle, c, url, nb = t.result()
            if url:
                trouvees[cle] = {'nom': c['nom'], 'ville': c.get('ville', ''),
                                 'code_postal': c.get('code_postal', ''),
                                 'lat': c['lat'], 'lon': c['lon'],
                                 'telephone': c.get('telephone', ''),
                                 'url_tarifs': url, 'nb_montants': nb}
                n += 1
                print(f"  ✓ {nb:3d} | {c['nom'][:32]:32s} {url[:54]}", flush=True)
            faites.add(cle)
            if (i + 1) % 8 == 0:
                json.dump(trouvees, open(TROUVEES, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
                json.dump(sorted(faites), open(FAITES, 'w'))

    json.dump(trouvees, open(TROUVEES, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    json.dump(sorted(faites), open(FAITES, 'w'))
    print(f"\n✓ {n} nouvelles pages — total {len(trouvees)}")


if __name__ == '__main__':
    main()
