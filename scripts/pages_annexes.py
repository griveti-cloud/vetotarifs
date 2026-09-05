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
FACTEURS = {
    'consultation': [
        ("Durée et motif", "Une consultation de suivi est généralement facturée moins cher qu'une première visite ou qu'un bilan complet."),
        ("Espèce et taille", "Certaines cliniques appliquent un tarif distinct selon qu'il s'agit d'un chat, d'un chien ou d'un nouvel animal de compagnie."),
        ("Horaires", "Les consultations en soirée, le week-end ou les jours fériés font l'objet d'une majoration dans la plupart des structures."),
        ("Plateau technique", "Une clinique équipée pour l'imagerie et la chirurgie supporte des charges plus élevées qu'un cabinet de consultation seule."),
    ],
    'consultation-urgence': [
        ("Tranche horaire", "Le tarif dépend fortement de l'heure : journée, soirée ou nuit profonde donnent lieu à des montants très différents."),
        ("Astreinte", "La permanence de soins mobilise du personnel en dehors des heures ouvrables, ce qui pèse directement sur le prix."),
        ("Examens associés", "Une urgence débouche souvent sur des examens complémentaires facturés en supplément de la consultation."),
    ],
    'castration-chat': [
        ("Anesthésie", "Le protocole anesthésique et le bilan préopératoire, parfois inclus et parfois en supplément, expliquent une large part de l'écart."),
        ("Prestations incluses", "Certains tarifs comprennent l'hospitalisation de la journée, les antidouleurs et la visite de contrôle ; d'autres non."),
        ("Localisation", "Les charges immobilières d'une clinique urbaine se répercutent sur les honoraires."),
    ],
    'castration-chien': [
        ("Poids de l'animal", "C'est le premier facteur : la quantité d'anesthésique et la durée d'intervention augmentent avec la taille."),
        ("Technique", "Chirurgie classique ou cœlioscopie n'impliquent pas le même équipement ni le même temps opératoire."),
        ("Suivi postopératoire", "Collerette, antidouleurs, retrait des points et visite de contrôle peuvent être inclus ou facturés à part."),
    ],
    'sterilisation-chatte': [
        ("Technique chirurgicale", "L'ovariectomie et l'ovario-hystérectomie n'ont ni la même durée ni la même complexité."),
        ("Bilan préopératoire", "Un bilan sanguin avant anesthésie est proposé en option dans certaines structures, intégré au forfait dans d'autres."),
        ("Prestations incluses", "Hospitalisation, analgésie et contrôle postopératoire ne sont pas systématiquement compris dans le prix affiché."),
    ],
    'sterilisation-chienne': [
        ("Poids de l'animal", "L'écart entre une petite chienne et une race géante est le principal déterminant du tarif."),
        ("Technique", "La cœlioscopie, moins invasive, est facturée plus cher que la voie chirurgicale classique."),
        ("Hospitalisation", "Une surveillance prolongée après l'intervention s'ajoute au coût de l'acte."),
    ],
    'vaccination-chien': [
        ("Valences vaccinales", "Le prix dépend du nombre de maladies couvertes par le vaccin administré."),
        ("Consultation associée", "L'examen clinique préalable est parfois inclus dans le forfait, parfois facturé séparément."),
        ("Primo-vaccination ou rappel", "Un protocole initial suppose plusieurs injections, contre une seule pour un rappel annuel."),
    ],
    'vaccination-chat': [
        ("Valences vaccinales", "Le prix dépend du nombre de maladies couvertes par le vaccin administré."),
        ("Mode de vie", "Un chat ayant accès à l'extérieur nécessite une couverture vaccinale plus étendue."),
        ("Consultation associée", "L'examen clinique préalable est parfois inclus, parfois facturé en plus."),
    ],
    'detartrage-chien': [
        ("Anesthésie générale", "Le détartrage impose une anesthésie, dont le coût varie avec le poids de l'animal."),
        ("Extractions", "Les dents à extraire sont facturées en supplément et peuvent dépasser le prix du détartrage lui-même."),
        ("Radiographie dentaire", "Proposée par les structures équipées, elle s'ajoute au tarif de base."),
    ],
    'detartrage-chat': [
        ("Anesthésie générale", "Indispensable pour l'intervention, elle représente une part importante du tarif."),
        ("Extractions", "Fréquentes chez le chat en cas de résorption dentaire, elles sont facturées à l'unité."),
        ("Radiographie dentaire", "Elle permet d'évaluer les racines et s'ajoute au coût de base."),
    ],
    'puce-electronique': [
        ("Consultation associée", "L'identification est souvent réalisée lors d'une consultation ou d'une intervention déjà programmée."),
        ("Enregistrement I-CAD", "Les frais de fichier national sont parfois intégrés au tarif affiché, parfois facturés à part."),
        ("Acte groupé", "Poser la puce pendant une stérilisation évite une anesthésie supplémentaire et réduit le coût total."),
    ],
    'radio-veterinaire': [
        ("Nombre de clichés", "Le tarif dépend directement du nombre d'incidences réalisées."),
        ("Sédation", "Un animal agité nécessite une sédation, facturée en supplément."),
        ("Interprétation", "La lecture par un spécialiste en imagerie peut faire l'objet d'honoraires distincts."),
    ],
    'echographie': [
        ("Zone examinée", "Une échographie abdominale complète est plus longue qu'un examen ciblé sur un seul organe."),
        ("Opérateur", "L'intervention d'un vétérinaire spécialisé en imagerie majore le tarif."),
        ("Sédation et tonte", "Elles peuvent être nécessaires et sont alors facturées en plus."),
    ],
    'bilan-sanguin': [
        ("Paramètres analysés", "Un bilan de base et un profil complet n'impliquent pas le même nombre d'analyses."),
        ("Laboratoire", "Analyse sur place ou envoi à un laboratoire externe modifient le délai et le prix."),
        ("Prélèvement", "L'acte de prélèvement est parfois compté séparément des analyses."),
    ],
    'garde-veterinaire': [
        ("Tranche horaire", "Nuit, week-end et jours fériés font l'objet de majorations différentes."),
        ("Type de structure", "Un service d'urgence dédié n'a pas la même organisation qu'une clinique assurant une astreinte."),
        ("Actes réalisés", "La consultation de garde ne couvre pas les examens ni les traitements administrés."),
    ],
}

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
               gab_va.render(acte=a, villes=villes, st=stats[a['id']],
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
        urls = [f"{DOMAINE}/tarifs/{a['id']}/{v['slug']}/" for v in villes]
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
    print(f'  ✓ sitemap.xml ({len(noms_sitemaps)} sitemaps, {len(villes)*len(actes)+len(actes)+6} URL)')

    # ── Index des villes pour la recherche côté navigateur ───────────────
    # Format compact : [nom, code_postal, slug, lat, lon] pour limiter le poids
    index = [[v['nom'], v['code_postal'], v['slug'],
              round(v['lat'], 4), round(v['lon'], 4)] for v in villes]
    ecrire('villes-index.json',
           json.dumps({'v': index}, ensure_ascii=False, separators=(',', ':')),
           minif=False)
    print(f'  ✓ villes-index.json ({len(index)} villes)')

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
