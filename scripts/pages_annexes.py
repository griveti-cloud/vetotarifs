"""
pages_annexes.py — Pages d'index, sitemap et pages légales
===========================================================
Génère tout ce qui n'est pas une page ville × acte :
  /                        page d'accueil
  /tarifs/                 index des actes
  /tarifs/<acte>/          index des villes pour un acte
  /mentions-legales/
  /methode/
  /referencer-votre-clinique/
  /sitemap.xml + /sitemaps/*.xml
  /robots.txt
  /404.html

Usage :
    VETO_SORTIE=/chemin/dist python3 scripts/pages_annexes.py
"""
import hashlib
import json
import os
import re
from datetime import date
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

REP_PROJET  = Path(__file__).parent.parent
REP_DONNEES = REP_PROJET / 'data'
REP_GAB     = REP_PROJET / 'gabarits'
REP_SORTIE  = Path(os.environ.get('VETO_SORTIE', REP_PROJET / 'dist'))

DOMAINE = 'https://vetotarifs.fr'
MOIS_FR = ['', 'janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet',
           'août', 'septembre', 'octobre', 'novembre', 'décembre']


# Ce qui fait varier le prix, par acte. Texte explicatif, aucune donnée chiffrée
# inventée : les chiffres affichés proviennent tous des tarifs collectés.
# Facteurs de variation, partagés avec le générateur de pages locales
with open(Path(__file__).parent.parent / 'data' / 'facteurs.json', encoding='utf-8') as _f:
    FACTEURS = {k: [tuple(x) for x in v] for k, v in json.load(_f).items()}

AUJ   = date.today()
ANNEE = AUJ.year
MOIS  = MOIS_FR[AUJ.month]


def minifier(html: str) -> str:
    html = re.sub(r'\n\s+', '\n', html)
    html = re.sub(r'>\s+<', '><', html)
    html = re.sub(r'\n{2,}', '\n', html)
    html = re.sub(r'<!--(?!\[if).*?-->', '', html, flags=re.DOTALL)
    return html.strip()


def ecrire(chemin_rel: str, contenu: str, minif: bool = True):
    """Écrit un fichier dans dist/. chemin_rel sans slash initial."""
    dest = REP_SORTIE / chemin_rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(minifier(contenu) if minif else contenu, encoding='utf-8')


def empreinte_js() -> str:
    h = hashlib.md5()
    rep = REP_PROJET / 'static' / 'js'
    for f in sorted(rep.glob('*.js')) if rep.exists() else []:
        h.update(f.read_bytes())
    return h.hexdigest()[:8]


def empreinte_css() -> str:
    p = REP_PROJET / 'static' / 'css' / 'style.css'
    if not p.exists():
        return '0'
    return hashlib.md5(p.read_bytes()).hexdigest()[:8]


def charger():
    with open(REP_DONNEES / 'villes.json', encoding='utf-8') as f:
        villes = [v for v in json.load(f) if v.get('lat')]
    with open(REP_DONNEES / 'actes.json', encoding='utf-8') as f:
        actes = json.load(f)
    # Base unifiée : contacts, notes Google et tarifs dans un seul fichier
    with open(REP_DONNEES / 'cliniques_france.json', encoding='utf-8') as f:
        osm = json.load(f)
    tarifs = [dict(c, statut='ok') for c in osm if c.get('tarifs')]
    return villes, actes, tarifs, osm


def stats_acte(acte_id: str, tarifs: list) -> dict:
    """Fourchette nationale pour un acte."""
    prix = []
    for c in tarifs:
        if c.get('statut') != 'ok':
            continue
        for t in c.get('tarifs', []):
            if t.get('acte_id') == acte_id:
                prix.append(t['prix_bas'])
                break
    if not prix:
        return {'n': 0, 'min': 0, 'max': 0, 'med': 0}
    tri = sorted(prix)
    n = len(tri)
    med = tri[n // 2] if n % 2 else (tri[n // 2 - 1] + tri[n // 2]) // 2
    return {'n': n, 'min': min(tri), 'max': max(tri), 'med': med}



def detail_acte(acte_id: str, tarifs: list) -> dict:
    """Classement des cliniques les moins chères et répartition des prix."""
    lignes = []
    for c in tarifs:
        if c.get('statut') != 'ok':
            continue
        for t in c.get('tarifs', []):
            if t.get('acte_id') == acte_id:
                lignes.append({
                    'nom':        c['nom'],
                    'ville':      c.get('ville', ''),
                    'cp':         c.get('code_postal', ''),
                    'telephone':  c.get('telephone', ''),
                    'source':     c.get('url_tarifs', ''),
                    'lat':        c.get('lat'),
                    'lon':        c.get('lon'),
                    'prix':       t['prix_bas'],
                    'prix_haut':  t.get('prix_haut'),
                })
                break
    lignes.sort(key=lambda x: x['prix'])
    prix = [l['prix'] for l in lignes]

    tranches = []
    if prix:
        bas, haut = min(prix), max(prix)
        pas = max(1, (haut - bas) // 4 or 1)
        bornes = [bas + i * pas for i in range(4)] + [haut + 1]
        for i in range(4):
            a, b = bornes[i], bornes[i + 1]
            n = sum(1 for p in prix if a <= p < b)
            if n:
                tranches.append({
                    'libelle': f"{a} – {b - 1} €",
                    'n': n,
                    'pct': round(n * 100 / len(prix)),
                })

    return {
        'moins_cheres': lignes[:10],
        'plus_cheres':  lignes[-3:][::-1] if len(lignes) > 12 else [],
        'tranches':     tranches,
        'total':        len(lignes),
    }


# Le générateur élargit le rayon par paliers quand aucun prix n'est proche :
# le sitemap doit retenir le même critère, sinon il omet des pages indexables.
PALIERS_INDEX = (30, 50, 80)


def distance_km(lat1, lon1, lat2, lon2):
    import math
    R = 6371.0
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    a = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return R * 2 * math.asin(math.sqrt(a))


# Sur un domaine jeune, Google explore peu : lui soumettre des milliers d'URL
# le conduit à n'en explorer aucune. Le sitemap ne retient donc que les pages
# les plus riches ; les autres restent indexables mais ne sollicitent pas
# l'exploration. Ce seuil sera abaissé à mesure que l'autorité progressera.
SEUIL_SITEMAP = 10


def pages_indexables(villes, actes, tarifs, toutes=None, seuil=1, rayon=None) -> set:
    """
    Couples (acte, ville) comptant au moins `seuil` cliniques tarifées.
    Avec seuil=1, on obtient les pages indexables ; avec SEUIL_SITEMAP,
    le sous-ensemble proposé à l'exploration.
    """
    par_acte = {}
    for c in tarifs:
        for t in c.get('tarifs', []):
            a = t.get('acte_id')
            if a:
                par_acte.setdefault(a, []).append((c['lat'], c['lon']))
    # Les pages annuaire (urgences) sont indexables sans prix : elles valent
    # par les numéros de téléphone qu'elles rassemblent.
    joignables = [(c['lat'], c['lon']) for c in (toutes or tarifs) if c.get('telephone')]

    ok = set()
    for a in actes:
        points = joignables if a.get('sans_tarif') else par_acte.get(a['id'], [])
        for v in villes:
            portee = rayon or PALIERS_INDEX[-1]
            n = sum(1 for la, lo in points
                    if distance_km(v['lat'], v['lon'], la, lo) <= portee)
            # Les pages annuaire n'ont pas de prix : un seul repère suffit
            if n >= (1 if a.get('sans_tarif') else seuil):
                ok.add((a['id'], v['slug']))
    return ok


def main():
    villes, actes, tarifs, osm = charger()
    env = Environment(loader=FileSystemLoader(REP_GAB),
                      autoescape=select_autoescape(['html']),
                      trim_blocks=True, lstrip_blocks=True)

    nb_cliniques = len(osm)
    nb_villes    = len(villes)
    nb_pages     = nb_villes * len(actes)
    stats = {a['id']: stats_acte(a['id'], tarifs) for a in actes}
    villes_top = sorted(villes, key=lambda v: -v.get('population', 0))[:60]

    commun = dict(annee=ANNEE, mois=MOIS, domaine=DOMAINE,
                  css_version=empreinte_css(),
                  js_version=empreinte_js(),
                  nb_cliniques=nb_cliniques, nb_villes=nb_villes,
                  nb_pages=nb_pages, actes=actes, stats=stats,
                  villes_top=villes_top)

    # ── Pages HTML ────────────────────────────────────────────────────────
    # Seuil apprécié sur le rayon d'affichage par défaut, pas sur le plus large
    indexables = pages_indexables(villes, actes, tarifs, osm,
                                  seuil=SEUIL_SITEMAP, rayon=PALIERS_INDEX[0])
    n_exclues = len(villes) * len(actes) - len(indexables)

    ecrire('index.html', env.get_template('accueil.html').render(**commun))
    print('  ✓ /')

    ecrire('tarifs/index.html', env.get_template('index_actes.html').render(**commun))
    print('  ✓ /tarifs/')

    gab_va = env.get_template('index_villes_acte.html')
    for a in actes:
        # Les liens d'exploration ne pointent que vers les pages du sitemap :
        # 984 liens par page dilueraient un budget d'exploration déjà rare.
        villes_liees = [v for v in villes if (a['id'], v['slug']) in indexables]
        ecrire(f"tarifs/{a['id']}/index.html",
               gab_va.render(acte=a, villes=villes_liees or villes[:60], st=stats[a['id']],
                             detail=detail_acte(a['id'], tarifs),
                             facteurs=FACTEURS.get(a['id'], []), **commun))
    print(f"  ✓ /tarifs/<acte>/ ({len(actes)} pages)")

    for slug, titre, gab in [
        ('mentions-legales', 'Mentions légales', 'mentions.html'),
        ('methode', 'Notre méthode', 'methode.html'),
        ('referencer-votre-clinique', 'Référencer votre clinique', 'referencer.html'),
    ]:
        ecrire(f'{slug}/index.html', env.get_template(gab).render(titre=titre, **commun))
        print(f'  ✓ /{slug}/')

    ecrire('404.html', env.get_template('404.html').render(**commun))
    print('  ✓ /404.html')

    # ── Sitemaps ──────────────────────────────────────────────────────────
    aujourd = AUJ.isoformat()
    noms_sitemaps = []

    # Un sitemap par acte
    for a in actes:
        urls = [f"{DOMAINE}/tarifs/{a['id']}/{v['slug']}/" for v in villes
                if (a['id'], v['slug']) in indexables]
        urls.insert(0, f"{DOMAINE}/tarifs/{a['id']}/")
        ecrire(f"sitemaps/{a['id']}.xml", sitemap_xml(urls, aujourd), minif=False)
        noms_sitemaps.append(f"sitemaps/{a['id']}.xml")

    # Sitemap des pages fixes
    fixes = [f"{DOMAINE}/", f"{DOMAINE}/tarifs/",
             f"{DOMAINE}/methode/", f"{DOMAINE}/mentions-legales/",
             f"{DOMAINE}/referencer-votre-clinique/"]
    ecrire('sitemaps/pages.xml', sitemap_xml(fixes, aujourd, prio='0.9'), minif=False)
    noms_sitemaps.append('sitemaps/pages.xml')

    # Index des sitemaps
    idx = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for nom in noms_sitemaps:
        idx.append(f'<sitemap><loc>{DOMAINE}/{nom}</loc><lastmod>{aujourd}</lastmod></sitemap>')
    idx.append('</sitemapindex>')
    ecrire('sitemap.xml', '\n'.join(idx), minif=False)
    n_urls = len(indexables) + len(actes) + 5
    print(f'  ✓ sitemap.xml ({len(noms_sitemaps)} sitemaps, {n_urls} URL — '
          f'{n_exclues} pages moins riches écartées)')

    # ── Index des villes pour la recherche côté navigateur ───────────────
    # Format compact : [nom, code_postal, slug, lat, lon] pour limiter le poids
    index = [[v['nom'], v['code_postal'], v['slug'],
              round(v['lat'], 4), round(v['lon'], 4)] for v in villes]
    ecrire('villes-index.json',
           json.dumps({'v': index}, ensure_ascii=False, separators=(',', ':')),
           minif=False)
    print(f'  ✓ villes-index.json ({len(index)} villes)')

    # ── En-têtes HTTP : Cloudflare Pages lit /_headers à la racine ──
    src_h = REP_PROJET / 'static' / '_headers'
    if src_h.exists():
        (REP_SORTIE / '_headers').write_text(src_h.read_text(encoding='utf-8'), encoding='utf-8')
        print('  ✓ _headers')

    # ── favicon.ico à la racine (attendu par défaut par les navigateurs) ──
    import shutil as _sh
    src = REP_PROJET / 'static' / 'icones' / 'favicon.ico'
    if src.exists():
        _sh.copy(src, REP_SORTIE / 'favicon.ico')
        print('  ✓ favicon.ico')

    # ── robots.txt ────────────────────────────────────────────────────────
    ecrire('robots.txt',
           f"User-agent: *\nAllow: /\n\nSitemap: {DOMAINE}/sitemap.xml\n", minif=False)
    print('  ✓ robots.txt')


def sitemap_xml(urls: list[str], lastmod: str, prio: str = '0.7') -> str:
    lignes = ['<?xml version="1.0" encoding="UTF-8"?>',
              '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for u in urls:
        lignes.append(
            f'<url><loc>{u}</loc><lastmod>{lastmod}</lastmod>'
            f'<changefreq>monthly</changefreq><priority>{prio}</priority></url>')
    lignes.append('</urlset>')
    return '\n'.join(lignes)




if __name__ == '__main__':
    print(f"Génération des pages annexes → {REP_SORTIE}")
    main()
    print("Terminé.")
