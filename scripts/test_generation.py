"""
test_generation.py — Contrôles de non-régression
=================================================
Chaque test correspond à un incident réellement survenu en production.
Aucune dépendance externe : exécution avec `python3 scripts/test_generation.py`.

Usage :
    python3 scripts/test_generation.py
    → code de sortie 0 si tout passe, 1 sinon
"""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REP = Path(__file__).parent.parent
echecs: list[str] = []


def verifier(condition: bool, libelle: str, detail: str = ''):
    if condition:
        print(f"  ✓ {libelle}")
    else:
        print(f"  ✗ {libelle}" + (f" — {detail}" if detail else ''))
        echecs.append(libelle)


def generer(sortie: Path, acte: str, ville: str, env_extra: dict | None = None) -> str:
    """Génère une page et retourne son HTML."""
    import os
    env = dict(os.environ, VETO_SORTIE=str(sortie), **(env_extra or {}))
    subprocess.run([sys.executable, str(REP / 'scripts' / 'generation.py'),
                    '--acte', acte, '--ville', ville],
                   check=True, capture_output=True, env=env)
    return (sortie / 'tarifs' / acte / ville / 'index.html').read_text(encoding='utf-8')


def test_structure_html(html: str):
    """Le script s'était retrouvé dans <title> : le bloc Jinja était mal fermé."""
    titre = re.search(r'<title>(.*?)</title>', html, re.S)
    verifier(titre is not None, "Balise <title> présente")
    if titre:
        verifier('<script' not in titre.group(1),
                 "Aucun script dans le titre",
                 "un bloc Jinja mal fermé absorbe le contenu suivant")
        verifier(len(titre.group(1)) <= 75,
                 f"Titre de longueur raisonnable ({len(titre.group(1))} car.)")
    verifier(html.count('<h1') == 1, f"Un seul H1 ({html.count('<h1')})")
    verifier(html.count('<html') == 1 and html.count('</html>') == 1,
             "Document HTML unique et fermé")


def test_donnees_visibles(html: str):
    """Les tarifs aberrants et les virgules orphelines étaient visibles."""
    prix = [int(x) for x in re.findall(r'class="montant">(\d+)€', html)]
    if prix:
        verifier(min(prix) >= 15, f"Aucun tarif invraisemblable (min {min(prix)} €)")
        verifier(max(prix) <= 3000, f"Aucun tarif hors échelle (max {max(prix)} €)")
    adresses = re.findall(r'class="carte-adresse">(.*?)</div>', html)
    orphelines = [a for a in adresses if a.strip().endswith(',')]
    verifier(not orphelines, "Aucune virgule orpheline dans les adresses",
             f"{len(orphelines)} cas")


def test_coherence_rayon(html: str):
    """Le rayon annoncé ne correspondait pas aux cliniques listées."""
    m = re.search(r'rayon de <span id="rayon-texte">(\d+)</span>', html)
    if not m:
        return
    rayon = int(m.group(1))
    distances = [float(x) for x in re.findall(r'data-dist="([\d.]+)"', html)]
    hors = [d for d in distances if d > 80]
    verifier(not hors, "Aucune clinique au-delà du plus grand palier",
             f"{len(hors)} cas, max {max(hors) if hors else 0} km")
    verifier(rayon in (10, 20, 30, 50, 80), f"Rayon annoncé valide ({rayon} km)")


def test_synthese_rayon(sortie: Path):
    """
    Chaque page ne gardait que les 30 cliniques tarifées les moins chères à
    80 km : à Chatou, la consultation affichait « 29 à 46 € » pour 14 cliniques
    au lieu de 29 à 140 € pour 53, sans la clinique tarifée la plus proche (Le
    Vésinet, 1,4 km). En changeant de rayon, l'encart gardait la ville, la
    distance et le téléphone de l'ancienne clinique. Les distances s'écrivaient
    « 18.2 km ».
    """
    sys.path.insert(0, str(REP / 'scripts'))
    import generation as g
    import pages_annexes as pa
    from regles_tarifs import stats_acte
    import html as _h

    # Dossier à part : la génération y laisse son fichier de travail des dates
    with tempfile.TemporaryDirectory() as autre:
        html = generer(Path(autre), 'consultation', 'chatou')
        fichier_france = Path(autre) / 'donnees' / 'france-consultation.json'
        texte_france = fichier_france.read_text(encoding='utf-8') if fichier_france.exists() else ''
    villes, actes, cliniques, osm = g.charger_donnees()
    chatou = next(v for v in villes if v['slug'] == 'chatou')
    g.MAX_AVEC_TARIF, plafond = 10 ** 6, g.MAX_AVEC_TARIF
    complet = g.fusionner_cliniques_zone('consultation', chatou, cliniques, osm)[0]
    g.MAX_AVEC_TARIF = plafond

    cartes = [(float(d), int(p)) for d, p in
              re.findall(r'class="carte" data-dist="([\d.]+)" data-prix="(\d+)"', html)]
    verifier(len(cartes) == len(complet),
             f"Toutes les cliniques tarifées à 80 km sont dans la page ({len(cartes)})",
             f"{len(complet)} attendues")
    plus_proche = min(complet, key=lambda c: c['distance_km'])
    verifier(any(abs(d - plus_proche['distance_km']) < 0.05 for d, _ in cartes),
             f"La clinique tarifée la plus proche est listée ({plus_proche['ville']}, "
             f"{plus_proche['distance_km']} km)")

    rayon = int(re.search(r'data-rayon="(\d+)"', html).group(1))
    prix = sorted(p for d, p in cartes if d <= rayon)
    affiches = [int(x) for x in re.findall(r'data-stat="(?:min|med|max)">(\d+)<', html)[:3]]
    attendus = [prix[0], g.mediane(prix), prix[-1]]
    verifier(affiches == attendus,
             f"Plus bas, médian, plus haut calculés sur toutes les cliniques du rayon {attendus}",
             f"affichés {affiches}")
    titre = _h.unescape(re.search(r'<title>(.*?)</title>', html).group(1))
    verifier(f"{prix[0]} à {prix[-1]} €" in titre, f"Fourchette du titre exacte ({titre})")

    comptes = json.loads(_h.unescape(re.search(r'data-comptes="([^"]+)"', html).group(1)))
    faux = [p for p, (avec, _) in comptes.items() if avec != sum(1 for d, _ in cartes if d <= int(p))]
    verifier(not faux, "Nombre de cliniques tarifées par rayon cohérent avec la liste", str(faux))
    sans_listees = len(re.findall(rf'class="carte sans-tarif" data-dist="([\d.]+)"', html))
    if comptes[str(rayon)][1] > sans_listees:
        verifier('id="note-sans"' in html and 'id="note-sans" hidden' not in html,
                 "La page dit qu'elle ne liste pas toutes les cliniques sans tarif")

    verifier('id="enc-loc"' in html and 'id="enc-tel"' in html,
             "Ville, distance et téléphone de l'encart mis à jour avec le rayon")
    visible = _texte_visible(html)
    points = re.findall(r'\d\.\d km', visible)
    verifier(not points, "Distances écrites avec une virgule", str(points[:3]))
    curseur = re.search(r'id="curseur-rayon"[^>]*value="(\d)"', html)
    verifier(curseur and g.PALIERS_RAYON[int(curseur.group(1))] == rayon,
             "Curseur de rayon positionné sur le rayon affiché")

    # Ligne « En France » : mêmes chiffres que la page nationale de l'acte
    st = stats_acte('consultation', pa.charger()[2])
    ligne = f"En France : {st['min']} à {st['max']} €, prix médian {st['med']} € ({st['n']} cliniques)"
    verifier(ligne in _h.unescape(html), f"Ligne nationale identique à la page nationale ({ligne})")
    fr = json.loads(_h.unescape(re.search(r'data-france="([^"]+)"', html).group(1)))
    verifier((fr['min'], fr['med'], fr['max'], fr['n']) == (st['min'], st['med'], st['max'], st['n'])
             and fr['prix'] == st['min'] and fr['nom'],
             f"Cran « Toute la France » : chiffres nationaux et clinique à {fr['prix']} € ({fr['ville']})")
    verifier(f'max="{len(g.PALIERS_RAYON)}"' in html and '<span>France</span>' in html,
             "Dernier cran du curseur : France, après 80 km")

    # Liste du cran « Toute la France » : la liste du bas ne changeait pas à ce
    # cran (elle s'arrêtait à 80 km) alors que l'encart montrait une clinique
    # plus lointaine et moins chère
    import hashlib
    url = re.search(r'data-france-url="([^"]*)"', html)
    doc_fr = json.loads(texte_france) if texte_france else {}
    liste_fr = doc_fr.get('v', [])
    verifier(doc_fr.get('source') == 'https://vetotarifs.fr' and 'L. 342-1' in doc_fr.get('conditions', ''),
             "Liste nationale : enveloppe de provenance (source, conditions de reprise)")
    verifier(bool(url and url.group(1).startswith('/donnees/france-consultation.json?v=')
                  and url.group(1).endswith(hashlib.md5(texte_france.encode('utf-8')).hexdigest()[:8])),
             "Adresse de la liste nationale versionnée par son contenu")
    verifier(len(liste_fr) == st['n'] and liste_fr and liste_fr[0]['p'] == st['min']
             and max(c['p'] for c in liste_fr) == st['max'],
             f"Liste nationale : {len(liste_fr)} cliniques, mêmes prix que la page nationale")
    verifier(all(c.get('n') and c.get('la') and c.get('lo') for c in liste_fr),
             "Chaque clinique de la liste nationale a un nom et des coordonnées")
    nationale = (sortie / 'tarifs' / 'consultation' / 'index.html').read_text(encoding='utf-8')
    verifier(f"{st['min']} à {st['max']}" in _h.unescape(nationale),
             "La page nationale affiche la même fourchette")


def test_css_applique(html: str):
    """Une collision de classes avait cassé l'affichage des puces."""
    css = (REP / 'static' / 'css' / 'style.css').read_text(encoding='utf-8')
    for classe in re.findall(r'class="(puce|carte|filtre-btn)[ "]', html):
        verifier(f'.{classe}' in css, f"Classe .{classe} définie dans le CSS")
        break
    # Une classe ne doit pas être définie deux fois avec des dimensions incompatibles
    doublons = [c for c in ('puce', 'pastille')
                if len(re.findall(rf'^\.{c} \{{', css, re.M)) > 1]
    verifier(not doublons, "Aucune classe définie deux fois", str(doublons))


def test_formulaires(html: str):
    """
    Un identifiant Formspree vide envoie les contributions dans le vide. Une
    inscription aux « alertes de prix », fonction jamais construite, occupait le
    haut de la colonne latérale de chaque page : elle a été retirée.
    """
    verifier(re.findall(r'<form[^>]*action="([^"]+)"', html), "Au moins un formulaire présent")
    verifier('Être prévenu des alertes' not in html and 'xwlenlkz' not in html,
             "Aucune inscription à des alertes qui n'existent pas")
    ids = re.findall(r'formspree\.io/f/([a-z]*)', html)
    verifier(all(len(i) >= 6 for i in ids),
             "Tous les identifiants Formspree sont renseignés", str(ids))


def test_indexation(sortie: Path):
    """Une page sans tarif ne doit pas être proposée à l'indexation."""
    html_sans = generer(sortie, 'detartrage-chat', 'marseille')
    a_des_prix = 'class="montant">' in html_sans
    en_noindex = 'noindex' in html_sans
    verifier(a_des_prix or en_noindex,
             "Page sans tarif marquée noindex",
             "une page sans prix ne doit pas solliciter l'indexation")


def _texte_visible(html: str) -> str:
    """Texte réellement lu par un visiteur : scripts et balises retirés."""
    import html as _h
    h = re.sub(r'<script.*?</script>', '', html, flags=re.S)
    h = re.sub(r'<style.*?</style>', '', h, flags=re.S)
    return _h.unescape(re.sub(r'<[^>]+>', ' ', h))


def _json_ld_tous(html: str) -> list:
    """Tous les blocs JSON-LD d'une page, à plat (graphes dépliés)."""
    blocs = []
    for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        d = json.loads(b)
        blocs.extend(d.get('@graph', [d]) if isinstance(d, dict) else d)
    return blocs


def _json_ld(html: str):
    m = re.search(r'application/ld\+json[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


def test_donnees_structurees(html: str):
    """
    Le JSON-LD était écrit à la main dans le gabarit : Jinja y échappait les
    apostrophes en « &#39; », qui partaient telles quelles vers Google. Et le
    balisage FAQPage annonçait des questions absentes de la page, ce que les
    consignes Google interdisent.
    """
    brut = re.search(r'application/ld\+json[^>]*>(.*?)</script>', html, re.S)
    verifier(brut is not None, "Données structurées présentes")
    if not brut:
        return
    entites = sorted(set(re.findall(r'&#?\w+;', brut.group(1))))
    verifier(not entites, "JSON-LD sans entité HTML échappée",
             f"entités trouvées : {entites}")

    donnees = _json_ld(html)
    types = {b.get('@type') for b in donnees.get('@graph', [])}
    verifier('BreadcrumbList' in types, "Fil d'Ariane balisé")

    visible = _texte_visible(html)
    faq = next((b for b in donnees.get('@graph', [])
                if b.get('@type') == 'FAQPage'), None)
    if faq:
        absents = [q['name'] for q in faq['mainEntity']
                   if q['name'] not in visible
                   or q['acceptedAnswer']['text'] not in visible]
        verifier(not absents,
                 "Chaque question balisée figure dans la page visible",
                 f"{len(absents)} absente(s) : {absents[:2]}")


def test_liens_internes(sortie: Path):
    """
    Le pied de page renvoyait vers /contact/, page jamais générée : une 404
    liée depuis les 14 760 pages du site.
    """
    gabarits = (REP / 'gabarits').glob('*.html')
    cibles = set()
    for g in gabarits:
        cibles |= set(re.findall(r'href="(/[a-z0-9/-]*)"',
                                 g.read_text(encoding='utf-8')))
    morts = []
    for c in sorted(cibles):
        chemin = sortie / c.strip('/') / 'index.html' if c != '/' else sortie / 'index.html'
        if not chemin.exists():
            morts.append(c)
    verifier(not morts, "Aucun lien interne vers une page absente",
             f"introuvable(s) : {morts}")


def test_titres_seo(sortie: Path):
    """
    Les pages nationales portaient un titre sans prix, tronqué à 76 caractères :
    0,66 % de clics contre 2,83 % pour les pages locales, qui affichent le leur.
    """
    pages = sorted((sortie / 'tarifs').glob('*/index.html'))
    verifier(len(pages) >= 10, f"Pages nationales générées ({len(pages)})")
    trop_longs, sans_prix = [], []
    import html as _h
    for p in pages:
        t = re.search(r'<title>(.*?)</title>', p.read_text(encoding='utf-8'), re.S)
        if not t:
            continue
        titre = _h.unescape(t.group(1))
        if len(titre) > 60:
            trop_longs.append((p.parent.name, len(titre)))
        if 'payer' not in titre and 'comparez' not in titre and 'ouverte' not in titre and '€' not in titre \
                and p.parent.name != 'garde-veterinaire':
            sans_prix.append(p.parent.name)
    verifier(not trop_longs, "Titres nationaux sous 60 caractères", str(trop_longs))
    t_acc = _h.unescape(re.search(r'<title>(.*?)</title>', (sortie / 'index.html').read_text(encoding='utf-8'), re.S).group(1))
    verifier(t_acc.startswith('Prix et tarifs vétérinaires') and len(t_acc) <= 60,
             f"Titre de l'accueil avec « Prix et tarifs vétérinaires », sous 60 caractères ({t_acc})")
    p_cons = _h.unescape(re.sub(r'<[^>]+>', '', (sortie / 'tarifs' / 'consultation' / 'index.html').read_text(encoding='utf-8')))
    p_ster = _h.unescape(re.sub(r'<[^>]+>', '', (sortie / 'tarifs' / 'sterilisation-chienne' / 'index.html').read_text(encoding='utf-8')))
    verifier(re.search(r"En France, une consultation vétérinaire coûte de \d+ € à \d+ €,\s+\d+ € en médiane : prix relevés sur \d+ cliniques publiant leurs tarifs, (en|entre) ", p_cons)
             and 'En France, une stérilisation de la chienne coûte de' in p_ster,
             "Pages nationales : phrase-réponse autonome et datée en tête (citable par les réponses IA)")
    acc = (sortie / 'index.html').read_text(encoding='utf-8')
    d_acc = _h.unescape(re.search(r'<meta name="description" content="([^"]*)"', acc).group(1))
    site = [d for d in _json_ld_tous(acc) if d.get('@type') == 'WebSite']
    heros = re.search(r'<section class="heros">(.*?)</section>', acc, re.S).group(1)
    verifier(re.search(r'de \d+ à \d+ € selon la clinique', d_acc) and 'autour de vous' in d_acc
             and len(d_acc) <= 160 and not re.search(r'\d+ cliniques', t_acc + d_acc)
             and len(re.findall(r'\d[\d\u00a0 ]* cliniques', _h.unescape(re.sub(r'<[^>]+>', '', heros)))) <= 1,
             f"Accueil : écart de prix entre cliniques dans la description ({len(d_acc)} caractères), "
             f"sans nombre de cliniques tarifées à côté des cliniques référencées")
    verifier(len(site) == 1 and site[0]['name'] == 'VétoTarifs' and site[0]['url'] == 'https://vetotarifs.fr/',
             "Accueil : nom du site déclaré à Google (WebSite, « VétoTarifs »)")
    plan_echo = (sortie / 'sitemaps' / 'echographie.xml').read_text(encoding='utf-8')
    verifier('/tarifs/echographie/angers/' in plan_echo,
             "Grandes villes au sitemap même sous le seuil (échographie à Angers)")
    verifier(not sans_prix, "Titres nationaux : promesse « où payer » (ou prix pour l'urgence)", str(sans_prix))


def test_regles_tarifs():
    """
    L'actualisation mensuelle publie sans relecture : une erreur de lecture
    ne doit jamais remplacer un prix crédible, ni une date mentir.
    """
    sys.path.insert(0, str(REP / 'scripts'))
    from datetime import date
    from regles_tarifs import (fusionner_clinique, motif_rejet, periode_fr,
                               tarif_valide)
    med = {'consultation': 43, 'castration-chien': 217, 'bilan-sanguin': 58}
    rejete = lambda lib, acte, prix: motif_rejet(
        {'libelle_brut': lib, 'acte_id': acte, 'prix_bas': prix}, med) is not None
    verifier(rejete('Remise immédiate jusqu’à', None, 14), "Règle : libellé interrompu")
    verifier(rejete('Identification obligatoire depuis', 'puce-electronique', 2012),
             "Règle : millésime")
    verifier(rejete('Urgences tél 01 23 45 67', 'consultation', 45), "Règle : téléphone")
    verifier(rejete('Bilan sanguin', 'bilan-sanguin', 10), "Règle : quart de la médiane")
    verifier(not rejete('Consultation', 'consultation', 43), "Un prix ordinaire est publiable")

    ancien = [{'libelle_brut': 'Consultation', 'acte_id': 'consultation', 'prix_bas': 40,
               'prix_haut': None, 'date_releve': '2026-09-05', 'date_modif': '2026-09-05'}]
    lu = lambda prix: [{'libelle_brut': 'Consultation', 'acte_id': 'consultation',
                        'prix_bas': prix, 'prix_haut': None}]
    r, _ = fusionner_clinique(ancien, None, med, '2026-11-02')
    verifier([{k: v for k, v in x.items() if k != 'non_retrouve'} for x in r] == ancien and r[0].get('non_retrouve') == 1,
             "Page illisible : ni prix ni date ne changent, prix marqué non retrouvé")
    r, _ = fusionner_clinique(ancien, lu(40), med, '2026-11-02')
    verifier(r[0]['date_releve'] == '2026-11-02' and r[0]['date_modif'] == '2026-09-05',
             "Prix confirmé : date de relevé rafraîchie, date de modification conservée")
    r, _ = fusionner_clinique(ancien, lu(44), med, '2026-11-02')
    verifier(r[0]['prix_bas'] == 44 and r[0]['date_modif'] == '2026-11-02',
             "Hausse crédible publiée et datée")
    r, _ = fusionner_clinique(ancien, lu(120), med, '2026-11-02')
    verifier(r[0]['prix_bas'] == 40 and r[0]['date_releve'] == '2026-09-05',
             "Variation invraisemblable : ancien prix et ancienne date conservés")
    r, _ = fusionner_clinique(ancien, lu(40) + [
        {'libelle_brut': 'Castration chien à partir de', 'acte_id': 'castration-chien',
         'prix_bas': 150, 'prix_haut': None},
        {'libelle_brut': 'Consultation de comportement', 'acte_id': 'consultation',
         'prix_bas': 89, 'prix_haut': None}], med, '2026-11-02')
    verifier([t['acte_id'] for t in r] == ['consultation'] and r[0]['prix_bas'] == 40,
             "Ajouts douteux écartés (prix plancher, acte hors périmètre)")
    verifier(tarif_valide({'date_releve': '2026-09-05'}, date(2026, 10, 8))
             and not tarif_valide({'date_releve': '2025-09-01'}, date(2026, 10, 8)),
             "Un prix non revu depuis un an n'est plus affiché")
    verifier(periode_fr(['2026-09-05', '2026-09-06']) == 'en septembre 2026'
             and periode_fr(['2026-08-30', '2026-09-06']) == 'entre août et septembre 2026',
             "Période des relevés rédigée correctement")


MOIS = ('janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août',
        'septembre', 'octobre', 'novembre', 'décembre')


def _balises_orphelines(html: str) -> list[str]:
    """Fermetures sans ouverture correspondante (div, aside, form, section, main)."""
    from html.parser import HTMLParser
    suivies = {'div', 'aside', 'form', 'section', 'main', 'ul', 'table'}

    class Lecteur(HTMLParser):
        def __init__(self):
            super().__init__()
            self.pile, self.erreurs = [], []

        def handle_starttag(self, tag, attrs):
            if tag in suivies:
                self.pile.append(tag)

        def handle_endtag(self, tag):
            if tag not in suivies:
                return
            if self.pile and self.pile[-1] == tag:
                self.pile.pop()
            else:
                self.erreurs.append(f"</{tag}> alors que <{self.pile[-1] if self.pile else '?'}> est ouvert "
                                    f"(ligne {self.getpos()[0]})")

    lecteur = Lecteur()
    lecteur.feed(html)
    return lecteur.erreurs + [f"<{t}> jamais fermé" for t in lecteur.pile]


def test_balises_equilibrees(sortie: Path, html: str):
    """
    Le retrait de l'encart des alertes avait laissé une fermeture </div> de trop
    dans quatre gabarits : la colonne latérale sortait de la grille et
    s'affichait en pleine largeur sous le contenu, sur toutes les pages.
    """
    pages = {'page locale': html}
    for g in ('index.html', 'tarifs/index.html', 'tarifs/echographie/index.html',
              'barometre-prix-veterinaires/index.html', 'methode/index.html',
              'qui-sommes-nous/index.html', 'contact/index.html',
              'referencer-votre-clinique/index.html', 'mentions-legales/index.html', 'merci/index.html',
              'frais-veterinaires/index.html', 'guide-assurance-sante-animale/index.html',
              'cremation-animaux/index.html', 'cremation-animaux/78-yvelines/index.html',
              'cremation-animaux/2a-corse-du-sud/index.html'):
        pages[g] = (sortie / g).read_text(encoding='utf-8')
    for nom, h in pages.items():
        erreurs = _balises_orphelines(h)
        verifier(not erreurs, f"{nom} : balises équilibrées", '; '.join(erreurs[:3]))


def test_dates_reelles(sortie: Path, html: str):
    """
    Les pages affichaient la date de construction (« mise à jour : octobre
    2026 ») et la transmettaient à Google sur 3 331 adresses, alors que les
    prix dataient de septembre. Toute date doit venir des relevés.
    """
    sys.path.insert(0, str(REP / 'scripts'))
    from datetime import date
    from regles_tarifs import MOIS_FR, tarifs_affichables
    cl = json.loads((REP / 'data' / 'cliniques_france.json').read_text(encoding='utf-8'))
    valides = [t for c in cl for t in tarifs_affichables(c, date.today())]
    mois_donnees = {f"{MOIS_FR[int(t['date_releve'][5:7])]} {t['date_releve'][:4]}"
                    for t in valides}
    modifs = {t.get('date_modif', t['date_releve']) for t in valides}
    # Un prix signalé par un propriétaire date aussi la page qui l'affiche
    import contributions
    modifs |= {c['date'] for c in contributions.charger()}
    # Les pages crémation sont datées par le relevé des grilles des crématoriums
    crema = json.loads((REP / 'data' / 'crematoriums.json').read_text(encoding='utf-8'))
    modifs |= {g.get('date_modif') or g['date_releve'] for g in crema['grilles'].values()}

    pages = {'locale': html}
    for p in ('index.html', 'tarifs/index.html', 'tarifs/consultation/index.html',
              'methode/index.html'):
        pages[p] = (sortie / p).read_text(encoding='utf-8')
    hors_donnees, dates_jsonld = [], []
    for nom, h in pages.items():
        visible = _texte_visible(h)
        for m, a in re.findall(rf"\b({'|'.join(MOIS)}) (20\d\d)\b", visible, re.I):
            if f"{m.lower()} {a}" not in mois_donnees:
                hors_donnees.append((nom, f"{m} {a}"))
        dates_jsonld += re.findall(r'"dateModified":\s*"([^"]+)"', h)
    verifier(not hors_donnees, "Aucune date affichée étrangère aux relevés",
             str(hors_donnees[:3]))
    verifier(dates_jsonld and set(dates_jsonld) <= modifs,
             "dateModified = date réelle d'une variation de prix", str(dates_jsonld[:3]))
    lastmod = set()
    for f in (sortie / 'sitemaps').glob('*.xml'):
        lastmod |= set(re.findall(r'<lastmod>(.*?)</lastmod>', f.read_text(encoding='utf-8')))
    verifier(lastmod and lastmod <= modifs, "Sitemap daté par les relevés, pas par la construction",
             str(sorted(lastmod - modifs)[:3]))
    cartes = len(re.findall(r'class="carte" data-dist', html))
    verifier(cartes and html.count('Prix relevé le') == cartes,
             f"Chaque fiche tarifée affiche sa date de relevé ({cartes})")
    preuves = re.findall(r'Prix relevé le [^<]+ sur <a href="(https?://[^"]+)" target="_blank" rel="noopener nofollow">la page tarifs de la clinique</a>', html)
    verifier(preuves and len(preuves) >= cartes * 0.8,
             f"Preuve par prix : lien vers la page de la clinique sur {len(preuves)} fiches sur {cartes}")
    js = (REP / 'static' / 'js' / 'liste.js').read_text(encoding='utf-8')
    verifier("'la page tarifs de la clinique'" in js and "c.u" in js, "liste.js : preuve par prix sur les fiches de toute la France")
    verifier(not (sortie / '_dates_pages.json').exists(),
             "Fichier de travail des dates non publié")


def test_barometre(sortie: Path):
    """
    Le baromètre est la page proposée à la presse : chaque chiffre y est
    calculé, et aucune médiane régionale ne repose sur moins de 10 prix.
    """
    chemin = sortie / 'barometre-prix-veterinaires' / 'index.html'
    verifier(chemin.exists(), "Baromètre des prix généré")
    if not chemin.exists():
        return
    h = chemin.read_text(encoding='utf-8')
    verifier('{{' not in h and '}}' not in h, "Aucune variable de gabarit non résolue")
    region = re.search(r'région par région.*?<tbody>(.*?)</tbody>', h, re.S)
    nb = [int(x) for x in re.findall(r'<td>(\d+)</td></tr>', region.group(1))] if region else []
    verifier(nb and min(nb) >= 10, f"Médianes régionales fondées sur au moins 10 prix ({min(nb) if nb else 0})")
    verifier(not re.search(r'\d [€%]', _texte_visible(h)),
             "Montants et pourcentages insécables")
    sitemap = (sortie / 'sitemaps' / 'pages.xml').read_text(encoding='utf-8')
    verifier('/barometre-prix-veterinaires/' in sitemap and '/qui-sommes-nous/' in sitemap,
             "Baromètre et page « Qui sommes-nous » soumis au sitemap")


def test_recherche_communes(sortie: Path):
    """
    La recherche ne connaissait que les 984 villes dotées d'une page :
    « Villiers-Saint-Frédéric » ne donnait rien. Toute commune doit être
    trouvée, fautes de frappe comprises, et mener à la ville la plus proche.
    """
    brut = (sortie / 'villes-index.json').read_text(encoding='utf-8')
    index = json.loads(brut)
    v, c = index['v'], index['c']
    import hashlib
    attendu = '/villes-index.json?v=' + hashlib.md5(brut.encode()).hexdigest()[:8]
    accueil = (sortie / 'index.html').read_text(encoding='utf-8')
    verifier(f'data-index="{attendu}"' in accueil,
             "Index adressé par son empreinte (aucune copie périmée en cache)",
             str(re.findall(r'data-index="[^"]*"', accueil)))
    verifier(len(c) > 30000, f"Index de recherche : toutes les communes ({len(v) + len(c)} entrées)")
    verifier(all(0 <= e[2] < len(v) and 0 <= e[3] <= 60 for e in c),
             "Chaque commune mène à une ville dotée d'une page, à 60 km au plus")
    import shutil
    if not shutil.which('node'):
        print("  · Node absent : essai de la recherche en JavaScript non exécuté")
        return
    essai = """
const R = require(process.argv[1]);
const e = R.preparer(require(process.argv[2]));
const premier = q => (R.chercher(e, q)[0] || {}).nom || null;
console.log(JSON.stringify({
  faute: premier('Villiers saint frédreric'),
  abrege: premier('villiers st frederic'),
  postal: R.chercher(e, '78640').map(x => x.nom),
  ville: premier('chatou'),
  adresse: R.adresse('consultation', R.chercher(e, 'Villiers-Saint-Frédéric')[0])
}));"""
    r = subprocess.run(['node', '-e', essai, str(REP / 'static' / 'js' / 'recherche.js'),
                        str(sortie / 'villes-index.json')], capture_output=True, text=True)
    if r.returncode:
        verifier(False, "Recherche JavaScript exécutable", r.stderr[-300:])
        return
    res = json.loads(r.stdout)
    verifier(res['faute'] == 'Villiers-Saint-Frédéric', "Faute de frappe tolérée (« frédreric »)", str(res['faute']))
    verifier(res['abrege'] == 'Villiers-Saint-Frédéric', "« st » lu comme « saint »", str(res['abrege']))
    verifier('Villiers-Saint-Frédéric' in res['postal'], "Recherche par code postal (78640)")
    verifier(res['ville'] == 'Chatou', "Une ville dotée d'une page reste en tête", str(res['ville']))
    verifier('?depuis=' in res['adresse'], "Commune sans page : la ville la plus proche l'annonce",
             res['adresse'])


def test_prepositions(sortie: Path):
    """« Consultation à Le Havre », « 3 km de Orly » : l'article se contracte
    et « de » s'élide devant une voyelle."""
    sys.path.insert(0, str(REP / 'scripts'))
    from francais import a_lieu, de_lieu
    attendus = [(a_lieu('Le Havre'), 'au Havre'), (a_lieu('Les Lilas'), 'aux Lilas'),
                (a_lieu('La Rochelle'), 'à La Rochelle'), (a_lieu('Paris'), 'à Paris'),
                (de_lieu('Le Mans'), 'du Mans'), (de_lieu('Les Abymes'), 'des Abymes'),
                (de_lieu('Orly'), "d'Orly"), (de_lieu('Évry-Courcouronnes'), "d'Évry-Courcouronnes"),
                (de_lieu('Lens'), 'de Lens'), (de_lieu('Hazebrouck'), 'de Hazebrouck')]
    faux = [(obtenu, voulu) for obtenu, voulu in attendus if obtenu != voulu]
    verifier(not faux, "Prépositions devant les noms de commune", str(faux))
    with tempfile.TemporaryDirectory() as autre:
        h = generer(Path(autre), 'consultation', 'le-havre')
    import html as _h
    texte = _texte_visible(h)
    # Tout le document : titre, description, données structurées compris
    fautes = re.findall(r"\b(?:à|de|autour de|près de) Les? [A-ZÉ]", _h.unescape(h))
    verifier('au Havre' in texte and not fautes,
             "Page du Havre : « au Havre », jamais « à Le Havre »", str(fautes[:3]))


def test_titres_urgence():
    """
    Les pages de garde annonçaient « 30 cliniques » et les pages d'urgence un
    prix seul : 1,7 % de clics, contre 3,4 % pour les autres pages locales.
    Elles disent désormais ce qu'on y trouve : les numéros à appeler.
    """
    import html as _h
    with tempfile.TemporaryDirectory() as autre:
        g = generer(Path(autre), 'garde-veterinaire', 'grenoble')
        u = generer(Path(autre), 'consultation-urgence', 'toulouse')
    tg = _h.unescape(re.search(r'<title>(.*?)</title>', g).group(1))
    dg = _h.unescape(re.search(r'name="description" content="([^"]*)"', g).group(1))
    tu = _h.unescape(re.search(r'<title>(.*?)</title>', u).group(1))
    verifier('numéros' in tg and len(tg) <= 60 and 'numéros' in dg,
             f"Garde : titre et description promettent les numéros ({tg})")
    verifier('à appeler' in tu and len(tu) <= 60, f"Urgence : titre avec prix et cliniques à appeler ({tu})")


def test_budget(sortie: Path):
    """
    Page « frais vétérinaires » : budget d'un chien et d'un chat aux prix médians,
    pour les recherches générales où le site était au-delà de la 50e position.
    Chaque total doit se recalculer, et chaque médiane égaler celle de la page
    nationale de l'acte.
    """
    import html as _h
    h = (sortie / 'frais-veterinaires' / 'index.html').read_text(encoding='utf-8')
    texte = _texte_visible(h)
    calculs = re.findall(r'(Femelle|Mâle) : ([\d ×+]+)=\s*(\d+)', texte)

    def somme(expr: str) -> int:
        total = 0
        for terme in expr.split('+'):
            if '×' in terme:
                q, prix = terme.split('×')
                total += int(q) * int(prix)
            else:
                total += int(terme)
        return total
    faux = [c for c in calculs if somme(c[1]) != int(c[2])]
    verifier(len(calculs) == 4 and not faux, f"Budget : 4 totaux recalculés ({len(calculs)})", str(faux))
    nat = (sortie / 'tarifs' / 'sterilisation-chienne' / 'index.html').read_text(encoding='utf-8')
    med_nat = re.findall(r'<div class="valeur">(\d+)<small>€</small></div><div class="libelle">Médiane', nat)
    verifier(med_nat and f"Stérilisation (femelle) {med_nat[0]}" in ' '.join(texte.split()),
             "Budget : médiane identique à celle de la page nationale de l'acte", str(med_nat))
    titre = _h.unescape(re.search(r'<title>(.*?)</title>', h).group(1))
    verifier(len(titre) <= 60, f"Budget : titre de {len(titre)} caractères")
    faq = next(g for g in _json_ld(h)['@graph'] if g['@type'] == 'FAQPage')['mainEntity']
    verifier(all(q['acceptedAnswer']['text'] in texte for q in faq), "Budget : réponses balisées visibles")
    plan = (sortie / 'sitemaps' / 'pages.xml').read_text(encoding='utf-8')
    verifier('/frais-veterinaires/' in plan and '/guide-assurance-sante-animale/' in plan,
             "Budget et guide dans le plan du site")
    g = _texte_visible((sortie / 'guide-assurance-sante-animale' / 'index.html').read_text(encoding='utf-8'))
    gh = (sortie / 'guide-assurance-sante-animale' / 'index.html').read_text(encoding='utf-8')
    verifier('tableau-texte' in gh and '\\' not in gh.split('<main')[1],
             "Guide : tableau de texte sans défilement horizontal ni caractère d'échappement")
    m = re.search(r'\((\d+) − 30\) × 0,7 = (\d+)', g)
    verifier(m and round((int(m.group(1)) - 30) * 0.7) == int(m.group(2)), "Guide : exemple de remboursement juste")
    with tempfile.TemporaryDirectory() as autre:
        puce = generer(Path(autre), 'puce-electronique', 'chatou')
        urg = generer(Path(autre), 'consultation-urgence', 'chatou')
    import affiliation as _af
    _pp = _af.pour_acte(_af.charger(), 'puce-electronique') or {}
    verifier(not _pp or ("Vous venez d'adopter" in puce
                         and (not _pp['liens'].get('jeune') or 'chiot-chaton' in puce)),
             "Puce, vaccins, stérilisation : carte sur l'adoption, vers la page chiots et chatons "
             "du partenaire s'il en a une")
    accueil = (sortie / 'index.html').read_text(encoding='utf-8')
    menu = re.search(r'<nav aria-label="Navigation principale">(.*?)</nav>', accueil, re.S)
    verifier(menu and '/frais-veterinaires/' in menu.group(1) and '/guide-assurance-sante-animale/' in menu.group(1)
             and 'class="cartes-guides"' in accueil and 'class="liste-guides"' in puce,
             "Budget et guide au menu, en cartes sur l'accueil et dans la colonne des pages locales")
    verifier('class="imprevu"' in puce and 'class="imprevu"' not in urg,
             "Coût d'un imprévu affiché sur les soins courants, pas sur les pages d'urgence")


def test_anesthesie(sortie: Path):
    """
    « Détartrage chat (hors anesthésie et gestion de la douleur) 63 € » était le
    détartrage le moins cher de France (titres « 63 à 184 € »), comparé à des
    prix « AG incluse ». Un prix sans l'anesthésie que l'acte exige reste sur la
    fiche de sa clinique, mais n'entre dans aucun chiffre.
    """
    sys.path.insert(0, str(REP / 'scripts'))
    from regles_tarifs import anesthesie, stats_acte
    import pages_annexes as pa
    import html as _h
    cas = {"Détartrage Chat (hors anesthésie et gestion de la douleur)": 'exclue',
           "Détartrage chien, anesthésie non comprise": 'exclue',
           "Détartrage chat (AG incluse)": 'comprise',
           "DETARTRAGE DENTAIRE CHAT anesthésie comprise": 'comprise',
           "Détartrage + Polissage chien (sous anesthésie)": 'comprise',
           "Détartrage chien (hors alvultions dentaires)": 'non_precisee',
           "Détartrage/ polissage sans extractions dentaires chats": 'non_precisee'}
    faux = {l: anesthesie('detartrage-chat', l) for l, a in cas.items() if anesthesie('detartrage-chat', l) != a}
    verifier(not faux, "Libellés de détartrage classés (comprise, exclue, non précisée)", str(faux))
    verifier(anesthesie('consultation', 'Consultation hors anesthésie') is None,
             "Classement réservé aux actes faits sous anesthésie")
    # Chirurgie : « Castration chien (sans anesthésie) 104 € » et « Stérilisation
    # chienne <10 kg (prix ne comprenant pas l'anesthésie) 175 € » étaient les
    # minimums nationaux
    from regles_tarifs import mention_anesthesie
    verifier(anesthesie('sterilisation-chienne', "Stérilisation chienne <10 kg (prix ne comprenant pas l'anesthésie)") == 'exclue'
             and anesthesie('castration-chien', 'Castration chien (sans anesthésie)') == 'exclue',
             "Chirurgie : prix sans anesthésie reconnus")
    verifier(mention_anesthesie('castration-chien', 'Castration chien') is None
             and mention_anesthesie('detartrage-chat', 'Détartrage chat') == 'non_precisee',
             "Mention d'anesthésie sur les fiches : détartrage seulement")

    tarifs = pa.charger()[2]
    for acte in ('detartrage-chien', 'detartrage-chat', 'castration-chien', 'sterilisation-chienne',
                 'sterilisation-chatte'):
        prix = [t['prix_bas'] for c in tarifs for t in c['tarifs'][:50] if t.get('acte_id') == acte
                and anesthesie(acte, t.get('libelle_brut', '')) == 'exclue']
        verifier(not prix, f"Aucun prix « hors anesthésie » dans les chiffres de {acte}", str(prix))
        st = stats_acte(acte, tarifs)
        titre = _h.unescape(re.search(r'<meta name="description" content="([^"]*)"', (sortie / 'tarifs' / acte / 'index.html')
                                      .read_text(encoding='utf-8')).group(1))
        verifier(f"{st['min']} à" in titre and st['min'] not in (63, 104, 175),
                 f"Description nationale sans le prix hors anesthésie ({titre})")

    with tempfile.TemporaryDirectory() as autre:
        html = _h.unescape(generer(Path(autre), 'detartrage-chat', 'montfermeil'))
    verifier('63 € hors anesthésie : prix non comparé' in html,
             "Prix hors anesthésie affiché sur la fiche de sa clinique, hors comparaison")
    verifier('L\'anesthésie est-elle comprise dans le prix' in html and 'Anesthésie comprise, selon la clinique' in html,
             "Encadré et mention d'anesthésie sur les pages détartrage")
    mini = re.search(r'data-stat="min">(\d+)<', html)
    verifier(mini and mini.group(1) != '63', f"Prix le plus bas local sans le prix hors anesthésie ({mini and mini.group(1)})")


def test_pages_garde(sortie: Path):
    """
    985 pages de garde (29 % du plan du site) se ressemblaient d'une ville à
    l'autre pour 12 clics en 3 mois. Seules les villes de
    data/garde_indexees.json restent indexables et au plan du site.
    """
    sys.path.insert(0, str(REP / 'scripts'))
    import pages_garde
    plan = (sortie / 'sitemaps' / 'garde-veterinaire.xml').read_text(encoding='utf-8')
    villes_plan = set(re.findall(r'/garde-veterinaire/([^/<]+)/', plan))
    verifier(villes_plan and villes_plan <= pages_garde.VILLES,
             f"Plan du site : pages de garde des villes retenues seulement ({len(villes_plan)} sur {len(pages_garde.VILLES)})",
             str(sorted(villes_plan - pages_garde.VILLES)[:5]))
    with tempfile.TemporaryDirectory() as autre:
        retenue = generer(Path(autre), 'garde-veterinaire', 'grenoble')
        ecartee = generer(Path(autre), 'garde-veterinaire', 'viroflay')
    verifier('grenoble' in pages_garde.VILLES and 'noindex' not in retenue[:3000],
             "Page de garde retenue indexable (Grenoble)")
    verifier('viroflay' not in pages_garde.VILLES and 'noindex' in ecartee[:3000],
             "Page de garde non retenue en noindex, toujours en ligne (Viroflay)")


def test_prix_selon_poids(sortie: Path):
    """
    « Castration chien : 104 à 428 € » ne retenait que le prix bas, surtout celui
    des petits chiens (« < 10 kg », « petit chien »). Les fourchettes publiées
    donnent le prix des grands chiens.
    """
    sys.path.insert(0, str(REP / 'scripts'))
    import pages_annexes as pa
    from types_actes import prix_selon_poids
    import html as _h
    tarifs = pa.charger()[2]
    import poids_chien
    for acte in ('castration-chien', 'sterilisation-chienne'):
        po = prix_selon_poids(acte, tarifs)
        pr = poids_chien.stats_poids(acte, tarifs)
        page = _h.unescape((sortie / 'tarifs' / acte / 'index.html').read_text(encoding='utf-8'))
        verifier(po and po['med_haut'] > po['med_bas'], f"{acte} : haut de fourchette au-dessus du bas",
                 str(po))
        verifier(pr and pr['lignes'][1]['med'] > pr['lignes'][0]['med'] and pr['ecart_med'] > 0,
                 f"{acte} : très grand chien plus cher que le petit, sur les mêmes cliniques", str(pr))
        if not po or not pr:
            continue
        petit, grand = pr['lignes']
        verifier('id="selon-le-poids"' in page and f"{petit['med']}\xa0€" in page and f"{grand['med']}\xa0€" in page
                 and f"{grand['q1']} à {grand['q3']}\xa0€" in page,
                 f"{acte} : tableau petit et très grand chien ({pr['n']} cliniques, "
                 f"{petit['med']} € et {grand['med']} €, écart médian {pr['ecart_med']} €)")
        ld = json.loads(_json_ld_brut(page) or '{}')
        balisees = [q['name'] for b in ld.get('@graph', []) if b.get('@type') == 'FAQPage' for q in b['mainEntity']]
        verifier(po['question'] in page and po['question'] in balisees,
                 f"{acte} : question sur les grands chiens, visible et balisée")
    verifier(prix_selon_poids('castration-chat', tarifs) is None, "Pas de tableau selon le poids pour le chat")
    from francais import un_une
    verifier(un_une('castration chien') == 'une' and un_une('détartrage chat') == 'un'
             and un_une('stérilisation chatte') == 'une' and un_une('vaccin chien') == 'un',
             "Article des actes : « d'une castration », « d'un détartrage »")


def test_questions_actes(sortie: Path):
    """
    Consultation, vaccins, puce : pages nationales en 40e à 70e position sur des
    recherches précises (« prix consultation vétérinaire chat », « prix vaccin
    et puce chat »). Questions chiffrées, visibles et balisées ; crémation : la
    ville principale dans le titre de la page départementale.
    """
    import html as _h
    sys.path.insert(0, str(REP / 'scripts'))
    import pages_annexes as pa
    from regles_tarifs import stats_acte
    tarifs = pa.charger()[2]
    st = {a: stats_acte(a, tarifs) for a in ('consultation', 'vaccination-chat', 'vaccination-chien', 'puce-electronique')}
    attendues = {
        'consultation': ["Une consultation coûte-t-elle plus cher pour un chien ou pour un chat ?",
                         "Le vaccin est-il compris dans le prix de la consultation ?"],
        'vaccination-chat': ["Combien coûtent le vaccin et la puce d'un chaton ?"],
        'vaccination-chien': ["Combien coûtent le vaccin et la puce d'un chiot ?"],
        'puce-electronique': ["Le puçage coûte-t-il plus cher pour un chien ou pour un chat ?"],
    }
    for acte, qs in attendues.items():
        page = (sortie / 'tarifs' / acte / 'index.html').read_text(encoding='utf-8')
        visible = _h.unescape(page)
        ld = json.loads(_json_ld_brut(page) or '{}')
        balisees = [q['name'] for b in ld.get('@graph', []) if b.get('@type') == 'FAQPage' for q in b['mainEntity']]
        manquantes = [q for q in qs if q not in visible or q not in balisees]
        verifier(not manquantes, f"{acte} : questions ajoutées, visibles et balisées", str(manquantes))
    somme = st['vaccination-chat']['med'] + st['puce-electronique']['med']
    page = _h.unescape((sortie / 'tarifs' / 'vaccination-chat' / 'index.html').read_text(encoding='utf-8'))
    verifier(f"Comptez environ {somme} €" in page,
             f"Vaccin et puce d'un chaton : somme des médianes ({somme} €)")
    crema = _h.unescape((sortie / 'cremation-animaux' / '31-haute-garonne' / 'index.html').read_text(encoding='utf-8'))
    titre = re.search(r'<title>(.*?)</title>', crema).group(1)
    verifier('Toulouse' in titre and len(titre) <= 60, f"Crémation : ville principale dans le titre ({titre})")


def _json_ld_brut(html: str) -> str:
    m = re.search(r'application/ld\+json[^>]*>(.*?)</script>', html, re.S)
    return m.group(1) if m else ''


def test_types_actes(sortie: Path):
    """
    « Prix échographie » mêlait des examens de 36 € (gestation) à 289 €
    (cardiaque) : la page nationale, en 10e position sur 2 296 affichages,
    n'était cliquée qu'à 0,7 %. Le libellé publié par chaque clinique donne
    désormais le prix par type d'examen.
    """
    sys.path.insert(0, str(REP / 'scripts'))
    import html as _h
    from types_actes import SEUIL_TYPE, type_tarif
    attendus = [('Échographie abdominale', 'abdominale'),
                ('Echographie abdominale (hors diagnostic de gestation)', 'abdominale'),
                ('Échographie cardiaque', 'cardiaque'), ('Échographie gynécologique', 'gestation'),
                ('Echographie 1 zone', 'ciblee'), ('Échographie cardiaque/abdominale', None),
                ('Interprétation de vos échographies abdominales et cardiques', None),
                ('EchographieThorax ou abdomen', None), ('Echographie', None)]
    faux = [(l, (type_tarif('echographie', l) or {}).get('id'), v) for l, v in attendus
            if (type_tarif('echographie', l) or {}).get('id') != v]
    verifier(not faux, "Libellés d'échographie classés par type, les ambigus écartés", str(faux))
    h = (sortie / 'tarifs' / 'echographie' / 'index.html').read_text(encoding='utf-8')
    i = h.find("Prix selon le type d")      # l'apostrophe est échappée dans le HTML
    lignes = re.findall(r'<th scope="row">([^<]*)</th>\s*<td><strong>(\d+)&nbsp;€</strong></td>\s*'
                        r'<td>(\d+) à (\d+)&nbsp;€</td>\s*<td>(\d+)</td>', h[i:i + 4000])
    verifier(i > 0 and len(lignes) >= 2
             and all(int(mn) <= int(med) <= int(mx) and int(n) >= SEUIL_TYPE
                     for _, med, mn, mx, n in lignes),
             f"Page échographie : tableau par type ({len(lignes)} types, au moins {SEUIL_TYPE} tarifs chacun)")
    desc = _h.unescape(re.search(r'name="description" content="([^"]*)"', h).group(1))
    # 28/12/2026 : plus de médiane dans les descriptions nationales (Google l'affiche
    # déjà) ; la clinique la moins chère près de chez soi passe en tête.
    verifier(len(desc) <= 160 and desc.startswith('Tapez votre ville : les cliniques les moins chères')
             and "selon la clinique et l'examen" in desc and 'médian' not in desc,
             f"Description de l'échographie : moins chères autour de soi, puis écart national selon l'examen ({len(desc)} caractères)")
    ld = _json_ld(h)
    faq = next(g for g in ld['@graph'] if g['@type'] == 'FAQPage')['mainEntity']
    visible = _texte_visible(h)
    absentes = [q['name'] for q in faq if q['acceptedAnswer']['text'] not in visible]
    verifier(not absentes, "Chaque réponse balisée figure telle quelle dans la page", str(absentes))
    verifier(any('abdominale' in q['name'] for q in faq), "Question sur le prix d'une échographie abdominale")
    decimales = [m for f in (sortie / 'tarifs').glob('*/index.html')
                 for m in re.findall(r'\d\.\d fois', f.read_text(encoding='utf-8'))]
    verifier(not decimales, "Nombres décimaux écrits à la française (« 8 fois », pas « 8.0 fois »)",
             str(decimales[:3]))
    from regles_tarifs import hors_champ
    verifier(hors_champ({'nom': 'Cabinet Vétérinaire Équin du Dr Kuper'})
             and not hors_champ({'nom': 'Clinique vétérinaire des Chevaliers'})
             and not re.search(r'[ÉE]quin', h),
             "Cabinets réservés aux chevaux exclus des prix chien et chat")
    vaccins = [('vaccination-chat', 'Vaccin chat TCL', 'leucose'),
               ('vaccination-chat', 'Consultation vaccinale annuelle chat Sans leucose', 'typhus-coryza'),
               ('vaccination-chat', 'Vaccination chat TCLR', None),
               ('vaccination-chien', 'Vaccin chien : Carré, Hépatite, Parvovirose, Leptospirose', 'sans-rage'),
               ('vaccination-chien', 'Vaccin chien sans la rage', 'sans-rage'),
               ('vaccination-chien', 'Vaccin chien CHPPiL4R', 'avec-rage'),
               ('vaccination-chien', 'Examen annuel de santé chien + vaccin chpl ou chplr', None),
               ('vaccination-chien', 'Vaccin Chien :PIROPLASMOSE', None)]
    faux = [(l, v) for a_, l, v in vaccins if (type_tarif(a_, l) or {}).get('id') != v]
    verifier(not faux, "Libellés de vaccins classés (leucose, rage), les ambigus écartés", str(faux))
    for a_ in ('vaccination-chat', 'vaccination-chien'):
        hv = (sortie / 'tarifs' / a_ / 'index.html').read_text(encoding='utf-8')
        verifier('Prix selon le vaccin' in hv and hv.count('<th scope="row">') >= 2,
                 f"Page {a_} : tableau par vaccin")
    with tempfile.TemporaryDirectory() as autre:
        hl = generer(Path(autre), 'echographie', 'angers')
    verifier('class="carte-type"' in hl and 'data-type="Échographie abdominale"' in hl,
             "Page locale : type d'examen affiché sur chaque fiche quand il est connu")


def test_affiliation(sortie: Path, html: str):
    """
    Un bouton « Comparer les mutuelles » menait à « # » sur toutes les pages,
    marqué « Partenaire affilié » alors qu'aucun partenariat n'existait. Le bloc
    n'apparaît plus qu'avec un vrai lien, signalé comme commercial, sans
    description de garanties (mise en relation pure, sans immatriculation ORIAS).
    """
    import os
    sys.path.insert(0, str(REP / 'scripts'))
    import affiliation as af
    accueil = (sortie / 'index.html').read_text(encoding='utf-8')
    for nom, h in (('page locale', html), ('accueil', accueil)):
        verifier('href="#"' not in h, f"{nom} : aucun lien mort")
    actif = af.charger()
    textes = {g: (sortie / g / 'index.html').read_text(encoding='utf-8')
              for g in ('mentions-legales', 'qui-sommes-nous')}
    if not actif:
        verifier('bloc-affiliation' not in html + accueil and 'Partenaire affilié' not in html,
                 "Sans partenaire : aucun bloc commercial affiché")
        verifier(all("aucun lien d'affiliation" in t for t in textes.values()),
                 "Sans partenaire : mentions et « Qui sommes-nous » le disent")
    else:
        import html as _h
        # Le lien peut porter ensuite la référence de clic (&r=ville-bandeau…)
        lien = f'href="{_h.escape(actif["url"])}'
        verifier(lien in html and lien in accueil,
                 f"Lien {actif['partenaire']} présent sur les pages locales et l'accueil")
        noms = [p['partenaire'] for p in actif.get('tous') or [actif]]
        verifier(all(all(n in t for n in noms) and "aucun lien d'affiliation" not in t
                     for t in textes.values()),
                 f"Mentions et « Qui sommes-nous » nomment chaque partenaire ({', '.join(noms)})")
        logos = [p for p in actif.get('tous') or [actif] if p.get('logo')]
        verifier(all((REP / p['logo'].lstrip('/')).is_file() for p in logos),
                 "Logo de chaque partenaire présent dans static/partenaires/")
        if af.pour_acte(actif, 'consultation').get('logo'):
            lg = af.pour_acte(actif, 'consultation')['logo']
            n = html.count(f'src="{lg}"')
            verifier(n == 3, "Logo du partenaire sur la carte, le bloc latéral et l'encadré « la moins chère », nulle part ailleurs",
                     f"{n} occurrences")
    with tempfile.TemporaryDirectory() as tmp:
        conf = Path(tmp) / 'affiliation.json'
        conf.write_text(json.dumps({'partenaire': 'Assureur Essai', 'url': 'http://exemple.fr/'}),
                        encoding='utf-8')
        verifier(af.charger(conf) == {}, "Lien non chiffré (http) refusé")
        # Deux partenaires : le dédié prend les pages de ses actes, l'autre tout le reste
        deux = {'partenaires': [
            {'partenaire': 'Assureur Devis', 'url': 'https://devis.exemple.fr/t?a=1', 'remuneration': 'devis'},
            {'partenaire': 'Assureur Contrat', 'url': 'https://contrat.exemple.fr/t?a=2',
             'remuneration': 'contrat', 'actes': ['castration-chat']}],
            'actes_exclus': ['consultation-urgence']}
        conf.write_text(json.dumps(deux), encoding='utf-8')
        c2 = af.charger(conf)
        verifier(c2['partenaire'] == 'Assureur Devis'
                 and af.pour_acte(c2, 'castration-chat')['partenaire'] == 'Assureur Contrat'
                 and af.pour_acte(c2, 'consultation')['partenaire'] == 'Assureur Devis'
                 and af.pour_acte(c2, 'consultation-urgence') is None
                 and [p['partenaire'] for p in c2['tous']] == ['Assureur Devis', 'Assureur Contrat'],
                 "Deux partenaires : le dédié sur ses actes, celui par défaut ailleurs, aucun en urgence")
        env2 = dict(os.environ, VETO_SORTIE=str(Path(tmp) / 'deux'), VETO_AFFILIATION=str(conf))
        for a_id in ('castration-chat', 'consultation'):
            subprocess.run([sys.executable, str(REP / 'scripts' / 'generation.py'),
                            '--acte', a_id, '--ville', 'viroflay'], check=True, capture_output=True, env=env2)
        subprocess.run([sys.executable, str(REP / 'scripts' / 'pages_annexes.py')],
                       check=True, capture_output=True, env=env2)
        d2 = Path(tmp) / 'deux'
        hotes = lambda g: {re.match(r'https://([^/]+)/', href).group(1)
                           for pl in _emplacements_commerciaux((d2 / g / 'index.html').read_text(encoding='utf-8'))
                           for href, _ in pl['liens']}
        verifier(hotes('tarifs/castration-chat/viroflay') == {'contrat.exemple.fr'}
                 and hotes('tarifs/castration-chat') == {'contrat.exemple.fr'}
                 and hotes('tarifs/consultation/viroflay') == {'devis.exemple.fr'}
                 and hotes('.') == {'devis.exemple.fr'},
                 "Deux partenaires : pages ville et nationale de l'acte dédié vers le partenaire dédié, "
                 "le reste vers celui par défaut")
        m2 = (d2 / 'mentions-legales' / 'index.html').read_text(encoding='utf-8')
        verifier('Assureur Devis' in m2 and 'Assureur Contrat' in m2 and 'contrat souscrit' in m2
                 and 'demande de devis faite' in m2,
                 "Deux partenaires : les mentions légales nomment chacun avec son mode de rémunération")
        conf.write_text(json.dumps({'partenaires': [{'partenaire': 'X', 'url': 'https://x.fr/',
                                                     'actes': ['consultation']}]}), encoding='utf-8')
        try:
            af.charger(conf)
            arret = False
        except ValueError:
            arret = True
        verifier(arret, "Sans partenaire par défaut, la construction s'arrête")
        verifier(af._partenaire({'partenaire': 'X', 'url': 'https://x.fr/',
                                 'logo': 'https://autre.fr/logo.png'})['logo'] == '',
                 "Logo accepté seulement depuis static/partenaires/ (aucune image extérieure)")
        conf.write_text(json.dumps({'partenaire': 'Assureur Essai', 'remuneration': 'contrat',
                                    'url': 'https://exemple.fr/suivi?id=1&c=2',
                                    'url_chat': 'https://exemple.fr/suivi?u=chats',
                                    'parametre_reference': 'ref'}), encoding='utf-8')
        env = dict(os.environ, VETO_SORTIE=str(Path(tmp) / 'site'), VETO_AFFILIATION=str(conf))
        subprocess.run([sys.executable, str(REP / 'scripts' / 'generation.py'),
                        '--acte', 'consultation', '--ville', 'viroflay'],
                       check=True, capture_output=True, env=env)
        subprocess.run([sys.executable, str(REP / 'scripts' / 'pages_annexes.py')],
                       check=True, capture_output=True, env=env)
        site = Path(tmp) / 'site'
        h = (site / 'tarifs' / 'consultation' / 'viroflay' / 'index.html').read_text(encoding='utf-8')
        places = _emplacements_commerciaux(h)
        verifier(sorted(p['classe'] for p in places) == ['bloc-affiliation', 'partenaire-bandeau',
                                                          'partenaire-barre', 'partenaire-carte',
                                                          'partenaire-encart'],
                 "Page locale : lien dans l'encadré « la moins chère », bandeau sous les prix, carte après la liste, barre mobile, bloc latéral",
                 str([p['classe'] for p in places]))
        verifier(all('Lien commercial' in p['texte'] for p in places),
                 "Chaque emplacement porte la mention « Lien commercial »")
        liens = [l for p in places for l in p['liens']]
        verifier(liens and all('sponsored' in rel for _, rel in liens),
                 "Tous les liens commerciaux sont qualifiés « sponsored »")
        verifier(any(href.endswith('ref=ville-bandeau') for href, _ in liens)
                 and any(href.endswith('ref=ville-barre') for href, _ in liens),
                 "Chaque emplacement est identifié dans la référence de clic")
        enc = re.search(r'<div class="encart-prix" id="encart".*?</div>\s*<div class="chiffres"', h, re.S)
        verifier(enc and 'partenaire-encart' in enc.group(0) and 'ref=ville-encart' in enc.group(0)
                 and enc.group(0).index('enc-cta') < enc.group(0).index('partenaire-encart'),
                 "Lien commercial dans l'encadré, sous « Voir l'itinéraire », référence ville-encart")
        verifier(enc and re.search(r"(Près de [^,<]+|En France), une échographie peut coûter jusqu'à <strong[^>]*>\d+&nbsp;€", enc.group(0)),
                 "Accroche de l'encadré : prix le plus haut d'une échographie près de la ville (ou en France), tiré des relevés")
        verifier(any('contrat souscrit' in p['texte'] for p in places),
                 "Mode de rémunération indiqué")
        # Mise en relation seulement : ni garanties, ni remboursements, ni comparaison
        textes_pub = [p['texte'] for p in places]
        for g in ('index.html', 'merci/index.html', 'tarifs/index.html', 'tarifs/consultation/index.html'):
            textes_pub += [p['texte'] for p in _emplacements_commerciaux((site / g).read_text(encoding='utf-8'))]
        interdits = sorted({m for t in textes_pub
                            for m in ('rembours', 'garanti', 'meilleur', 'moins cher', 'compar', '%',
                                      'prise en charge', 'couvr', 'imprévu')
                            if m in t.lower()})
        verifier(not interdits, "Liens commerciaux sans description ni comparaison de contrats",
                 str(interdits))
        sans_pub = [g for g in ('barometre-prix-veterinaires', 'methode', 'qui-sommes-nous',
                                'mentions-legales', 'contact', 'referencer-votre-clinique',
                                'guide-assurance-sante-animale')
                    if _emplacements_commerciaux((site / g / 'index.html').read_text(encoding='utf-8'))]
        verifier(not sans_pub, "Aucun lien commercial sur le baromètre ni les pages d'information",
                 str(sans_pub))
        verifier(all('Assureur Essai' in (site / g / 'index.html').read_text(encoding='utf-8')
                     for g in ('mentions-legales', 'qui-sommes-nous')),
                 "Avec partenaire : mentions et « Qui sommes-nous » le nomment")
        # Acte propre au chat : page chat du partenaire ; acte mixte : son accueil
        env['VETO_SORTIE'] = str(Path(tmp) / 'chat')
        subprocess.run([sys.executable, str(REP / 'scripts' / 'generation.py'),
                        '--acte', 'castration-chat', '--ville', 'viroflay'],
                       check=True, capture_output=True, env=env)
        hc = (Path(tmp) / 'chat' / 'tarifs' / 'castration-chat' / 'viroflay' / 'index.html').read_text(encoding='utf-8')
        liens_chat = [href for p in _emplacements_commerciaux(hc) for href, _ in p['liens']]
        verifier(liens_chat and all(href.startswith('https://exemple.fr/suivi?u=chats&') for href in liens_chat)
                 and 'pour votre chat' in hc
                 and all(href.startswith('https://exemple.fr/suivi?id=1&c=2') for href, _ in liens),
                 "Lien vers la page chat du partenaire sur un acte propre au chat, accueil sinon")

    # Référence de clic : type de page puis emplacement, sur chaque lien commercial
    import affiliation as af2
    verifier(af2.reference('ville', 'carte-jeune') == 'ville-carte-jeune'
             and af2.reference(None, 'bandeau') == 'bandeau'
             and af2.reference('nat', 'Barre É') == 'nat-barre',
             "Référence de clic : type de page et emplacement, caractères sûrs")
    actif = af.charger()
    if actif.get('parametre_reference'):
        cle = actif['parametre_reference']
        refs = lambda h: sorted({re.search(rf'[?&]{cle}=([a-z0-9-]+)', href).group(1)
                                 for pl in _emplacements_commerciaux(h) for href, _ in pl['liens']
                                 if re.search(rf'[?&]{cle}=', href)})
        r_ville = refs(html)
        r_acc = refs((sortie / 'index.html').read_text(encoding='utf-8'))
        r_nat = refs((sortie / 'tarifs' / 'echographie' / 'index.html').read_text(encoding='utf-8'))
        verifier(r_ville and all(r.startswith('ville-') for r in r_ville)
                 and r_acc and all(r.startswith('accueil-') for r in r_acc)
                 and r_nat and all(r.startswith('nat-') for r in r_nat),
                 f"Références de clic par type de page ({', '.join(r_ville + r_acc + r_nat)})")
        n_liens = sum(len(pl['liens']) for pl in _emplacements_commerciaux(html))
        verifier(n_liens == len([1 for pl in _emplacements_commerciaux(html) for href, _ in pl['liens']
                                 if re.search(rf'[?&]{cle}=', href)]),
                 "Chaque lien commercial d'une page ville porte sa référence")

    # Moment de l'offre : adoption sur les actes du jeune animal, rien en urgence
    if actif:
        with tempfile.TemporaryDirectory() as tmp2:
            env2 = dict(os.environ, VETO_SORTIE=tmp2)
            for a_id in ('castration-chat', 'consultation-urgence'):
                subprocess.run([sys.executable, str(REP / 'scripts' / 'generation.py'),
                                '--acte', a_id, '--ville', 'viroflay'],
                               check=True, capture_output=True, env=env2)
            hj = (Path(tmp2) / 'tarifs' / 'castration-chat' / 'viroflay' / 'index.html').read_text(encoding='utf-8')
            hu = (Path(tmp2) / 'tarifs' / 'consultation-urgence' / 'viroflay' / 'index.html').read_text(encoding='utf-8')
        pj = af.pour_acte(actif, 'castration-chat')
        verifier(all((p['logo'] in hj) == (p['partenaire'] == pj['partenaire'])
                     for p in actif.get('tous') or [actif] if p.get('logo')),
                 "Chaque page n'affiche que le logo de son propre partenaire")
        bj = [pl for pl in _emplacements_commerciaux(hj) if pl['classe'] == 'partenaire-bandeau']
        cible = pj['liens'].get('jeune') or pj['liens'].get('chat') or pj['url']
        verifier(bj and 'adopter un chaton' in bj[0]['texte']
                 and all(_h.unescape(href).startswith(cible) for href, _ in bj[0]['liens']),
                 "Acte du jeune animal : bandeau de tête sur l'adoption, lien vers la page chiots et "
                 "chatons du partenaire s'il en a une, son devis sinon")
        hnu = (sortie / 'tarifs' / 'consultation-urgence' / 'index.html').read_text(encoding='utf-8')
        verifier(not _emplacements_commerciaux(hu) and not _emplacements_commerciaux(hnu),
                 "Urgence : aucun lien commercial (page ville et page nationale)")


def _emplacements_commerciaux(html: str) -> list[dict]:
    """Emplacements du lien commercial : classe, texte visible, liens (adresse, rel)."""
    from html.parser import HTMLParser
    classes = ('partenaire-bandeau', 'partenaire-carte', 'partenaire-barre', 'bloc-affiliation', 'partenaire-encart')

    class Lecteur(HTMLParser):
        def __init__(self):
            super().__init__()
            self.places, self.pile = [], 0

        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            if self.pile:
                if tag not in ('br', 'img', 'input', 'meta', 'link'):
                    self.pile += 1
                if tag == 'a':
                    self.places[-1]['liens'].append((a.get('href', ''), a.get('rel', '')))
                return
            classe = next((c for c in classes if c in (a.get('class') or '').split()), None)
            if classe:
                self.places.append({'classe': classe, 'texte': '', 'liens': []})
                self.pile = 1

        def handle_endtag(self, tag):
            if self.pile:
                self.pile -= 1

        def handle_data(self, data):
            if self.pile:
                self.places[-1]['texte'] += data

    lecteur = Lecteur()
    lecteur.feed(html)
    return lecteur.places


def test_contributions(sortie: Path):
    """
    Les prix déclarés par les visiteurs sont affichés sur la fiche de la
    clinique, marqués non vérifiés, hors de toute comparaison. Sans clinique
    identifiée, une déclaration n'est pas publiée : un prix par commune
    n'apprenait rien au visiteur.
    """
    sys.path.insert(0, str(REP / 'scripts'))
    from datetime import date
    import contributions as ct
    from importer_contributions import normaliser_soumission
    actes = {'vaccination-chien': {'id': 'vaccination-chien'},
             'garde-veterinaire': {'id': 'garde-veterinaire', 'sans_tarif': True}}
    med, auj = {'vaccination-chien': 62}, date(2026, 10, 13)
    fiches = {'o1': {'nom': 'A', 'ville': 'Beauvais', 'prix': {'vaccination-chien': (55, 70)}},
              'o2': {'nom': 'B', 'ville': 'Beauvais', 'prix': {}}}
    base = {'date': '2026-10-01', 'acte': 'vaccination-chien', 'prix': 60,
            'annee': 2026, 'clinique': 'o1'}
    m = lambda retires=frozenset(), **k: ct.motif_rejet({**base, **k}, actes, med, fiches, auj, retires)
    verifier(m() is None, "Déclaration vraisemblable publiée")
    verifier(m(clinique=None) is not None and m(clinique='o999') is not None,
             "Clinique absente ou inconnue : déclaration écartée")
    verifier(m(retires={'o1'}) is not None, "Retrait demandé par la clinique respecté")
    verifier(m(prix=5) and m(prix=900), "Prix invraisemblable écarté (bornes de la médiane)")
    verifier(m(prix=150) is not None and m(prix=150, clinique='o2') is None,
             "Prix trop éloigné du tarif publié par la clinique écarté (150 € pour 55 à 70 €)")
    verifier(m(annee=2021) is not None, "Paiement trop ancien écarté")
    verifier(m(acte='garde-veterinaire') is not None, "Acte sans tarif écarté")
    verifier(m(ecarte=True) is not None, "Écartement manuel respecté")
    rafale = [{**base, 'prix': 58 + i} for i in range(5)]
    pub = ct.publiables(rafale, list(actes.values()), med, fiches, auj, set())
    verifier(len(pub) == ct.MAX_PAR_JOUR_CLINIQUE,
             f"Rafale limitée à {ct.MAX_PAR_JOUR_CLINIQUE} déclaration par jour, clinique et acte")
    plusieurs = [{**base, 'date': f'2026-10-0{j}', 'prix': 60 + j} for j in range(1, 6)]
    groupe = ct.par_fiche(ct.publiables(plusieurs, list(actes.values()), med, fiches, auj, set()))
    liste = groupe[('o1', 'vaccination-chien')]
    verifier(len(liste) == ct.MAX_PAR_FICHE and liste[0]['date'] == '2026-10-05',
             f"Fiche : {ct.MAX_PAR_FICHE} déclarations au plus, la plus récente d'abord")
    verifier(normaliser_soumission({'_date': '2026-10-02T10:00', 'type': 'contact',
                                    'email': 'a@b.fr', 'message': 'Bonjour'}) is None,
             "Message de contact ignoré à l'import")
    c = normaliser_soumission({'_date': '2026-10-02T10:00', 'acte': 'vaccination-chien',
                               'prix': '60 €', 'annee': '2026', 'email': 'a@b.fr', 'clinique': 'o1'})
    verifier(c and 'email' not in c and c['prix'] == 60 and c['clinique'] == 'o1',
             "Import : clé de clinique gardée, adresse électronique jamais conservée")
    base_cl = json.loads((REP / 'data' / 'cliniques_france.json').read_text(encoding='utf-8'))
    cles = [ct.cle_clinique(x) for x in base_cl]
    motif_js = re.compile(r'^(o\d{1,15}|g[A-Za-z0-9_-]{10,80})$')
    verifier(len(set(cles)) == len(cles) and all(motif_js.match(k) for k in cles),
             f"Clés de fiche uniques et acceptées par la réception ({len(cles)})")
    stockees = ct.charger()
    verifier(not any('email' in s for s in stockees), "Aucune adresse dans data/contributions.json")

    # Une seule entrée : le bouton « + Mon prix » de la fiche, qui porte la clé
    t = (REP / 'gabarits' / 'page_tarif.html').read_text(encoding='utf-8')
    # Deux formulaires depuis le 19/11 : « + Mon prix » et « Prix erroné ? », chacun avec son piège
    verifier(t.count('action="/api/signalement"') == 1 and t.count('action="/api/erreur"') == 1
             and t.count('name="site_web"') == t.count('<form') == 2
             and 'name="clinique"' in t, "Fiche : formulaire unique, clé de clinique et piège à robots")
    boutons = re.findall(r'<button[^>]*data-action="contrib"[^>]*>', t)
    verifier(len(boutons) == 2 and all('data-cle="{{ c.cle }}"' in b for b in boutons),
             "Bouton « + Mon prix » sur les fiches avec et sans prix, avec la clé")
    for g in ('index_villes_acte.html', 'index_actes.html'):
        verifier('action="/api/signalement"' not in (REP / 'gabarits' / g).read_text(encoding='utf-8'),
                 f"{g} : plus de formulaire sans clinique")
    entetes = (REP / 'static' / '_headers').read_text(encoding='utf-8')
    verifier("form-action 'self'" in entetes, "Politique de sécurité : envoi de formulaire au site autorisé")
    import shutil
    if shutil.which('node'):
        with tempfile.TemporaryDirectory() as tmp:
            module = Path(tmp) / 'signalement.mjs'
            shutil.copy(REP / 'functions' / 'api' / 'signalement.js', module)
            essai = (f"const m = await import({json.dumps(module.as_uri())});"
                     "const d = new Date('2026-10-13T12:00:00Z');"
                     "console.log(JSON.stringify(["
                     "m.valider({acte:'vaccination-chien',prix:'60',annee:'2026',clinique:'o1219738409'}, d),"
                     "m.valider({acte:'vaccination-chien',prix:'2',clinique:'o1'}, d),"
                     "m.valider({acte:'<b>',prix:'60',clinique:'o1'}, d),"
                     "m.valider({acte:'vaccination-chien',prix:'60',ville:'Beauvais'}, d),"
                     "m.validerLot({lignes:JSON.stringify([{acte:'consultation',prix:'45'},{acte:'vaccination-chien',prix:'62'}]),"
                     "nature:'devis',annee:'2026',clinique:'o1219738409',lot:'ab12'}, d),"
                     "m.validerLot({lignes:JSON.stringify([{acte:'consultation',prix:'45'},{acte:'x',prix:'1'}]),clinique:'o1'}, d),"
                     "m.validerLot({lignes:JSON.stringify(Array(13).fill({acte:'consultation',prix:'45'})),clinique:'o1'}, d),"
                     "m.validerLot({acte:'consultation',prix:'45',clinique:'o1',nature:'gratuit',lot:'zz'}, d)]));")
            r = subprocess.run(['node', '--input-type=module', '-e', essai], capture_output=True, text=True)
            if r.returncode:
                verifier(False, "Fonction de réception exécutable", r.stderr[-300:])
            else:
                ok, bas, acte, sans, lot, lot_faux, lot_long, seul = json.loads(r.stdout)
                s = ok.get('signalement', {})
                verifier(s.get('prix') == 60 and s.get('clinique') == 'o1219738409' and 'email' not in s,
                         "Réception : déclaration valide acceptée, clé gardée, sans adresse")
                verifier(bas.get('erreur') == 'prix' and acte.get('erreur') == 'acte'
                         and sans.get('erreur') == 'clinique', "Réception : saisies invalides refusées")
                ls = lot.get('signalements', [])
                verifier(len(ls) == 2 and all(x.get('nature') == 'devis' and x.get('lot') == 'ab12'
                                              and x.get('clinique') == 'o1219738409' for x in ls)
                         and [x['prix'] for x in ls] == [45, 62],
                         "Réception : devis de deux lignes, même clinique, même lot")
                verifier(lot_faux.get('erreur') == 'acte' and lot_long.get('erreur') == 'lignes',
                         "Réception : une ligne invalide ou plus de 12 lignes refusent tout l'envoi")
                s1 = (seul.get('signalements') or [{}])[0]
                verifier(len(seul.get('signalements', [])) == 1 and 'nature' not in s1 and 'lot' not in s1,
                         "Réception : « + Mon prix » inchangé (prix payé, sans lot)")
    merci = sortie / 'merci' / 'index.html'
    verifier(merci.exists() and 'noindex' in merci.read_text(encoding='utf-8')
             and '/merci/' not in (sortie / 'sitemaps' / 'pages.xml').read_text(encoding='utf-8'),
             "Page de remerciement générée, hors index et hors sitemap")

    # Rendu : une déclaration d'essai sur la clinique tarifée la plus proche de
    # Viroflay apparaît sur sa fiche et ne change ni le titre ni les chiffres
    villes = json.loads((REP / 'data' / 'villes.json').read_text(encoding='utf-8'))
    vf = next(v for v in villes if v['slug'] == 'viroflay')
    from regles_tarifs import tarifs_affichables
    tarifees = [(ct.distance_km(vf['lat'], vf['lon'], x['lat'], x['lon']), x, t)
                for x in base_cl if x.get('lat')
                for t in tarifs_affichables(x, date.today()) if t['acte_id'] == 'consultation']
    if tarifees:
        _, cl, tf = min(tarifees, key=lambda e: e[0])
        with tempfile.TemporaryDirectory() as autre:
            essai_f = Path(autre) / 'contributions.json'
            essai_f.write_text(json.dumps([{'date': date.today().isoformat(), 'acte': 'consultation',
                                            'prix': tf['prix_bas'], 'annee': date.today().year,
                                            'clinique': ct.cle_clinique(cl)}]), encoding='utf-8')
            h = generer(Path(autre) / 'site', 'consultation', 'viroflay', {'VETO_CONTRIBUTIONS': str(essai_f)})
            h0 = generer(Path(autre) / 'temoin', 'consultation', 'viroflay')
        bloc = h.find('selon un visiteur du site')
        verifier(bloc > h.find('id="liste"') > 0, "Déclaration affichée sur la fiche, dans la liste des cliniques")
        verifier('Non vérifié' in h[bloc:bloc + 800] and '/methode/#declarations' in h[bloc:bloc + 800],
                 "Mention : non vérifié, lien vers les règles et le retrait")
        titre = lambda x: re.search(r'<title>(.*?)</title>', x, re.S).group(1)
        stats = lambda x: re.findall(r'data-stat="\w+">([^<]+)<', x)
        verifier(titre(h) == titre(h0) and stats(h) == stats(h0),
                 "Titre et chiffres inchangés par une déclaration")


def test_donnees_sources():
    """Les fichiers de données doivent rester cohérents entre eux."""
    cl = json.loads((REP / 'data' / 'cliniques_france.json').read_text(encoding='utf-8'))
    actes = json.loads((REP / 'data' / 'actes.json').read_text(encoding='utf-8'))
    ids_actes = {a['id'] for a in actes}

    # Le titre des pages nationales est construit à partir de libelle_national :
    # un acte sans ce champ retomberait sur un titre dégradé, sans espèce.
    sans_libelle = [a['id'] for a in actes if not a.get('libelle_national')]
    verifier(not sans_libelle, "Chaque acte a un libellé national",
             str(sans_libelle))

    verifier(len(cl) > 3000, f"Base de cliniques peuplée ({len(cl)})")
    verifier(all(c.get('lat') and c.get('lon') for c in cl),
             "Toutes les cliniques ont des coordonnées")
    verifier(all(c.get('ville') for c in cl), "Toutes les cliniques ont une ville")

    inconnus = {t.get('acte_id') for c in cl for t in c.get('tarifs', [])
                if t.get('acte_id') and t['acte_id'] not in ids_actes}
    verifier(not inconnus, "Aucun tarif rattaché à un acte inexistant", str(inconnus))

    sans_seo = [a['id'] for a in actes if not a.get('libelle_seo')]
    verifier(not sans_seo, "Tous les actes ont un libellé de référencement", str(sans_seo))



def test_cremation(sortie: Path):
    """
    Pages crémation : chaque montant affiché vient d'une grille publiée par un
    crématorium, datée et sourcée ; une page départementale sans crématorium
    tarifé à proximité est en noindex, et le sitemap ne retient que les pages
    qui en comparent au moins deux.
    """
    import html as _h
    donnees = json.loads((REP / 'data' / 'crematoriums.json').read_text(encoding='utf-8'))
    grilles, cremas = donnees['grilles'], donnees['crematoriums']
    euth = json.loads((REP / 'data' / 'euthanasie.json').read_text(encoding='utf-8'))['cliniques']

    verifier(all(c.get('lat') and c.get('lon') and c.get('departement') for c in cremas),
             f"Chaque crématorium a des coordonnées et un département ({len(cremas)})")
    orphelins = [c['id'] for c in cremas if c.get('grille') and c['grille'] not in grilles]
    verifier(not orphelins, "Chaque crématorium tarifé renvoie à une grille existante", str(orphelins))
    incoherents = [c['id'] for c in cremas if bool(c.get('grille')) != (c['statut'] == 'prix_publies')]
    verifier(not incoherents, "« Prix publiés » si et seulement si une grille existe", str(incoherents))
    sans_source = [k for k, g in grilles.items()
                   if not g.get('page_source', '').startswith('http')
                   or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', g.get('date_releve', ''))]
    verifier(not sans_source, "Chaque grille a une page source et une date de relevé", str(sans_source))
    montants = [v for g in grilles.values() for p in g['formules'].values()
                for v in (p.get('prix'), p.get('prix_haut')) if v]
    verifier(montants and min(montants) >= 30 and max(montants) <= 600,
             f"Prix de crémation vraisemblables ({min(montants)} à {max(montants)} €)")

    sans_prix = [e['cle'] for e in euth if not (e.get('chat') or e.get('chien'))
                 or not e['page_source'].startswith('http')
                 or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', e.get('date_releve', ''))]
    verifier(not sans_prix, f"Prix d'euthanasie sourcés, datés et chiffrés ({len(euth)})", str(sans_prix))
    hors = [e['cle'] for e in euth for esp in ('chat', 'chien') if e.get(esp)
            for v in (e[esp]['prix'], e[esp].get('prix_haut')) if v and not 30 <= v <= 400]
    verifier(not hors, "Prix d'euthanasie vraisemblables (30 à 400 €)", str(hors))

    nat = sortie / 'cremation-animaux' / 'index.html'
    verifier(nat.exists(), "Page nationale de la crémation générée")
    pages = sorted((sortie / 'cremation-animaux').glob('*/index.html'))
    verifier(len(pages) == 96, f"Une page par département de métropole ({len(pages)})")
    sitemap = (sortie / 'sitemaps' / 'cremation.xml').read_text(encoding='utf-8')
    soumises = set(re.findall(r'<loc>https://vetotarifs\.fr(/cremation-animaux/[^<]*)</loc>', sitemap))
    connus = {str(v) for v in montants}
    dates = {d for g in grilles.values() for d in (g['date_releve'], g.get('date_tarif')) if d}
    import sys as _s
    _s.path.insert(0, str(REP / 'scripts'))
    from cremation import date_fr, montant_euthanasie
    dates |= {e['date_releve'] for e in euth}
    dates_fr = {date_fr(d) for d in dates}
    connus_euth = {_h.unescape(montant_euthanasie(e.get(esp))).replace('\u00a0', ' ')
                   for e in euth for esp in ('chat', 'chien')} | {'non affiché'}

    mal_indexees, trop_longs, inconnus, hors_dates = [], [], [], []
    for p in pages + [nat]:
        h = p.read_text(encoding='utf-8')
        url = '/' + p.parent.relative_to(sortie).as_posix() + '/'
        lignes = h.count('data-label="Individuelle"')
        if p != nat:
            # Indexable dès un prix proche ; au sitemap à partir de deux
            if (lignes >= 1) == ('noindex' in h) or (lignes >= 2) != (url in soumises):
                mal_indexees.append(url)
        titre = _h.unescape(re.search(r'<title>(.*?)</title>', h, re.S).group(1))
        if len(titre) > 60 or (lignes >= 1 and '€' not in titre):
            trop_longs.append((url, titre))
        for cellule in re.findall(r'data-label="(?:Collective|Individuelle|Avec recueillement)">([^<]*)</td>', h):
            inconnus += [m for m in re.findall(r'\d+', cellule) if m not in connus]
        for cellule in re.findall(r'data-label="(?:Chat|Chien)">([^<]*)</td>', h):
            if _h.unescape(cellule).replace('\u00a0', ' ').strip() not in connus_euth:
                inconnus.append(cellule)
        for m in re.findall(r'\b(\d{1,2}(?:er)? [a-zéû]+ 20\d\d)\b', _texte_visible(h)):
            if m not in dates_fr:
                hors_dates.append((url, m))
    verifier(not mal_indexees, "Pages crémation : noindex et sitemap selon le nombre de prix proches",
             str(mal_indexees[:3]))
    verifier(not trop_longs, "Titres crémation sous 60 caractères, avec un prix", str(trop_longs[:3]))
    verifier(not inconnus, "Chaque montant affiché provient d'une grille", str(sorted(set(inconnus))[:5]))
    verifier(not hors_dates, "Dates affichées = dates des relevés ou des grilles", str(hors_dates[:3]))
    verifier('/cremation-animaux/' in soumises and len(soumises) > 50,
             f"Sitemap crémation peuplé ({len(soumises)} adresses)")
    for nom in ('cremation-animaux/index.html', 'cremation-animaux/78-yvelines/index.html'):
        test_donnees_structurees((sortie / nom).read_text(encoding='utf-8'))


def test_verification_crematoriums():
    """
    La revérification mensuelle ne publie jamais un montant nouveau : elle
    confirme une grille dont tous les montants sont encore sur la page, signale
    les autres, et une grille non revue depuis un an disparaît du site.
    """
    import sys as _s
    _s.path.insert(0, str(REP / 'scripts'))
    from datetime import date
    from verifier_crematoriums import comparer, montants_page
    from cremation import grilles_valides, releves
    verifier(montants_page("84\n,00\n€ 320.00 € 70 €* 114€ 257\u00a0€ 110.6 € 87-160€ 100 à 120€ chat......50.95 €")
             >= {84, 320, 70, 114, 257, 110, 87, 160, 100, 120, 50},
             "Montants lus dans les formats publiés (centimes, fourchettes, astérisque, insécable)")
    g = {'formules': {'collective': {'prix': 110}, 'individuelle': {'prix': 257}}}
    verifier(comparer(g, "Plurielle 110 € Référence 257 €")['etat'] == 'confirmée',
             "Grille confirmée quand tous ses montants figurent sur la page")
    r = comparer(g, "Plurielle 115 € Référence 257 €")
    verifier(r['etat'] == 'à revoir' and r['absents'] == [110],
             "Montant changé : grille signalée, nouveau montant non publié")
    verifier(comparer(g, None, 'réponse 403')['etat'] == 'illisible', "Page refusée : rien ne change")
    donnees = {'grilles': {'a': {'date_releve': '2026-10-21'}, 'b': {'date_releve': '2025-09-01'}},
               'crematoriums': [{'id': 'x', 'grille': 'a', 'statut': 'prix_publies'},
                                {'id': 'y', 'grille': 'b', 'statut': 'prix_publies'}]}
    v = grilles_valides(donnees, date(2026, 10, 21))
    verifier(set(v['grilles']) == {'a'} and v['crematoriums'][1]['statut'] == 'prix_non_verifies'
             and v['crematoriums'][1]['grille'] is None,
             "Grille non revue depuis un an retirée, crématorium affiché sans prix")
    verifier(releves([{'date_releve': '2026-09-02'}, {'date_releve': '2026-10-21'}])
             == "entre le 2 septembre 2026 et le 21 octobre 2026",
             "Période de relevé rédigée correctement")


def test_securite(html: str):
    """La politique de sécurité interdit tout code en ligne."""
    verifier('<script>' not in html, "Aucun script en ligne",
             "bloqué par la politique de sécurité du contenu")
    verifier('style="' not in html, "Aucun attribut style en ligne")
    verifier('onclick=' not in html, "Aucun gestionnaire d'événement en ligne")
    verifier('fonts.googleapis' not in html and 'fonts.gstatic' not in html,
             "Aucune police servie par un tiers")
    entetes = (REP / 'static' / '_headers').read_text(encoding='utf-8')
    for e in ('Strict-Transport-Security', 'Content-Security-Policy',
              'X-Frame-Options', 'Permissions-Policy'):
        verifier(e in entetes, f"En-tête {e} déclaré")
    verifier("'unsafe-inline'" not in entetes.split('script-src')[1].split(';')[0],
             "Politique sans 'unsafe-inline' pour les scripts")


def test_protection_donnees(sortie: Path):
    """La base des prix est annoncée comme protégée et ses fichiers bruts ne sont pas offerts aux robots."""
    robots = (sortie / 'robots.txt').read_text(encoding='utf-8')
    verifier('Disallow: /donnees/' in robots and 'User-agent: GPTBot' in robots
             and 'User-agent: *\nAllow: /' in robots,
             "robots.txt : données brutes fermées, robots d'entraînement cantonnés, moteurs libres")
    verifier('ChatGPT-User' not in robots and 'Perplexity-User' not in robots,
             "robots.txt : les outils qui citent une page à la demande ne sont pas bloqués")
    llms = (sortie / 'llms.txt').read_text(encoding='utf-8')
    verifier(llms.startswith('# VétoTarifs') and 'L. 342-1' in llms and 'médiane' in llms
             and 'https://vetotarifs.fr/tarifs/consultation/' in llms,
             "llms.txt : présentation, ordres de grandeur, conditions de reprise")
    mentions = (sortie / 'mentions-legales' / 'index.html').read_text(encoding='utf-8')
    verifier('id="base-de-donnees"' in mentions and 'L. 342-1' in mentions and 'source : VétoTarifs' in mentions,
             "Mentions légales : base de données nommée, interdiction et autorisation de citer")
    entetes = (REP / 'static' / '_headers').read_text(encoding='utf-8')
    verifier('/donnees/*' in entetes and 'X-Robots-Tag: noindex' in entetes.split('/donnees/*')[1],
             "En-têtes : /donnees/ non indexable")
    fonction = (REP / 'functions' / 'donnees' / '[[fichier]].js').read_text(encoding='utf-8')
    verifier('Sec-Fetch-Site' in fonction and 'env.ASSETS.fetch' in fonction and '403' in fonction,
             "Fonction /donnees/ : servie aux pages du site seulement")
    js = (REP / 'static' / 'js' / 'liste.js').read_text(encoding='utf-8')
    verifier('donnees.v || donnees' in js, "liste.js lit l'enveloppe de provenance")


def test_couverture(sortie: Path):
    """Chaque page nationale explique ce que le tarif comprend, avec le comptage des libellés."""
    import couverture_actes
    actes = json.loads((REP / 'data' / 'actes.json').read_text(encoding='utf-8'))
    manquantes = [a['id'] for a in actes if a['id'] not in couverture_actes.TEXTES]
    verifier(not manquantes, "Texte « Ce que couvre le tarif » rédigé pour chaque acte", str(manquantes))
    html = (sortie / 'tarifs' / 'vaccination-chat' / 'index.html').read_text(encoding='utf-8')
    verifier('id="ce-que-couvre"' in html and 'Compris, en général' in html and 'Dans nos relevés' in html
             and re.search(r'\(\d+ cliniques comparées\)', html),
             "Page du vaccin chat : section présente, comptage des libellés affiché")
    verifier('toujours' not in html.split('id="ce-que-couvre"')[1].split('Questions fréquentes')[0].lower(),
             "Aucun « toujours » dans la section")


def test_actes_nationaux(sortie: Path):
    """Les actes « national seulement » ont leur page nationale, et rien d'autre."""
    actes = json.loads((REP / 'data' / 'actes.json').read_text(encoding='utf-8'))
    nat = [a['id'] for a in actes if a.get('national_seul')]
    verifier(set(nat) == {'vaccin-rage', 'passeport', 'test-fiv-felv'},
             "Trois actes nationaux : vaccin contre la rage, passeport, test FIV et FeLV")
    for a in nat:
        page = sortie / 'tarifs' / a / 'index.html'
        verifier(page.exists() and len(list((sortie / 'tarifs' / a).iterdir())) == 1,
                 f"/tarifs/{a}/ : page nationale seule, aucune page ville")
        h = page.read_text(encoding='utf-8')
        verifier('id="toutes-les-cliniques"' in h and f'/tarifs/{a}/' in h and not re.search(rf'/tarifs/{a}/[a-z]', h),
                 f"/tarifs/{a}/ : liste complète des cliniques, aucun lien vers une page ville")
        verifier('commune par commune' not in h, f"/tarifs/{a}/ : description sans « commune par commune »")
        sm = (sortie / 'sitemaps' / f'{a}.xml').read_text(encoding='utf-8')
        verifier(sm.count('<url>') == 1, f"Sitemap de {a} : une seule adresse")
    accueil = (sortie / 'index.html').read_text(encoding='utf-8')
    verifier(all(f'option value="{a}"' not in accueil for a in nat),
             "Recherche par ville : les actes nationaux ne sont pas proposés")


def test_observatoire(sortie: Path):
    """Le baromètre dit qui publie ses prix et donne la consultation par département."""
    h = (sortie / 'barometre-prix-veterinaires' / 'index.html').read_text(encoding='utf-8')
    verifier('id="qui-publie"' in h and re.search(r'affichent au moins un prix sur leur site,\s*soit <strong>\d+,\d', h),
             "Baromètre : part des cliniques qui publient, avec une décimale")
    verifier('Seules ' in h and '% des cliniques référencées publient' in h, "Constat sur la part qui publie")
    verifier('id="departements"' in h and h.count('<th scope="row">') > 20, "Consultation par département : tableau fourni")
    verifier('(75)' in h, "Paris figure dans le tableau des départements")


def test_mediane_poids(sortie: Path):
    """
    Fourchettes à virgule et prix « à partir de » bien lus ; grilles par poids
    du chien ; pas de médiane sous 5 prix ; moitié centrale des prix nationaux.
    """
    sys.path.insert(0, str(REP / 'scripts'))
    import collecte_tarifs as ct
    import poids_chien as pc
    from bs4 import BeautifulSoup
    from regles_tarifs import comparable, fusionner_clinique
    verifier(ct.extraire_prix('230,00 à 320,00 € TTC') == (230, 320, False)
             and ct.extraire_prix('Entre 169 et 277€') == (169, 277, False)
             and ct.extraire_prix('239.30 € -276.80 €') == (239, 277, False),
             "Fourchettes à virgule ou « entre … et … » lues comme fourchettes")
    verifier(ct.extraire_prix('À partir de 250€') == (250, None, True)
             and ct.extraire_prix('< 10 kg : 280 €') == (280, None, False)
             and ct.extraire_prix('12 € / 15 €') == (12, None, False),
             "« À partir de » repéré ; seuil de poids et barre oblique ne font pas de fourchette")
    verifier(ct.extraire_prix('Bilan sanguin (+ prise de sang : 23 € TTC) 62,4€') == (62, None, False)
             and ct.extraire_prix('Castration chat (2 à 4 kg) 80 €') == (80, None, False)
             and ct.extraire_prix('Forfait (inclus 23 €)') == (23, None, False)
             and ct.detecter_acte('Consultation vaccinale rage (chien ou chat)') == 'vaccin-rage'
             and ct.detecter_acte('Vaccination chien CHPPiL + rage') == 'vaccination-chien'
             and ct.detecter_acte("Vaccination chat pour chat d'extérieur incluant Rage") == 'vaccination-chat'
             and ct.detecter_acte('Vaccin chien sans rage') == 'vaccination-chien',
             "Montant entre parenthèses du libellé ignoré s'il y a un prix après ; rage seule classée vaccin-rage")
    verifier(ct.detecter_acte('Portée chien + identification (') is None
             and ct.detecter_acte('Identification seule') == 'puce-electronique',
             "Prix de portée (par chiot) rattaché à aucun acte ; identification seule reconnue")
    import json as _j
    raismes = [c for c in _j.loads((REP / 'data' / 'cliniques_france.json').read_text(encoding='utf-8'))
               if c.get('place_id') == 'ChIJO2lEH5ruwkcR0vXR0mDCwLc']
    puce = [t['prix_bas'] for c in raismes for t in c['tarifs'] if t.get('acte_id') == 'puce-electronique']
    verifier(puce == [55], "Raismes (l'Étoile) : identification seule 55 €, pas le prix par chiot d'une portée", str(puce))
    verifier(not comparable({'acte_id': 'consultation', 'libelle_brut': 'Consultation', 'prix_bas': 40,
                             'a_partir_de': True}),
             "Un prix « à partir de » n'entre dans aucune comparaison")
    grille = BeautifulSoup('<ul><li>Castration chat 85 €</li><li>Castration chien &lt; 20kg 205,00 €</li>'
                           '<li>Castration chien &gt; 20kg 225 €</li><li>Ovariectomie chienne</li>'
                           '<li>moins de 10 kg : 280 €</li><li>10 à 20 kg : 315 €</li><li>plus de 20 kg : 350 €</li>'
                           '<li>Détartrage chien 120 € à 180 € selon le poids</li></ul>', 'lxml')
    g = pc.tranches_page(grille)
    verifier(g.get('castration-chien') == [[(0, 20, 205), (20, None, 225)]]
             and g.get('sterilisation-chienne') == [[(0, 10, 280), (10, 20, 315), (20, None, 350)]]
             and 'detartrage-chien' not in g,
             "Grilles par poids : lignes répétées et liste de tranches lues ; fourchette sans tranche ignorée", str(g))
    t = {'acte_id': 'castration-chien', 'libelle_brut': 'Castration chien < 20kg', 'prix_bas': 205,
         'prix_haut': None, 'source_extraction': 'liste', 'date_releve': '2026-10-01', 'date_modif': '2026-10-01'}
    n = dict(t, tranches=[[0, 20, 205], [20, None, 225]])
    apres, _ = fusionner_clinique([t], [n], {}, '2026-11-11')
    verifier(apres[0].get('tranches') == n['tranches'] and apres[0]['date_modif'] == '2026-10-01',
             "Actualisation mensuelle : grille conservée, prix inchangé non daté comme modifié")
    verifier(pc.prix_pour_poids(n, 7) == 205 and pc.prix_pour_poids(n, 47) == 225
             and pc.prix_pour_poids(dict(t, libelle_brut='Castration chien', prix_haut=300), 47) == 300
             and pc.prix_pour_poids(dict(t, libelle_brut='Castration chien', prix_haut=300), 17) is None
             and pc.prix_pour_poids(dict(t, libelle_brut='Castration chien'), 47) == 205,
             "Prix pour un poids : tranche, bornes de fourchette, prix unique")

    import html as _h
    paris = generer(sortie, 'castration-chien', 'paris')
    verifier(paris.count('class="carte-poids"') >= 2 and 'Selon le poids : jusqu' in _h.unescape(paris),
             "Fiches : grille par poids affichée (castration du chien à Paris)")
    peu = generer(sortie, 'consultation', 'mende')
    verifier('data-bloc-med hidden' in peu and 'data-sans-med>' in peu, "Mende, 1 prix : médiane masquée")
    verifier('&amp;nbsp;' not in peu, "Bandeau : aucune entité échappée (« animal&nbsp;? »)")
    desc = re.search(r'<meta name="description" content="([^"]*)"', peu)
    verifier(desc and 'Prix médian' not in _h.unescape(desc.group(1)),
             "Moins de 5 prix : pas de médiane dans la description")
    beaucoup = generer(sortie, 'consultation', 'paris')
    verifier('data-bloc-med hidden' not in beaucoup and 'data-bloc-med>' in beaucoup,
             "Paris, plus de 5 prix : médiane affichée")
    nat = _h.unescape((sortie / 'tarifs' / 'consultation' / 'index.html').read_text(encoding='utf-8'))
    verifier(re.search(r'<div class="valeur">\d+ à \d+<small>€</small></div><div class="libelle">La moitié des cliniques', nat),
             "Page nationale : moitié centrale des prix")
    llms = (sortie / 'llms.txt').read_text(encoding='utf-8')
    verifier('la moitié des cliniques entre' in llms, "llms.txt : moitié centrale des prix")
    import statistiques
    from regles_tarifs import quartiles
    essai = [29, 35, 38, 40, 41, 43, 45, 48, 52, 60, 140]
    verifier(quartiles(essai) == statistiques.quartiles(essai),
             "Moitié centrale : même calcul en tête de page et dans « L'essentiel »")


def test_outil_devis(sortie: Path):
    """Vérificateur de devis et partage de facture : pages, données, liste des cliniques."""
    import html as _h
    for slug in ('verifier-mon-devis', 'partager-ma-facture'):
        f = sortie / slug / 'index.html'
        verifier(f.exists(), f"/{slug}/ générée")
        if not f.exists():
            return
    page = (sortie / 'verifier-mon-devis' / 'index.html').read_text(encoding='utf-8')
    res = re.search(r'<section id="resultats".*?</section>', page, re.S)
    pl = _emplacements_commerciaux(res.group(0)) if res else []
    verifier(len(pl) == 1 and all('verifier-mon-devis-carte' in _h.unescape(h) for h, _ in pl[0]['liens'])
             and 'prochains soins' in pl[0]['texte']
             and 'addrevenue' not in (sortie / 'partager-ma-facture' / 'index.html').read_text(encoding='utf-8'),
             "Vérificateur : un lien commercial sous le résultat (prochains soins), aucun sur « Partager ma facture »")
    verifier(all(f'/{s}/' in (sortie / 'sitemaps' / 'pages.xml').read_text(encoding='utf-8')
                 for s in ('verifier-mon-devis', 'partager-ma-facture')), "Outil de devis : les deux pages au plan du site")
    m = re.search(r'<script type="application/json" id="donnees-outil">(.*?)</script>', page, re.S)
    donnees = json.loads(_h.unescape(m.group(1))) if m else {'actes': []}
    par_id = {a['id']: a for a in donnees['actes']}
    sys.path.insert(0, str(REP / 'scripts'))
    import pages_annexes as pa
    from regles_tarifs import stats_acte
    tarifs = pa.charger()[2]
    st = stats_acte('consultation', tarifs)
    c = par_id.get('consultation', {})
    verifier(c.get('med') == st['med'] and c.get('q1') == st['q1'] and c.get('q3') == st['q3'],
             f"Outil de devis : mêmes chiffres que la page nationale (consultation, médiane {st['med']} €)")
    verifier(len(par_id.get('castration-chien', {}).get('poids', [])) == 2 and 'poids' not in c,
             "Outil de devis : repères petit et très grand chien pour la castration")
    verifier('test-fiv-felv' in par_id and par_id['test-fiv-felv']['especes'] == ['chat'],
             "Outil de devis : actes nationaux proposés, avec leur espèce")
    liste = json.loads((sortie / 'donnees' / 'cliniques.json').read_text(encoding='utf-8'))
    cles = {x[0] for x in liste['v']}
    verifier(len(cles) > 3000 and all(re.fullmatch(r'o\d{1,15}|g[A-Za-z0-9_-]{10,80}', k) for k in cles)
             and 'conditions' in liste,
             f"Liste des cliniques : {len(cles)} clés au format attendu par la réception, conditions de reprise")
    france = json.loads((sortie / 'donnees' / 'france-consultation.json').read_text(encoding='utf-8'))['v']
    absentes = [x.get('k') for x in france if x.get('k') not in cles]
    verifier(not absentes, "Chaque clinique tarifée se retrouve dans la liste (clé commune)", str(absentes[:3]))
    js = (REP / 'static' / 'js' / 'devis.js').read_text(encoding='utf-8')
    r = subprocess.run(['node', '--check', str(REP / 'static' / 'js' / 'devis.js')], capture_output=True, text=True)
    verifier(r.returncode == 0, "devis.js : syntaxe", r.stderr[-200:])
    verifier(not re.search(r'fetch\(\s*[\'"]https?:', js) and "'/api/signalement'" not in js
             and 'id="form-partage"' in page and 'action="/api/signalement"' in page,
             "Outil de devis : aucun envoi pendant la comparaison ; partage par formulaire vers le site seul")
    verifier('id="p-accord"' in page and 'required' in page.split('id="p-accord"')[1][:20],
             "Partage : accord explicite exigé")
    accueil = (sortie / 'index.html').read_text(encoding='utf-8')
    verifier('href="/verifier-mon-devis/"' in accueil and 'href="/partager-ma-facture/"' in accueil,
             "Accueil : entrées « Vérifier un devis » et « Partager ma facture »")
    mentions = (sortie / 'mentions-legales' / 'index.html').read_text(encoding='utf-8')
    verifier('Partager mes prix' in re.sub(r'\s+', ' ', _h.unescape(mentions)),
             "Mentions légales : traitement des devis et factures décrit")
def test_encart_site(sortie: Path):
    """L'encart « clinique la moins chère » donne le site de la clinique, et le suit quand le rayon change."""
    page = generer(sortie, 'castration-chat', 'croissy-sur-seine')
    m = re.search(r'<a class="encart-tel encart-site" id="enc-site"[^>]*href="([^"]*)"([^>]*)>', page)
    nom = re.search(r'<div class="encart-nom" id="enc-nom">([^<]*)</div>', page)
    fiche = re.search(r'data-nom="' + re.escape(nom.group(1)) + r'"[^>]*data-site="([^"]*)"', page) if nom else None
    verifier(m and m.group(1).startswith('http') and 'hidden' not in m.group(2)
             and fiche and fiche.group(1) == m.group(1),
             f"Encart : site de la clinique la moins chère ({m.group(1) if m else 'absent'})")
    js = (REP / 'static' / 'js' / 'liste.js').read_text(encoding='utf-8')
    verifier("getElementById('enc-site')" in js and "FRANCE.site" in js and "'data-site'" in js,
             "Encart : le site suit le rayon choisi et la France entière")


def test_citer_signaler(sortie: Path, html: str):
    """Idées tirées des comparateurs britanniques (audit du 17/11/2026) :
    chiffres citables sous licence, « Prix erroné ? » par fiche, prix anciens à confirmer."""
    sys.path.insert(0, str(REP / 'scripts'))
    from datetime import date
    from regles_tarifs import a_confirmer, JOURS_A_CONFIRMER
    auj = date(2026, 11, 19)
    verifier(JOURS_A_CONFIRMER == 183 and not a_confirmer('2026-05-20', auj)
             and a_confirmer('2026-05-19', auj) and not a_confirmer(None, auj)
             and not a_confirmer('2026-11-02', auj),
             "Fraîcheur : « à confirmer » au-delà de six mois, pas avant")
    gab = (REP / 'gabarits' / 'page_tarif.html').read_text(encoding='utf-8')
    js = (REP / 'static' / 'js' / 'liste.js').read_text(encoding='utf-8')
    gen = (REP / 'scripts' / 'generation.py').read_text(encoding='utf-8')
    verifier("c.a_confirmer" in gab and "if (c.ac)" in js and "'ac': a_confirmer_tarif(" in gen
             and "fiche['a_confirmer']" in gen,
             "Fraîcheur : mention sur les fiches de la page et sur la liste nationale")

    # « Prix erroné ? » : un lien par fiche tarifée, une fenêtre, un envoi vers la boîte de contact
    tarifees = len(re.findall(r'<div class="carte" data-dist=', html))
    liens = len(re.findall(r'class="lien-erreur" data-action="erreur" data-cle="[og][^"]+" data-clinique="[^"]+" data-ville="[^"]*" data-prix="\d+"', html))
    verifier(tarifees > 0 and liens == tarifees, f"Prix erroné : un lien par fiche tarifée ({liens} sur {tarifees})")
    modal = re.search(r'<div id="modal-erreur".*?</form>', html, re.S)
    verifier(modal and 'action="/api/erreur"' in modal.group(0) and 'name="site_web"' in modal.group(0)
             and 'name="motif"' in modal.group(0) and 'id="erreur-cle"' in modal.group(0)
             and 'value="prix-change"' in modal.group(0),
             "Prix erroné : formulaire complet, envoyé au site, protégé contre les robots")
    verifier("function ouvrirErreur" in js and "'data-action', 'erreur'" in js and "'data-cle', c.k" in js
             and "querySelectorAll('.modal-fond')" in js,
             "Prix erroné : aussi sur les fiches de la liste nationale, fermeture commune")

    # Chiffres citables : bloc, licence, balisage Dataset, cohérence avec les mentions légales
    nat = (sortie / 'tarifs' / 'castration-chat' / 'index.html').read_text(encoding='utf-8')
    bloc = re.search(r'id="citer">.*?</p>\s*<p class="citation" id="texte-citation">(.*?)</p>', nat, re.S)
    verifier(bloc and 'rel="license' in nat and 'CC BY 4.0' in nat
             and 'https://vetotarifs.fr/tarifs/castration-chat/' in bloc.group(1)
             and '/static/js/citer.js' in nat,
             "Citer : bloc et licence sur la page nationale")
    ld = [json.loads(x) for x in re.findall(r'<script type="application/ld\+json">(.*?)</script>', nat, re.S)]
    jeux = [n for d in ld for n in d.get('@graph', []) if n.get('@type') == 'Dataset']
    verifier(len(jeux) == 1 and jeux[0].get('license', '').startswith('https://creativecommons.org/licenses/by/4.0')
             and any(v['name'] == 'Prix médian' and v.get('unitText') == 'EUR' for v in jeux[0]['variableMeasured'])
             and '/' in jeux[0].get('temporalCoverage', ''),
             "Citer : balisage Dataset (licence, médiane en euros, période)")
    baro = (sortie / 'barometre-prix-veterinaires' / 'index.html').read_text(encoding='utf-8')
    verifier('id="texte-citation"' in baro and '"@type":"Dataset"' in baro.replace(' ', ''),
             "Citer : baromètre (bloc et Dataset)")
    mentions = (sortie / 'mentions-legales' / 'index.html').read_text(encoding='utf-8')
    llms = (sortie / 'llms.txt').read_text(encoding='utf-8')
    verifier('id="chiffres-de-synthese"' in mentions and 'CC BY 4.0' in llms,
             "Citer : mentions légales et llms.txt annoncent la même licence")
    css = (REP / 'static' / 'css' / 'style.css').read_text(encoding='utf-8')
    verifier(all(s in css for s in ('.lien-erreur', '.btn-copier', '.a-confirmer', '.carte-confirmer')),
             "Styles des trois ajouts présents")


def test_corrections_audit(sortie: Path):
    """Audit du 13/12/2026 : prix NAC, prix non confirmés par leur source, page d'urgence."""
    import regles_tarifs as R
    from datetime import date as _d
    nac = ['CONSULTATION NAC', 'Consultation mammifères Pour Lapins, Furets, Cochons d’Inde, Petits rongeurs, etc.',
           'Consultation Lapin, Lièvre', 'Consultation lapin ou rongeur', 'Puce électronique Furet taille Mini',
           'Identification électronique : NAC', 'Consultation NAC']
    mixtes = ['Consultation Chien / Chat / NAC', 'Consultation chien , chat , NAC',
              'Identification électronique Chien, Chat ou Furet et enregistrement au fichier national I-Cad']
    verifier(all(R.reserve_nac({'libelle_brut': l}) for l in nac) and not any(R.reserve_nac({'libelle_brut': l}) for l in mixtes),
             "Prix réservés aux NAC exclus, libellés chien-chat-NAC conservés")
    t = {'acte_id': 'consultation', 'prix_bas': 40, 'libelle_brut': 'Consultation', 'date_releve': '2026-12-01'}
    m = {'consultation': 43}
    r1, _ = R.fusionner_clinique([t], [], m, '2026-12-13')          # page lue, prix absent
    r2, _ = R.fusionner_clinique(r1, None, m, '2027-01-02')         # page illisible le mois suivant
    r3, _ = R.fusionner_clinique(r1, [dict(t)], m, '2027-01-02')    # prix retrouvé
    aujourd = _d(2027, 1, 5)
    verifier(R.a_confirmer_tarif(r1[0], aujourd) and R.tarif_valide(r1[0], aujourd)
             and not R.tarif_valide(r2[0], aujourd)
             and not R.a_confirmer_tarif(r3[0], aujourd) and R.CLE_NON_RETROUVE not in r3[0],
             "Prix non confirmé par sa source : « à confirmer », retiré au 2e relevé, rétabli s'il réapparaît")
    sus, _ = R.fusionner_clinique([dict(t, non_retrouve=1)], [dict(t, prix_bas=95)], m, '2027-01-02')
    verifier(sus[0].get(R.CLE_NON_RETROUVE) == 2, "Écart suspect répété : le compteur continue (retrait)")
    import collecte_tarifs as ct
    from regions import departement
    verifier(ct.extraire_prix('Castration chat 78€ Ovariectomie Chatte 125€ Castration chien Entre 160 et 220€') == (78, None, False)
             and ct.extraire_prix('Vaccin CHIEN CHPPiLR 69.6€') == (70, None, False)
             and ct.extraire_prix('54,49 €') == (54, None, False)
             and ct.debut_prix('Ovariectomie chienne < 10 kg : 340 €') == len('Ovariectomie chienne < 10 kg : '),
             "Extraction : premier montant du texte, centimes arrondis, libellé conservé")
    base = json.loads((REP / 'data' / 'cliniques_france.json').read_text(encoding='utf-8'))
    faux = [(k.get('code_postal'), k.get('departement')) for k in base
            if departement(k.get('code_postal')) and k.get('departement') != departement(k.get('code_postal'))]
    verifier(departement('69004') == '69' and departement('20137') == '2A' and departement('20200') == '2B'
             and departement('97400') == '974' and not faux,
             "Département de chaque fiche conforme à son code postal", str(faux[:3]))
    verifier(R.examen_a_part({'acte_id': 'echographie', 'libelle_brut': 'Échographie de gestation'})
             and not R.examen_a_part({'acte_id': 'echographie', 'libelle_brut': 'Echographie abdominale (hors diagnostic de gestation)'})
             and R.examen_a_part({'acte_id': 'test-fiv-felv', 'libelle_brut': 'Test Leucose'})
             and not R.examen_a_part({'acte_id': 'test-fiv-felv', 'libelle_brut': 'Test FIV/FelV'}),
             "Échographie de gestation et test de leucose seul : hors comparaison")
    with tempfile.TemporaryDirectory() as autre:
        g = generer(Path(autre), 'consultation', 'gueret')
    verifier('alerte-loin' in g and re.search(r'<div class="encart-prix" id="encart" hidden>', g),
             "Clinique tarifée la plus proche à plus de 30 km : explication, encart masqué (affiché si le visiteur change le rayon)")
    js_liste = (REP / 'static' / 'js' / 'liste.js').read_text(encoding='utf-8')
    verifier('!rayonChoisi && val(moins' in js_liste and 'documentée dans un rayon de' in js_liste,
             "Rayon changé par le visiteur : encart « la moins chère dans un rayon de N km », sans borne des 30 km")
    js = (REP / 'static' / 'js' / 'devis.js').read_text(encoding='utf-8')
    verifier('function verdictLocal' in js and 'SEUIL_LOCAL = 8' in js and "'consultation-urgence'" in js,
             "Vérificateur : verdict local à partir de 8 cliniques proches, cas de l'urgence")
    with tempfile.TemporaryDirectory() as autre:
        urg = [generer(Path(autre), 'consultation-urgence', v) for v in ('paris', 'toulouse')]
    verifier(urg and all('id="encart"' not in h and 'alerte-urgence' in h and 'Clinique la moins chère' not in h for h in urg),
             f"Pages d'urgence : pas d'encart « la moins chère », appel en tête ({len(urg)} pages)")


def test_erreurs_signalees(sortie: Path, html: str):
    """« Prix erroné ? » importé chaque jour : réception, masquage, relecture de la
    page de la clinique, décisions à la main, garde-fou contre les avalanches."""
    import os
    import shutil
    sys.path.insert(0, str(REP / 'scripts'))
    from datetime import date
    import erreurs
    import regles_tarifs
    auj = date(2026, 11, 19)

    # 1. Réception (functions/api/erreur.js)
    if shutil.which('node'):
        with tempfile.TemporaryDirectory() as tmp:
            module = Path(tmp) / 'erreur.mjs'
            shutil.copy(REP / 'functions' / 'api' / 'erreur.js', module)
            essai = (f"const m = await import({json.dumps(module.as_uri())});"
                     "const d = new Date('2026-11-19T10:00:00Z');"
                     "console.log(JSON.stringify(["
                     "m.validerErreur({acte:'castration-chat',clinique:'o123456',prix:'60',motif:'prix-change',prix_correct:'75',email:'a@b.fr'}, d),"
                     "m.validerErreur({acte:'castration-chat',clinique:'o123456',prix:'60',motif:'nimporte'}, d),"
                     "m.validerErreur({acte:'castration-chat',clinique:'Clinique X',prix:'60',motif:'autre'}, d),"
                     "m.validerErreur({acte:'castration-chat',clinique:'o123456',prix:'0',motif:'autre'}, d)]));")
            r = subprocess.run(['node', '--input-type=module', '-e', essai], capture_output=True, text=True)
            if r.returncode:
                verifier(False, "Erreurs : fonction de réception exécutable", r.stderr[-300:])
            else:
                ok, motif, cle, prix = json.loads(r.stdout)
                e = ok.get('erreur_prix', {})
                verifier(e.get('prix') == 60 and e.get('prix_correct') == 75 and e.get('motif') == 'prix-change'
                         and 'email' not in e and e.get('clinique') == 'o123456',
                         "Erreurs : signalement valide accepté, sans adresse électronique")
                verifier(motif.get('erreur') == 'motif' and cle.get('erreur') == 'clinique'
                         and prix.get('erreur') == 'prix', "Erreurs : saisies invalides refusées")
    export = (REP / 'functions' / 'api' / 'signalements.js').read_text(encoding='utf-8')
    verifier("lister('e:')" in export and 'erreurs' in export, "Erreurs : exportées avec les prix déclarés")

    # 2. Import : normalisation, clôture des signalements sans objet, décisions
    cl = [{'osm_id': 1, 'nom': 'A', 'tarifs': [{'acte_id': 'castration-chat', 'prix_bas': 60,
                                               'date_releve': '2026-11-02'}]}]
    recus = [{'id': '2026-11-19-aaaa', 'date': '2026-11-19T10:00:00Z', 'acte': 'castration-chat',
              'clinique': 'o1', 'prix': 60, 'motif': 'autre-soin'},
             {'id': '2026-11-19-bbbb', 'date': '2026-11-19T10:05:00Z', 'acte': 'castration-chat',
              'clinique': 'o1', 'prix': 45, 'motif': 'prix-change'},
             {'id': '2026-11-19-cccc', 'date': '2026-11-19T10:06:00Z', 'acte': 'castration-chat',
              'clinique': 'o1', 'prix': 60, 'motif': 'autre', 'essai': True},
             {'id': '2026-11-19-aaaa', 'date': '2026-11-19T10:00:00Z', 'acte': 'castration-chat',
              'clinique': 'o1', 'prix': 60, 'motif': 'autre-soin'}]
    liste = erreurs.nouveaux(recus, [])
    verifier([e['id'] for e in liste] == ['2026-11-19-aaaa', '2026-11-19-bbbb']
             and all(e['statut'] == 'en_attente' for e in liste),
             "Erreurs : doublons et essais écartés, nouveaux en attente")
    erreurs.clore_obsoletes(liste, cl, auj)
    verifier([e['statut'] for e in liste] == ['en_attente', 'corrige'],
             "Erreurs : un montant qui n'est plus publié clôt le signalement")
    erreurs.decider(liste, '2026-11-19-aaaa', 'retire', auj)
    verifier(liste[0]['statut'] == 'retire' and liste[0]['par'] == 'main',
             "Erreurs : décision à la main enregistrée")

    # 3. Masquage : tout ce qui passe par tarifs_affichables
    c = {'osm_id': 1, 'tarifs': [{'acte_id': 'castration-chat', 'prix_bas': 60, 'date_releve': '2026-11-02'},
                                 {'acte_id': 'consultation', 'prix_bas': 45, 'date_releve': '2026-11-02'}]}
    regles_tarifs.definir_masques({('o1', 'castration-chat', 60)})
    vus = [t['acte_id'] for t in regles_tarifs.tarifs_affichables(c, auj)]
    regles_tarifs.definir_masques({('o1', 'castration-chat', 70)})
    vus_autre = [t['acte_id'] for t in regles_tarifs.tarifs_affichables(c, auj)]
    regles_tarifs.definir_masques(None)
    verifier(vus == ['consultation'] and vus_autre == ['castration-chat', 'consultation'],
             "Masquage : seul le montant signalé disparaît")

    # 4. Relecture de la page de la clinique, sans réseau (lecture simulée)
    import actualiser_tarifs as at
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / 'c.json').write_text(json.dumps([{'osm_id': 7, 'nom': 'B', 'ville': 'X', 'lat': 1, 'lon': 1,
            'tarifs': [{'acte_id': 'castration-chat', 'prix_bas': 60, 'libelle_brut': 'Castration chat',
                        'date_releve': '2026-10-02', 'date_modif': '2026-10-02'},
                       {'acte_id': 'consultation', 'prix_bas': 45, 'libelle_brut': 'Consultation',
                        'date_releve': '2026-10-02', 'date_modif': '2026-10-02'}]}]), encoding='utf-8')
        (t / 'b.json').write_text('{}', encoding='utf-8')
        (t / 'p.json').write_text(json.dumps({'7': {'url_tarifs': 'https://exemple.fr/tarifs'}}), encoding='utf-8')
        sauve = (at.CLINIQUES, at.BRUTS, at.PAGES, at.HISTORIQUE, at.relever)
        at.CLINIQUES, at.BRUTS, at.PAGES, at.HISTORIQUE = t / 'c.json', t / 'b.json', t / 'p.json', t / 'h.jsonl'
        at.relever = lambda cible: {'lue': True, 'url': cible['url'], 'statut': 'ok', 'tarifs': [
            {'acte_id': 'castration-chat', 'prix_bas': 60, 'libelle_brut': 'Castration chat'},
            {'acte_id': 'consultation', 'prix_bas': 48, 'libelle_brut': 'Consultation'}]}
        try:
            res = at.reverifier({'o7'}, '2026-11-19')
        finally:
            at.CLINIQUES, at.BRUTS, at.PAGES, at.HISTORIQUE, at.relever = sauve
        base = json.loads((t / 'c.json').read_text(encoding='utf-8'))[0]['tarifs']
        sig = [{'id': 'x1', 'date': '2026-11-19', 'acte': 'castration-chat', 'clinique': 'o7', 'prix': 60,
                'motif': 'prix-change', 'statut': 'en_attente'},
               {'id': 'x2', 'date': '2026-11-19', 'acte': 'consultation', 'clinique': 'o7', 'prix': 45,
                'motif': 'prix-change', 'statut': 'en_attente'},
               {'id': 'x3', 'date': '2026-11-19', 'acte': 'consultation', 'clinique': 'o7', 'prix': 45,
                'motif': 'autre-soin', 'statut': 'en_attente'}]
        erreurs.appliquer_relecture(sig, res, auj)
        verifier(res.get('o7', {}).get('lue') and base[0]['date_releve'] == '2026-11-19' and base[1]['prix_bas'] == 48,
                 "Relecture : page relue, prix confirmé redaté, prix changé mis à jour")
        verifier([s['statut'] for s in sig] == ['confirme', 'corrige', 'en_attente'],
                 "Relecture : confirmé revient, changé corrigé, autre motif reste masqué")
        verifier(erreurs.a_relire(sig) == set(), "Relecture : seuls les motifs « le prix a changé » sont relus")

    # 5. Import complet hors ligne, et garde-fou contre les avalanches
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        fiche = re.search(r'data-cle="([og][^"]+)" data-clinique="[^"]+" data-ville="[^"]*" data-prix="(\d+)"', html)
        un = {'id': '2026-11-19-dddd', 'date': '2026-11-19T10:00:00Z', 'acte': 'consultation',
              'clinique': fiche.group(1), 'prix': int(fiche.group(2)), 'motif': 'autre-soin'}
        (t / 'liste.json').write_text(json.dumps({'etat': 'ok', 'signalements': [], 'erreurs': [un]}), encoding='utf-8')
        (t / 'trop.json').write_text(json.dumps({'etat': 'ok', 'signalements': [], 'erreurs': [
            dict(un, id=f'2026-11-19-{i:04d}') for i in range(erreurs.SEUIL_AVALANCHE + 1)]}), encoding='utf-8')
        shutil.copy(REP / 'data' / 'contributions.json', t / 'contrib.json')
        env = dict(os.environ, VETO_ERREURS=str(t / 'err.json'), VETO_CONTRIBUTIONS=str(t / 'contrib.json'))
        imp = [sys.executable, str(REP / 'scripts' / 'importer_contributions.py'), '--sans-relecture', '--fichier']
        trop = subprocess.run(imp + [str(t / 'trop.json')], capture_output=True, text=True, env=env)
        verifier(trop.returncode == 2 and not (t / 'err.json').exists(),
                 "Garde-fou : une avalanche de signalements n'importe rien et fait échouer l'import")
        r = subprocess.run(imp + [str(t / 'liste.json')], capture_output=True, text=True, env=env)
        importes = json.loads((t / 'err.json').read_text(encoding='utf-8')) if (t / 'err.json').exists() else []
        verifier(r.returncode == 0 and [e['statut'] for e in importes] == ['en_attente'],
                 "Import : signalement ajouté, en attente", r.stderr[-300:])
        # La page régénérée ne montre plus ce prix sur cette fiche
        page = generer(t / 'site', 'consultation', 'viroflay', {'VETO_ERREURS': str(t / 'err.json')})
        verifier(f'data-cle="{fiche.group(1)}" data-clinique' not in page or
                 not re.search(rf'data-cle="{re.escape(fiche.group(1))}"[^>]*data-prix="{fiche.group(2)}"', page),
                 "Masquage : le prix signalé disparaît de la page régénérée")

    gab = (REP / 'gabarits' / 'merci_erreur.html').read_text(encoding='utf-8')
    merci = (sortie / 'merci-signalement' / 'index.html')
    verifier(merci.exists() and 'noindex' in gab, "Page de remerciement, hors index")
    wf = (REP / '.github' / 'workflows' / 'signalements.yml').read_text(encoding='utf-8')
    verifier('data/erreurs_signalees.json' in wf and 'data/cliniques_france.json' in wf,
             "Flux quotidien : publie les signalements et la base relue")


def test_facture(html: str):
    """Facture facultative : formulaire, réception bornée, lecture protégée, mention légale."""
    verifier('enctype="multipart/form-data"' in html and 'name="facture"' in html
             and 'accept="image/jpeg,image/png,image/webp,image/heic,application/pdf"' in html,
             "Formulaire : facture facultative, types restreints")
    verifier("jamais publiée" in html and "90 jours" in html, "Formulaire : durée et usage de la facture annoncés")
    fn = (REP / 'functions' / 'api' / 'signalement.js').read_text(encoding='utf-8')
    verifier('FACTURE_MAX = 5 * 1024 * 1024' in fn and 'expirationTtl: FACTURE_TTL' in fn and 'l.facture = true' in fn,
             "Réception : 5 Mo, effacement automatique, seul un drapeau exporté")
    lecture = (REP / 'functions' / 'api' / 'facture' / '[id].js').read_text(encoding='utf-8')
    verifier('env.CLE_ADMIN' in lecture and '404' in lecture and 'no-store' in lecture,
             "Lecture : clé secrète exigée, 404 sinon, jamais en cache")
    mentions = (REP / 'gabarits' / 'mentions.html').read_text(encoding='utf-8')
    verifier('90 jours' in mentions and 'effacement anticipé' in mentions, "Mentions légales : conservation et effacement")


def test_accessibilite(html: str):
    """Repères, états et annonces attendus par les technologies d'assistance."""
    verifier('lien-evitement' in html, "Lien d'évitement présent")
    verifier('<main id="contenu"' in html, "Balise <main> identifiée")
    verifier('aria-pressed' in html, "État des boutons bascule annoncé")
    verifier('aria-live' in html, "Compteur de résultats annoncé")
    verifier('lang="fr"' in html, "Langue du document déclarée")


def test_courriels(sortie: Path, html: str):
    """Lien « Écrire » : aucune adresse de clinique en clair dans les pages ni
    dans les listes nationales ; retraits appliqués à la génération."""
    sys.path.insert(0, str(REP / 'scripts'))
    import courriels
    adresse = 'contact@clinique-des-lilas.fr'
    verifier(courriels.decoder(courriels.encoder(adresse)) == adresse
             and adresse not in courriels.encoder(adresse), "Adresse encodée, décodable")
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / 'courriels.json').write_text(json.dumps({
            'a': {'courriel': 'contact@a.fr'}, 'b': {'courriel': 'contact@b.fr'},
            'c': {'courriel': 'Accueil@c.fr'}}), encoding='utf-8')
        (t / 'courriels_retires.json').write_text(json.dumps({'retraits': [
            {'cle': 'b'}, {'courriel': 'accueil@c.fr'}]}), encoding='utf-8')
        verifier(courriels.charger(t) == {'a': 'contact@a.fr'}, "Retraits appliqués (clinique, adresse)")
    adresses = set(courriels.charger().values())
    fuites = [f.relative_to(sortie) for f in list(sortie.rglob('*.html')) + list(sortie.rglob('*.json'))
              if any(a in f.read_text(encoding='utf-8', errors='replace') for a in adresses)]
    verifier(not fuites, f"Aucune des {len(adresses)} adresses en clair dans les pages", str(fuites[:3]))
    verifier('/static/js/courriel.js' in html, "Script de révélation chargé sur les pages ville")
    if adresses:
        codes = [l.get('e') for f in (sortie / 'donnees').glob('france-*.json')
                 for l in json.loads(f.read_text(encoding='utf-8'))['v'] if l.get('e')]
        verifier(codes and all(courriels.decoder(c) in adresses for c in codes),
                 "Listes nationales : adresses encodées présentes et valides", f"{len(codes)} codes")


def test_scalabilite():
    """Cloudflare Pages plafonne à 20 000 fichiers par déploiement."""
    villes = json.loads((REP / 'data' / 'villes.json').read_text(encoding='utf-8'))
    actes = json.loads((REP / 'data' / 'actes.json').read_text(encoding='utf-8'))
    # + pages crémation, + listes nationales du curseur (une par acte)
    n = len([v for v in villes if v.get('lat')]) * len(actes) + 60 + 97 + len(actes)
    verifier(n < 18500, f"Marge suffisante sous le plafond Cloudflare ({n} fichiers)",
             "au-delà de 18 500, prévoir un découpage ou un plan payant")


def main():
    print("Contrôles de non-régression VétoTarifs\n")
    with tempfile.TemporaryDirectory() as tmp:
        sortie = Path(tmp)
        html = generer(sortie, 'consultation', 'viroflay')

        print("Structure HTML")
        test_structure_html(html)
        print("\nDonnées affichées")
        test_donnees_visibles(html)
        print("\nCohérence du rayon")
        test_coherence_rayon(html)
        print("\nFeuille de style")
        test_css_applique(html)
        print("\nFormulaires")
        test_formulaires(html)
        print("\nIndexation")
        test_indexation(sortie)
        print("\nDonnées structurées")
        test_donnees_structurees(html)
        print("\nPrépositions devant les communes")
        test_prepositions(sortie)

        # Les contrôles suivants portent sur les pages d'index : il faut les
        # produire. Quelques secondes, sans les 14 760 pages locales.
        import os
        subprocess.run([sys.executable, str(REP / 'scripts' / 'pages_annexes.py')],
                       check=True, capture_output=True,
                       env=dict(os.environ, VETO_SORTIE=str(sortie)))
        print("\nStructure des pages")
        test_balises_equilibrees(sortie, html)
        print("\nTitres des pages nationales")
        test_titres_seo(sortie)
        print("\nMaillage interne")
        test_liens_internes(sortie)
        print("\nDonnées structurées des pages d'index")
        test_donnees_structurees(
            (sortie / 'tarifs' / 'index.html').read_text(encoding='utf-8'))
        print("\nPrix déclarés par des visiteurs")
        test_contributions(sortie)
        print("\nLien commercial")
        test_affiliation(sortie, html)
        print("\nSynthèse, rayon et prix nationaux")
        test_synthese_rayon(sortie)
        print("\nDétartrage et anesthésie")
        test_anesthesie(sortie)
        print("\nPages de garde retenues")
        test_pages_garde(sortie)
        print("\nPrix selon le poids du chien")
        test_prix_selon_poids(sortie)
        print("\nQuestions chiffrées des pages nationales et titres crémation")
        test_questions_actes(sortie)
        print("\nRecherche de commune")
        test_recherche_communes(sortie)
        print("\nBaromètre des prix")
        test_barometre(sortie)
        print("\nPrix par type d'examen")
        test_types_actes(sortie)
        print("\nTitres des pages de garde et d'urgence")
        test_titres_urgence()
        print("\nBudget vétérinaire et guide")
        test_budget(sortie)
        print("\nCrémation d'un animal")
        test_cremation(sortie)
        test_verification_crematoriums()
        print("\nDates des données")
        test_dates_reelles(sortie, html)
        print("\nRègles de l'actualisation automatique")
        test_regles_tarifs()
        print("\nSécurité")
        test_securite(html)
        print("\nProtection de la base des prix")
        test_protection_donnees(sortie)
        print("\nCe que couvre le tarif")
        test_couverture(sortie)
        print("\nActes nationaux")
        test_actes_nationaux(sortie)
        print("\nObservatoire")
        test_observatoire(sortie)
        print("\nFacture jointe")
        test_facture(html)
        print("\nMédiane, moitié centrale et poids du chien")
        test_mediane_poids(sortie)
        print("\nVérificateur de devis et partage de facture")
        test_outil_devis(sortie)
        print("\nEncart de la clinique la moins chère")
        test_encart_site(sortie)
        print("\nCiter les chiffres, signaler un prix, fraîcheur")
        test_citer_signaler(sortie, html)
        print("\nPrix signalés comme erronés")
        test_erreurs_signalees(sortie, html)
        test_corrections_audit(sortie)
        print("\nLien « Écrire »")
        test_courriels(sortie, html)
        print("\nAccessibilité")
        test_accessibilite(html)
        print("\nFichiers de données")
        test_donnees_sources()
        print("\nScalabilité")
        test_scalabilite()

    print()
    if echecs:
        print(f"❌ {len(echecs)} contrôle(s) en échec :")
        for e in echecs:
            print(f"   - {e}")
        sys.exit(1)
    print("✅ Tous les contrôles passent.")


if __name__ == '__main__':
    main()
