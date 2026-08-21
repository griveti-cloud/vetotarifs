"""
pages_annexes.py — Pages d'index, sitemap et pages légales
===========================================================
Génère tout ce qui n'est pas une page ville × acte :
  /                        page d'accueil
  /tarifs/                 index des actes
  /tarifs/<acte>/          index des villes pour un acte
  /villes/                 index des villes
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
    with open(REP_DONNEES / 'tarifs.json', encoding='utf-8') as f:
        tarifs = json.load(f)
    with open(REP_DONNEES / 'cliniques_osm_france.json', encoding='utf-8') as f:
        osm = json.load(f)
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
                  nb_cliniques=nb_cliniques, nb_villes=nb_villes,
                  nb_pages=nb_pages, actes=actes, stats=stats,
                  villes_top=villes_top)

    # ── Pages HTML ────────────────────────────────────────────────────────
    ecrire('index.html', env.get_template('accueil.html').render(**commun))
    print('  ✓ /')

    ecrire('tarifs/index.html', env.get_template('index_actes.html').render(**commun))
    print('  ✓ /tarifs/')

    gab_va = env.get_template('index_villes_acte.html')
    for a in actes:
        ecrire(f"tarifs/{a['id']}/index.html",
               gab_va.render(acte=a, villes=villes, st=stats[a['id']], **commun))
    print(f"  ✓ /tarifs/<acte>/ ({len(actes)} pages)")

    ecrire('villes/index.html', env.get_template('index_villes.html').render(
        villes_par_dep=grouper_par_dep(villes), **commun))
    print('  ✓ /villes/')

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
        urls = [f"{DOMAINE}/tarifs/{a['id']}/{v['slug']}/" for v in villes]
        urls.insert(0, f"{DOMAINE}/tarifs/{a['id']}/")
        ecrire(f"sitemaps/{a['id']}.xml", sitemap_xml(urls, aujourd), minif=False)
        noms_sitemaps.append(f"sitemaps/{a['id']}.xml")

    # Sitemap des pages fixes
    fixes = [f"{DOMAINE}/", f"{DOMAINE}/tarifs/", f"{DOMAINE}/villes/",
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
    print(f'  ✓ sitemap.xml ({len(noms_sitemaps)} sitemaps, {len(villes)*len(actes)+len(actes)+6} URL)')

    # ── Index des villes pour la recherche côté navigateur ───────────────
    # Format compact : [nom, code_postal, slug, lat, lon] pour limiter le poids
    index = [[v['nom'], v['code_postal'], v['slug'],
              round(v['lat'], 4), round(v['lon'], 4)] for v in villes]
    ecrire('villes-index.json',
           json.dumps({'v': index}, ensure_ascii=False, separators=(',', ':')),
           minif=False)
    print(f'  ✓ villes-index.json ({len(index)} villes)')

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


def grouper_par_dep(villes: list[dict]) -> dict:
    groupes = {}
    for v in villes:
        groupes.setdefault(v['departement'], []).append(v)
    for dep in groupes:
        groupes[dep].sort(key=lambda x: x['nom'])
    return dict(sorted(groupes.items()))


if __name__ == '__main__':
    print(f"Génération des pages annexes → {REP_SORTIE}")
    main()
    print("Terminé.")
