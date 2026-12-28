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

from jinja2 import Environment, FileSystemLoader, pass_context, select_autoescape

import sys
sys.path.insert(0, str(Path(__file__).parent))
from regles_tarifs import (ACTES_MENTION_ANESTHESIE, a_confirmer, a_confirmer_tarif, bilan_anesthesie, hors_champ, mention_anesthesie,
                           periode_fr, premier_par_acte, stats_acte, tarifs_affichables, SEUIL_MEDIANE)
import affiliation
import budget as budget_vet
from types_actes import POIDS, prix_par_type, prix_selon_poids, type_tarif
import poids_chien
import outil_devis
from statistiques import (SEUIL_DEPARTEMENT, SEUIL_REGION, consultation_par_departement,
                          contexte_barometre, essentiel_acte, publication_par_region,
                          insecables, nombre_fr, prix_par_acte, stats_regions)
import contributions
import courriels
import cremation
import pages_garde
import questions_actes
import couverture_actes
from francais import un_une

REP_PROJET  = Path(__file__).parent.parent
REP_DONNEES = REP_PROJET / 'data'
REP_GAB     = REP_PROJET / 'gabarits'
REP_SORTIE  = Path(os.environ.get('VETO_SORTIE', REP_PROJET / 'dist'))

DOMAINE = 'https://vetotarifs.fr'

# Identifiants des formulaires Formspree — mêmes valeurs que dans generation.py
FORMSPREE_CONTRIBUTION = 'xnpabpqe'

FICHIER_DATES = '_dates_pages.json'  # écrit par generation.py
SLUG_BAROMETRE = 'barometre-prix-veterinaires'
SLUG_FRAIS = 'frais-veterinaires'
SLUG_GUIDE = 'guide-assurance-sante-animale'

# Ce qui fait varier le prix, par acte. Texte explicatif, aucune donnée chiffrée
# inventée : les chiffres affichés proviennent tous des tarifs collectés.
# Facteurs de variation, partagés avec le générateur de pages locales
with open(Path(__file__).parent.parent / 'data' / 'facteurs.json', encoding='utf-8') as _f:
    FACTEURS = {k: [tuple(x) for x in v] for k, v in json.load(_f).items()}

# Date de construction : ne sert qu'au filtre d'ancienneté des prix et à la
# mention de copyright. Toute date présentée comme celle des données vient
# des relevés eux-mêmes (voir dates_donnees).
AUJ   = date.today()
ANNEE = AUJ.year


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
        osm = [c for c in json.load(f) if not hors_champ(c)]   # cabinets pour chevaux
    # Un prix non revu depuis un an n'est plus publié (regles_tarifs.py)
    tarifs = []
    for c in osm:
        # Seuls comptent les prix rattachés à un acte : une page de boutique
        # (« remise immédiate jusqu'à 14 € ») faisait passer 28 cabinets pour
        # des cliniques tarifées dans le baromètre et « Qui sommes-nous ».
        valides = [t for t in tarifs_affichables(c, AUJ) if t.get('acte_id')]
        if valides:
            tarifs.append(dict(c, statut='ok', tarifs=valides))
    return villes, actes, tarifs, osm


def dates_donnees(tarifs: list, actes: list) -> dict:
    """
    Dates réelles des prix publiés, globalement et acte par acte :
    'releves' (dates de dernier relevé) et 'modif' (dernière variation).
    """
    par_acte = {a['id']: {'releves': [], 'modif': None} for a in actes}
    tout = {'releves': [], 'modif': None}
    for c in tarifs:
        vus = set()
        for t in c.get('tarifs', []):
            a = t.get('acte_id')
            if not a or a in vus or a not in par_acte:
                continue
            vus.add(a)
            for cible in (par_acte[a], tout):
                cible['releves'].append(t['date_releve'])
                m = t.get('date_modif', t['date_releve'])
                cible['modif'] = max(filter(None, (cible['modif'], m)))
    return {'tout': tout, 'actes': par_acte}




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
                    'courriel':   courriels.code(c),    # encodé, révélé au clic
                    'source':     c.get('url_tarifs', ''),
                    'lat':        c.get('lat'),
                    'lon':        c.get('lon'),
                    'prix':       t['prix_bas'],
                    'prix_haut':  t.get('prix_haut'),
                    'type':       (type_tarif(acte_id, t.get('libelle_brut', '')) or {}).get('nom'),
                    'type_phrase': (type_tarif(acte_id, t.get('libelle_brut', '')) or {}).get('phrase'),
                    'anesthesie': mention_anesthesie(acte_id, t.get('libelle_brut', '')),
                    'a_confirmer': a_confirmer_tarif(t, AUJ),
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
        'types':        prix_par_type(acte_id, tarifs),
        'poids':        prix_selon_poids(acte_id, tarifs),
        # Petit et très grand chien, sur les mêmes cliniques (poids_chien.py)
        'poids_ref':    poids_chien.stats_poids(acte_id, tarifs),
        'moins_cheres': lignes[:10],
        'toutes':       lignes,
        'plus_cheres':  lignes[-3:][::-1] if len(lignes) > 12 else [],
        'tranches':     tranches,
        'total':        len(lignes),
    }


# Limite d'affichage de Google : au-delà, le titre est tronqué et le prix —
# l'information qui décide du clic — disparaît. Même borne que titre_page().
LIMITE_TITRE = 60


def titre_national(acte: dict, st: dict, annee: int) -> str:
    """
    Titre d'une page nationale : prix réel en clair, espèce nommée, année.

    Les pages ville × acte portent leur fourchette dans le titre et obtenaient
    2,83 % de clics ; les pages nationales n'en portaient aucune et plafonnaient
    à 0,66 % pour 2 288 impressions. On dégrade par paliers plutôt que de
    laisser tronquer.
    """
    lib = acte.get('libelle_national', acte['libelle'].lower())
    if not st.get('n'):
        # Pages annuaire (urgences) : aucun prix à annoncer, la promesse est
        # de trouver vite un praticien joignable.
        return (f"{acte.get('libelle_seo', acte['libelle'])} : "
                f"trouver une clinique ouverte")
    # 13/12/2026, choix de Gilles : promesse « où payer le moins cher ? »
    # plutôt que la fourchette. Avec la fourchette dans le titre (depuis
    # octobre), ces pages restaient à 0,95 % de clics (9 522 affichages en
    # 28 jours au 17/11). « Prix » reste en tête : c'est le mot des requêtes.
    # Les prix passent dans la description. Mesure : écart de taux de clic
    # avec les pages ville sur les mêmes semaines ; seuil 0,5 point.
    if 'urgence' in acte['id']:
        # Urgence : on ne choisit pas une clinique pour son prix. Fourchette.
        return f"Prix {lib} : {st['min']} à {st['max']} €"
    essais = [
        f"Prix {lib} : où payer le moins cher ?",
        f"Prix {lib} : où payer moins cher ?",
        f"Prix {lib} : comparez les cliniques",
        f"Prix {lib} {annee}",
    ]
    for e in essais:
        if len(e) <= LIMITE_TITRE:
            return e
    return essais[-1]


def description_nationale(acte: dict, st: dict, types: dict | None = None,
                          poids: dict | None = None, accroche: str = '',
                          poids_ref: dict | None = None) -> str:
    """Description affichée sous le titre dans les résultats de recherche."""
    lib = acte.get('libelle_national', acte['libelle'].lower())
    if not st.get('n'):
        return (f"{lib[0].upper()}{lib[1:]} : cliniques joignables partout en France, "
                f"avec téléphone, adresse et itinéraire. Trouvez la plus proche "
                f"de chez vous.")
    # 28/12/2026 (suivi du 28/12) : la description met d'abord en avant ce que
    # Google ne montre pas dans ses résultats, la clinique la moins chère près
    # de chez soi ; la médiane, que Google affiche déjà (réponses IA, extraits),
    # sort. La fourchette nationale reste, comme raison de comparer : « En
    # France », jamais « près de chez vous ». Aucun nombre de cliniques.
    # Avant (13/12) : « Prix habituel M €, mais de A à B € selon la clinique. »
    selon = "selon la clinique et le poids" if (poids or poids_ref) else "selon la clinique"
    if types:
        selon = ("selon la clinique et le vaccin" if acte['id'].startswith('vaccination')
                 else "selon la clinique et l'examen")
    ecart = (f"En France : de {st['min']} à {st['max']} € {selon}."
             if st['min'] != st['max'] else f"En France : {st['med']} €.")
    if 'urgence' in acte['id']:
        return f"{ecart} Tapez votre ville et trouvez une clinique ouverte autour de vous."
    if acte.get('national_seul'):
        return (f"Les cliniques classées de la moins chère à la plus chère, avec téléphone "
                f"et itinéraire. {ecart}")
    return (f"Tapez votre ville : les cliniques les moins chères autour de chez vous, avec "
            f"prix et itinéraire. {ecart}")


def contexte_index_actes(actes: list, stats: dict, nb_cliniques: int,
                         annee: int, date_modif: str | None) -> dict:
    """
    Page /tarifs/ : tableau national de tous les actes.

    Les requêtes génériques — « tarifs vétérinaire », « prix vétérinaire »,
    « frais vétérinaire » — totalisaient 752 impressions sans aucun clic, en
    position 60 et au-delà : aucune page du site ne les visait. Cette page
    devient leur cible, avec un tableau de prix comme contenu principal.
    """
    # Ordre de actes.json — consultations, chirurgie, prévention, imagerie —
    # plutôt que par nombre de relevés : un lecteur qui cherche « castration
    # chien » doit la trouver à côté de « castration chat », pas dispersée.
    # Seuls les actes sans aucun prix passent en fin de tableau.
    actes_tries = sorted(actes, key=lambda a: 0 if stats[a['id']]['n'] else 1)
    documentes = [a for a in actes_tries if stats[a['id']]['n']]
    if documentes:
        bas = min(stats[a['id']]['min'] for a in documentes)
        haut = max(stats[a['id']]['max'] for a in documentes)
        releves = sum(stats[a['id']]['n'] for a in documentes)
    else:
        bas = haut = releves = 0

    titre = f"Tarifs vétérinaires {annee} : tous les prix chien et chat"
    # Pour la description : les trois actes les mieux documentés, qui portent
    # les fourchettes les plus solides — ordre indépendant de celui du tableau.
    vitrine = sorted(documentes, key=lambda a: -stats[a['id']]['n'])
    tete = "Prix des actes vétérinaires en France : "
    queue = ". Fourchettes relevées clinique par clinique."
    exemples: list[str] = []
    for a in vitrine:
        essai = exemples + [f"{a['libelle_national']} "
                            f"{stats[a['id']]['min']}-{stats[a['id']]['max']} €"]
        # Au-delà d'environ 160 caractères, Google coupe la description.
        if len(tete + ', '.join(essai) + queue) > 160:
            break
        exemples = essai
    description = tete + ', '.join(exemples) + queue

    faq = []
    if documentes:
        faq = [
            ("Combien coûte une visite chez le vétérinaire ?",
             f"Une consultation simple se situe entre "
             f"{stats['consultation']['min']} € et "
             f"{stats['consultation']['max']} €, pour une médiane de "
             f"{stats['consultation']['med']} €. S'y ajoutent les actes réalisés "
             f"pendant la visite — vaccin, identification, examens — facturés "
             f"séparément."
             if stats.get('consultation', {}).get('n') else
             "Le montant dépend de l'acte réalisé : le tableau ci-dessus donne "
             "la fourchette relevée pour chacun."),
            ("Les tarifs vétérinaires sont-ils réglementés ?",
             "Non. Les honoraires vétérinaires sont libres en France depuis 1987. "
             "Il n'existe ni barème officiel, ni plafond, ni remboursement par "
             "l'Assurance maladie. Chaque praticien fixe ses prix, ce qui explique "
             "des écarts importants pour un même acte."),
            ("Peut-on demander un devis à son vétérinaire ?",
             "Oui, et c'est vivement conseillé avant toute intervention "
             "chirurgicale. Le devis écrit détaille ce que le forfait comprend : "
             "anesthésie, examens préalables, médicaments, suivi. Deux prix ne "
             "sont comparables qu'à contenu égal."),
            ("D'où viennent les prix affichés sur ce site ?",
             f"Ils sont relevés sur les sites internet publics des cliniques "
             f"vétérinaires, puis rattachés à leur commune. "
             f"{releves} relevés de prix alimentent aujourd'hui les fourchettes "
             f"présentées, sur {nb_cliniques} établissements référencés. Les "
             f"cliniques qui ne publient pas leurs tarifs apparaissent sans prix."),
        ]

    graphe = [
        {'@type': 'WebPage', 'name': titre, 'description': description,
         'inLanguage': 'fr-FR', **({'dateModified': date_modif} if date_modif else {})},
        {'@type': 'BreadcrumbList', 'itemListElement': [
            {'@type': 'ListItem', 'position': 1, 'name': 'Accueil',
             'item': f'{DOMAINE}/'},
            {'@type': 'ListItem', 'position': 2, 'name': 'Tarifs vétérinaires'},
        ]},
    ]
    if faq:
        graphe.append({'@type': 'FAQPage', 'mainEntity': [
            {'@type': 'Question', 'name': q,
             'acceptedAnswer': {'@type': 'Answer', 'text': r}} for q, r in faq]})

    return {'titre': titre, 'description': description, 'faq': faq,
            'actes_tries': actes_tries, 'prix_bas': bas, 'prix_haut': haut,
            'nb_releves': releves,
            'donnees_structurees': {'@context': 'https://schema.org',
                                    '@graph': graphe}}


# Nom de l'acte dans la phrase-réponse en tête des pages nationales (28/12/2026) :
# « En France, une stérilisation de la chienne coûte… », plus naturel que le
# libellé court des titres (« stérilisation chienne »).
PHRASE_ACTE = {
    'castration-chien': 'castration du chien', 'sterilisation-chienne': 'stérilisation de la chienne',
    'castration-chat': 'castration du chat', 'sterilisation-chatte': 'stérilisation de la chatte',
    'vaccination-chien': 'vaccin annuel du chien', 'vaccination-chat': 'vaccin annuel du chat',
    'detartrage-chien': 'détartrage du chien', 'detartrage-chat': 'détartrage du chat',
    'puce-electronique': 'puce électronique (chien ou chat)', 'radio-veterinaire': 'radiographie (chien ou chat)',
    'echographie': 'échographie (chien ou chat)', 'bilan-sanguin': 'bilan sanguin (chien ou chat)',
}


def phrase_acte(acte: dict) -> str:
    nom = PHRASE_ACTE.get(acte['id'], acte.get('libelle_national', acte['libelle'].lower()))
    return f"{un_une(nom)} {nom}"


def faq_nationale(acte: dict, st: dict, detail: dict) -> list[tuple[str, str]]:
    """
    Questions-réponses d'une page nationale, en couples (question, réponse).

    Même source pour le JSON-LD et pour la section visible : le balisage FAQPage
    n'est admis par Google que si les réponses figurent telles quelles dans la
    page. Aucun chiffre n'est écrit en dur, tous viennent des tarifs relevés.
    """
    if not st.get('n'):
        return []
    lib = acte.get('libelle_national', acte['libelle'].lower())
    art = un_une(lib)
    faq = [
        (f"Quel est le prix d'{art} {lib} en France ?",
         f"Les tarifs relevés vont de {st['min']} € à {st['max']} €, pour une "
         f"médiane de {st['med']} €, sur {st['n']} clinique"
         f"{'s' if st['n'] > 1 else ''} vétérinaire"
         f"{'s' if st['n'] > 1 else ''} française"
         f"{'s' if st['n'] > 1 else ''} publiant leurs prix. "
         f"L'écart entre le moins cher et le plus cher atteint "
         f"{st['max'] - st['min']} €, soit "
         f"{nombre_fr(round(st['max'] / st['min'], 1))} fois le tarif le plus bas."),
    ]
    types = detail.get('types')
    if types:
        for t in types['types']:
            faq.append((
                t['question'],
                f"Sur {t['n']} cliniques qui publient ce tarif, une "
                f"{t['phrase']} coûte de {t['min']} € à "
                f"{t['max']} €, pour une médiane de {t['med']} €."))
        if types.get('question_espece') and not types['especes_citees']:
            bas = min(types['types'], key=lambda t: t['med'])
            haut = max(types['types'], key=lambda t: t['med'])
            faq.append((
                types['question_espece'],
                f"Aucun des {types['total']} tarifs relevés ne distingue le chien "
                f"du chat : les cliniques affichent un prix par examen, pas par "
                f"espèce. L'écart vient de l'examen lui-même : la médiane va de "
                f"{bas['med']} € pour {bas['court']} à {haut['med']} € pour "
                f"{haut['court']}."))
    # Consultation, vaccins, puce : questions précises tirées des tarifs
    faq += detail.get('questions', [])
    po = detail.get('poids')
    pr = detail.get('poids_ref')
    if pr and acte['id'] in POIDS:
        q = POIDS[acte['id']]
        petit, grand = pr['lignes']
        faq.append((
            q['question'],
            f"Pour un très grand chien ({grand['kg']} kg), le prix médian est de {grand['med']} € : "
            f"la moitié des cliniques demande entre {grand['q1']} et {grand['q3']} €. Pour un petit "
            f"chien ({petit['kg']} kg), la médiane est de {petit['med']} €. Calcul sur les mêmes "
            f"{pr['n']} cliniques, d'après leur grille par poids ou les deux bornes de leur fourchette."))
        faq.append((
            q['question_poids'],
            f"Le plus souvent, oui. Dans une même clinique, un très grand chien coûte en médiane "
            f"{pr['ecart_med']} € de plus qu'un petit chien. {pr['part_prix_unique']} % des cliniques "
            f"comparées affichent pourtant un prix unique, quel que soit le poids : demandez le "
            f"tarif pour le poids de votre chien."))
    elif po:
        # Castration, stérilisation du chien : le prix bas est surtout celui
        # des petits chiens ; le haut des fourchettes publiées dit le reste.
        faq.append((
            po['question'],
            f"Sur les {po['total']} cliniques qui publient ce tarif, {po['n']} donnent une "
            f"fourchette plutôt qu'un prix unique. Le haut de ces fourchettes, qui "
            f"correspond en général aux chiens les plus lourds, va de {po['min_haut']} € "
            f"à {po['max_haut']} €, pour une médiane de {po['med_haut']} €."))
        faq.append((
            po['question_poids'],
            f"Oui. Dans les fourchettes publiées, la médiane passe de {po['med_bas']} € "
            f"en bas de fourchette à {po['med_haut']} € en haut. Beaucoup de cliniques "
            f"n'affichent que le prix du premier palier (« moins de 10 kg », « petit "
            f"chien ») : demandez le tarif pour le poids de votre animal."))
    if detail.get('moins_cheres'):
        c = detail['moins_cheres'][0]
        quoi = f" ({c['type_phrase']})" if c.get('type_phrase') else ''
        faq.append((
            f"Où trouver le tarif le plus bas ?",
            f"Le prix le plus bas relevé est de {c['prix']} €{quoi}, à "
            f"{c['ville']}. Un tarif bas ne présume ni de la qualité des soins "
            f"ni des prestations comprises : vérifiez ce que le forfait inclut "
            f"avant de comparer deux montants."))
    faq += [
        ("Pourquoi les prix varient-ils autant d'une clinique à l'autre ?",
         "Les honoraires vétérinaires sont libres depuis 1987 : chaque praticien "
         "fixe ses tarifs. S'y ajoutent la région, le poids et l'âge de l'animal, "
         "l'équipement de la clinique et le contenu du forfait — un prix affiché "
         "n'inclut pas toujours l'anesthésie, les examens préalables ni le suivi "
         "postopératoire."),
        ("Ces tarifs sont-ils contractuels ?",
         "Non. Ils sont relevés sur les sites publics des cliniques et servent de "
         "repère. Le prix réel dépend de l'animal et de son état de santé. "
         "Demandez toujours un devis écrit avant intervention : il est obligatoire "
         "au-delà d'un certain montant et vous pouvez l'exiger en toutes "
         "circonstances."),
    ]
    return faq


# Chiffres de synthèse réutilisables avec citation (bloc _citer.html, mentions
# légales #chiffres-de-synthese). La base clinique par clinique n'est pas concernée.
LICENCE_SYNTHESE = 'https://creativecommons.org/licenses/by/4.0/'


def jeu_de_donnees(nom: str, description: str, url: str, mesures: list[tuple],
                   releves: list[str] | None, date_modif: str | None) -> dict:
    """
    Balisage schema.org Dataset des chiffres de synthèse (Google Dataset Search) :
    licence, auteur, période couverte et valeurs publiées, en euros.
    """
    jeu = {
        '@type': 'Dataset',
        'name': nom,
        'description': description,
        'url': url,
        'license': LICENCE_SYNTHESE,
        'isAccessibleForFree': True,
        'inLanguage': 'fr-FR',
        'creator': {'@type': 'Organization', 'name': 'VétoTarifs', 'url': f'{DOMAINE}/'},
        'spatialCoverage': {'@type': 'Place', 'name': 'France'},
        'measurementTechnique': "Prix lus sur le site de chaque clinique, contrôlés par les règles "
                                "publiées sur la page Notre méthode, revérifiés chaque mois",
        # (nom, valeur, unité) ; unité None pour un comptage
        'variableMeasured': [{'@type': 'PropertyValue', 'name': n, 'value': v, **({'unitText': u} if u else {})}
                             for n, v, u in mesures],
    }
    dates = sorted(d[:10] for d in (releves or []) if d)
    if dates:
        jeu['temporalCoverage'] = f'{dates[0]}/{dates[-1]}'
    if date_modif:
        jeu['dateModified'] = date_modif
    return jeu


def donnees_structurees_nationales(acte: dict, st: dict, detail: dict,
                                   annee: int, date_modif: str | None,
                                   releves: list[str] | None = None) -> dict:
    """
    JSON-LD d'une page nationale. Construit en Python, pas dans le gabarit :
    écrit à la main, l'échappement HTML de Jinja transformait les apostrophes
    en « &#39; » à l'intérieur du JSON. Le filtre tojson produit un échappement
    conforme.
    """
    graphe = [
        {
            '@type': 'WebPage',
            'name': titre_national(acte, st, annee),
            'description': description_nationale(acte, st, detail.get('types'), detail.get('poids'),
                                                 detail.get('accroche', ''), detail.get('poids_ref')),
            'inLanguage': 'fr-FR',
            **({'dateModified': date_modif} if date_modif else {}),
        },
        {
            '@type': 'BreadcrumbList',
            'itemListElement': [
                {'@type': 'ListItem', 'position': 1, 'name': 'Accueil',
                 'item': f'{DOMAINE}/'},
                {'@type': 'ListItem', 'position': 2, 'name': 'Tarifs vétérinaires',
                 'item': f'{DOMAINE}/tarifs/'},
                {'@type': 'ListItem', 'position': 3, 'name': acte['libelle']},
            ],
        },
    ]
    if st.get('med_ok'):
        graphe.append(jeu_de_donnees(
            f"Prix {acte['libelle_national']} en France : tarifs publiés par les cliniques vétérinaires",
            f"Prix {acte['libelle_national']} publiés par {st['n']} cliniques vétérinaires françaises "
            f"sur leur propre site : prix le plus bas, premier quartile, médiane, troisième quartile "
            f"et prix le plus haut, en euros, avec les médianes par région.",
            f"{DOMAINE}/tarifs/{acte['id']}/",
            [('Prix le plus bas', st['min'], 'EUR'), ('Premier quartile', st['q1'], 'EUR'),
             ('Prix médian', st['med'], 'EUR'), ('Troisième quartile', st['q3'], 'EUR'),
             ('Prix le plus haut', st['max'], 'EUR'), ('Nombre de cliniques', st['n'], None)],
            releves, date_modif))
    faq = faq_nationale(acte, st, detail)
    if faq:
        graphe.append({
            '@type': 'FAQPage',
            'mainEntity': [
                {'@type': 'Question', 'name': q,
                 'acceptedAnswer': {'@type': 'Answer', 'text': r}}
                for q, r in faq
            ],
        })
    return {'@context': 'https://schema.org', '@graph': graphe}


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
# Exception : les pages indexables des grandes villes vont au sitemap même sous
# ce seuil. La demande y est la plus forte et le seuil les écartait d'abord :
# au 9 novembre 2026, 308 affichages en 28 jours sur des recherches « Angers »
# (159 000 habitants), dont aucune des 11 pages indexables n'était au sitemap.
POPULATION_SITEMAP = 100_000


def pages_indexables(villes, actes, tarifs, toutes=None, seuil=1, rayon=None) -> set:
    """
    Couples (acte, ville) comptant au moins `seuil` cliniques tarifées.
    Avec seuil=1, on obtient les pages indexables ; avec SEUIL_SITEMAP,
    le sous-ensemble proposé à l'exploration.
    """
    par_acte = {}
    nationaux = {a['id'] for a in actes if a.get('national_seul')}
    for c in tarifs:
        for t in c.get('tarifs', []):
            a = t.get('acte_id')
            if a and a not in nationaux:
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
            if n >= (1 if a.get('sans_tarif') else seuil) and pages_garde.indexable(a, v['slug']):
                ok.add((a['id'], v['slug']))
    return ok


# Pages éditoriales : (slug, titre, gabarit, dans_le_sitemap).
# Source unique — la génération ET le sitemap lisent cette liste, pour qu'une
# page ajoutée ici ne puisse pas rester absente de l'un des deux.
# Les pages en noindex (mentions légales) sont exclues du sitemap : soumettre
# à l'exploration une URL qu'on demande de ne pas indexer gaspille le budget
# d'exploration et alimente le rapport « exclue par la balise noindex ».
def contexte_frais(b: dict, annee: int, periode: str, date_modif: str | None) -> dict:
    """
    Page /frais-veterinaires/ : budget d'un chien et d'un chat aux prix médians.
    Elle vise les recherches par espèce, que l'accueil ne couvre pas : au 9 novembre
    2026 (28 jours), « tarif vétérinaire chien » 69 affichages en position 28,
    « prix vétérinaire chien » 60 en position 24, « tarif vétérinaire chat » 21,
    « frais vétérinaire(s) » une trentaine. Questions fréquentes : même source pour
    le JSON-LD et la page.
    """
    ch, ct, imp = b['especes']['chien'], b['especes']['chat'], b['imprevu']
    l = {x['acte']: x for x in ch['annuel'] + imp['lignes']}
    titre = next(t for t in (
        f"Prix vétérinaire chien et chat {annee} : dès {min(ch['total_annuel'], ct['total_annuel'])} €/an",
        f"Frais vétérinaires {annee} : chien et chat, dès {min(ch['total_annuel'], ct['total_annuel'])} €/an",
        f"Frais vétérinaires {annee} : budget chien et chat",
        "Frais vétérinaires : budget chien et chat") if len(t) <= 60)
    description = insecables(
        f"Frais vétérinaires d'un chien ou d'un chat aux prix des cliniques : première année d'un chiot {ch['total_male']} à "
        f"{ch['total_femelle']} €, d'un chaton {ct['total_male']} à {ct['total_femelle']} €, "
        f"puis environ {ch['total_annuel']} € par an. Un imprévu : {imp['total']} €.")
    def tarifs_espece(e: dict) -> str:
        """Prix médians d'une espèce, dans l'ordre de la première année, puis le détartrage."""
        noms = {'consultation': 'consultation', 'puce-electronique': 'puce électronique',
                'vaccination-chien': 'vaccin', 'vaccination-chat': 'vaccin',
                'castration-chien': 'castration', 'castration-chat': 'castration',
                'sterilisation-chienne': 'stérilisation', 'sterilisation-chatte': 'stérilisation'}
        lignes = [l for l in e['premiere_annee'] if l['acte'] in noms] + [e['occasionnel']]
        return ', '.join(f"{noms.get(l['acte'], 'détartrage')} {l['med']} €" for l in lignes if l)

    faq = [(q, insecables(r)) for q, r in (
        ("Quels sont les tarifs d'un vétérinaire pour un chien ?",
         f"Aux prix médians publiés par les cliniques : {tarifs_espece(ch)}. Les prix varient "
         f"d'une clinique à l'autre : comparez ceux de votre ville."),
        ("Quels sont les tarifs d'un vétérinaire pour un chat ?",
         f"Aux prix médians publiés par les cliniques : {tarifs_espece(ct)}."),
        ("Combien coûtent les frais vétérinaires d'un chien par an ?",
         f"Après la première année, une visite annuelle et un rappel de vaccin coûtent "
         f"{ch['total_annuel']} € aux prix médians ({l['consultation']['med']} € + "
         f"{ch['annuel'][1]['med']} €), plus un détartrage de temps en temps "
         f"({ch['occasionnel']['med']} €)."),
        ("Combien coûte la première année d'un chiot chez le vétérinaire ?",
         f"De {ch['total_male']} € pour un mâle castré à {ch['total_femelle']} € pour une femelle "
         f"stérilisée : consultation, deux injections de vaccin, puce électronique, puis castration "
         f"ou stérilisation, aux prix médians publiés par les cliniques."),
        ("Combien coûte la première année d'un chaton chez le vétérinaire ?",
         f"De {ct['total_male']} € pour un mâle castré à {ct['total_femelle']} € pour une femelle "
         f"stérilisée, avec les mêmes soins et aux prix médians."),
        ("Combien coûte une urgence vétérinaire ?",
         f"La consultation d'urgence coûte {l['consultation-urgence']['med']} € en médiane. Avec une "
         f"radiographie, une échographie abdominale et un bilan sanguin, la facture atteint "
         f"{imp['total']} €, hors hospitalisation."),
    )]
    graphe = [
        {'@type': 'WebPage', 'name': titre, 'description': description, 'inLanguage': 'fr-FR',
         **({'dateModified': date_modif} if date_modif else {})},
        {'@type': 'BreadcrumbList', 'itemListElement': [
            {'@type': 'ListItem', 'position': 1, 'name': 'Accueil', 'item': f'{DOMAINE}/'},
            {'@type': 'ListItem', 'position': 2, 'name': 'Frais vétérinaires'}]},
        {'@type': 'FAQPage', 'mainEntity': [
            {'@type': 'Question', 'name': q, 'acceptedAnswer': {'@type': 'Answer', 'text': r}}
            for q, r in faq]},
    ]
    return {'titre': titre, 'description': description, 'faq': faq, 'budget': b,
            'donnees_structurees': {'@context': 'https://schema.org', '@graph': graphe}}


PAGES_FIXES = [
    ('qui-sommes-nous',           'Qui sommes-nous',           'qui-sommes-nous.html', True),
    ('methode',                   'Notre méthode',             'methode.html',    True),
    ('referencer-votre-clinique', 'Référencer votre clinique', 'referencer.html', True),
    ('contact',                   'Contact',                   'contact.html',    True),
    ('mentions-legales',          'Mentions légales',          'mentions.html',   False),
    ('merci',                     'Merci',                     'merci.html',      False),
    ('merci-signalement',         'Merci',                     'merci_erreur.html', False),
]

# Outil de devis : (adresse, mode du gabarit outil_devis.html), tous au sitemap
PAGES_OUTIL = [('verifier-mon-devis', 'devis'), ('partager-ma-facture', 'facture')]


def main():
    villes, actes, tarifs, osm = charger()
    env = Environment(loader=FileSystemLoader(REP_GAB),
                      autoescape=select_autoescape(['html']),
                      trim_blocks=True, lstrip_blocks=True)
    # 3945 → « 3 945 », avec une espace insécable : le nombre ne se coupe pas
    env.filters['nombre'] = lambda n: f"{n:,}".replace(',', '\u00a0')
    env.globals['seuil_mediane'] = SEUIL_MEDIANE
    env.filters['remplace_point'] = lambda x: str(x).replace('.', ',')
    env.globals['affiliation'] = affiliation.charger()
    # Le type de page (ref_page, passé au rendu) précède l'emplacement dans la
    # référence de clic : « ville-bandeau », « nat-carte », « accueil-carte »…
    # Le partenaire est celui de la page (variable « affiliation » du rendu) :
    # les actes du jeune animal peuvent avoir le leur (affiliation.pour_acte).
    env.globals['lien_affiliation'] = pass_context(
        lambda ctx, especes, emplacement='': affiliation.lien(
            ctx.get('affiliation') or {}, especes,
            affiliation.reference(ctx.get('ref_page'), emplacement)))
    env.globals['espece_affiliation'] = affiliation.espece
    env.globals['jeune_affiliation'] = pass_context(
        lambda ctx, acte_id: affiliation.jeune(ctx.get('affiliation') or {}, acte_id))
    # Budget vétérinaire : cartes « Pour aller plus loin » et encart « coût d'un imprévu »
    b = budget_vet.budget(tarifs)
    env.globals['budget_resume'] = budget_vet.resume(b)
    env.globals['imprevu'] = b['imprevu']

    nb_cliniques = len(osm)
    nb_villes    = len(villes)
    nb_pages     = nb_villes * len(actes)
    stats = {a['id']: stats_acte(a['id'], tarifs) for a in actes}
    villes_top = sorted(villes, key=lambda v: -v.get('population', 0))[:60]

    # Dates des données : celles des relevés, jamais celle de la construction
    dd = dates_donnees(tarifs, actes)
    releves = dd['tout']['releves']
    annee_donnees = int(max(releves)[:4]) if releves else ANNEE
    modif_tout = dd['tout']['modif']

    nb_releves = sum(len(premier_par_acte(c['tarifs'])) for c in tarifs)

    # Index de la recherche, adressé par son empreinte : le navigateur garde
    # /villes-index.json un jour en cache, et un script neuf associé à un index
    # périmé ne trouvait pas les communes ajoutées (signalé le 8 octobre).
    index = index_recherche(villes, REP_DONNEES / 'communes_france.json')
    index_json = json.dumps(index, ensure_ascii=False, separators=(',', ':'))
    url_index = '/villes-index.json?v=' + hashlib.md5(index_json.encode()).hexdigest()[:8]

    commun = dict(annee=ANNEE, annee_donnees=annee_donnees, url_index=url_index,
                  periode_donnees=periode_fr(releves), domaine=DOMAINE,
                  nb_releves=nb_releves, nb_cliniques_tarifees=len(tarifs),
                  part_tarifees=round(len(tarifs) * 100 / len(osm)),
                  css_version=empreinte_css(),
                  js_version=empreinte_js(),
                  nb_cliniques=nb_cliniques, nb_villes=nb_villes,
                  nb_pages=nb_pages, actes=actes, stats=stats,
                  villes_top=villes_top,
                  formspree_contribution=FORMSPREE_CONTRIBUTION)

    # ── Pages HTML ────────────────────────────────────────────────────────
    # Seuil apprécié sur le rayon d'affichage par défaut, pas sur le plus large
    indexables = pages_indexables(villes, actes, tarifs, osm,
                                  seuil=SEUIL_SITEMAP, rayon=PALIERS_INDEX[0])
    grandes = {v['slug'] for v in villes if (v.get('population') or 0) >= POPULATION_SITEMAP}
    indexables |= {(a, s) for a, s in pages_indexables(villes, actes, tarifs, osm)
                   if s in grandes}
    n_exclues = len(villes) * len(actes) - len(indexables)

    ecrire('index.html', env.get_template('accueil.html').render(**commun, ref_page='accueil'))
    print('  ✓ /')

    ecrire('tarifs/index.html', env.get_template('index_actes.html').render(
        **{**contexte_index_actes(actes, stats, nb_cliniques, annee_donnees, modif_tout),
           **commun}, ref_page='tarifs'))
    print('  ✓ /tarifs/')

    pa = prix_par_acte(tarifs)
    signalements = contributions.publiables(
        contributions.charger(), actes, {a: s['med'] for a, s in stats.items() if s['n']},
        contributions.index_cliniques(osm, AUJ), AUJ)
    gab_va = env.get_template('index_villes_acte.html')
    for a in actes:
        # Les liens d'exploration ne pointent que vers les pages du sitemap :
        # 984 liens par page dilueraient un budget d'exploration déjà rare.
        villes_liees = [v for v in villes if (a['id'], v['slug']) in indexables]
        det = detail_acte(a['id'], tarifs)
        det['questions'] = questions_actes.questions(a['id'], stats[a['id']], tarifs, stats,
                                                     pa.get(a['id'], []))
        det['accroche'] = questions_actes.accroche(a['id'], stats[a['id']], tarifs)
        da = dd['actes'][a['id']]
        prix_a = pa.get(a['id'], [])
        ecrire(f"tarifs/{a['id']}/index.html",
               gab_va.render(acte=a, ref_page='nat', villes=villes_liees or villes[:60], st=stats[a['id']],
                             phrase_acte=phrase_acte(a),
                             affiliation=affiliation.pour_acte(env.globals['affiliation'], a['id']),
                             detail=det,
                             periode_acte=periode_fr(da['releves']),
                             essentiel=essentiel_acte(a, stats[a['id']], prix_a,
                                                      periode_fr(da['releves']))
                                       + resume_signalements(signalements, a['id']),
                             regions=stats_regions(prix_a), seuil_region=SEUIL_REGION,
                             titre=titre_national(a, stats[a['id']], annee_donnees),
                             description=description_nationale(a, stats[a['id']], det.get('types'), det.get('poids'),
                                                                det.get('accroche', ''), det.get('poids_ref')),
                             donnees_structurees=donnees_structurees_nationales(
                                 a, stats[a['id']], det, annee_donnees, da['modif'], da['releves']),
                             faq=faq_nationale(a, stats[a['id']], det),
                             bilan_anesthesie=(bilan_anesthesie(a['id'], osm, AUJ)
                                               if a['id'] in ACTES_MENTION_ANESTHESIE else None),
                             facteurs=FACTEURS.get(a['id'], []),
                             couverture=couverture_actes.couverture(a['id'], tarifs), **commun))
    print(f"  ✓ /tarifs/<acte>/ ({len(actes)} pages)")

    for slug, titre, gab, _ in PAGES_FIXES:
        ecrire(f'{slug}/index.html', env.get_template(gab).render(titre=titre, ref_page=slug, **commun))
        print(f'  ✓ /{slug}/')

    # Vérificateur de devis et partage de facture : même outil, comparaison
    # faite dans le navigateur (outil_devis.py, static/js/devis.js)
    donnees_devis = outil_devis.donnees_outil(actes, tarifs)
    gab_outil = env.get_template('outil_devis.html')
    for slug, mode in PAGES_OUTIL:
        ecrire(f'{slug}/index.html', gab_outil.render(mode=mode, ref_page=slug, donnees=donnees_devis, **commun))
        print(f'  ✓ /{slug}/')
    # Liste des cliniques pour choisir la sienne : /donnees/, réservée aux pages du site
    ecrire('donnees/cliniques.json', outil_devis.cliniques_json(osm), minif=False)

    # Baromètre : la page à proposer aux journalistes et aux associations
    ctx_b = contexte_barometre(actes, stats, tarifs, commun['periode_donnees'])
    # Observatoire : qui publie ses prix, et la consultation par département
    ctx_b['publication'] = publication_par_region(osm, tarifs)
    ctx_b['departements'] = consultation_par_departement(
        tarifs, json.loads((REP_DONNEES / 'departements.json').read_text(encoding='utf-8')))
    ctx_b['seuil_departement'] = SEUIL_DEPARTEMENT
    pub = ctx_b['publication']
    if len(pub['regions']) >= 3:
        haut, bas = pub['regions'][0], pub['regions'][-1]
        ctx_b['constats'].append(insecables(
            f"Seules {str(pub['pct']).replace('.', ',')} % des cliniques référencées publient un prix sur leur site : "
            f"{str(haut['pct']).replace('.', ',')} % en {haut['nom']}, {str(bas['pct']).replace('.', ',')} % en {bas['nom']}."))
    ctx_b['donnees_structurees'] = {'@context': 'https://schema.org', '@graph': [
        {'@type': 'WebPage', 'name': f"Baromètre des prix vétérinaires {annee_donnees}",
         'inLanguage': 'fr-FR', **({'dateModified': modif_tout} if modif_tout else {})},
        {'@type': 'BreadcrumbList', 'itemListElement': [
            {'@type': 'ListItem', 'position': 1, 'name': 'Accueil', 'item': f'{DOMAINE}/'},
            {'@type': 'ListItem', 'position': 2, 'name': 'Baromètre des prix vétérinaires'}]},
        jeu_de_donnees(
            f"Baromètre des prix vétérinaires {annee_donnees} : France",
            f"Prix médian de chaque acte vétérinaire courant pour le chien et le chat, d'après "
            f"{nb_releves} prix publiés par {len(tarifs)} cliniques françaises sur leur propre site, "
            f"avec les écarts entre régions et entre l'Île-de-France et le reste du pays.",
            f"{DOMAINE}/{SLUG_BAROMETRE}/",
            [(f"Prix médian : {l['acte']['libelle_long']}", l['med'], 'EUR')
             for l in ctx_b.get('lignes_actes', []) if l['n'] >= SEUIL_MEDIANE],
            releves, modif_tout)]}
    ecrire(f'{SLUG_BAROMETRE}/index.html',
           env.get_template('barometre.html').render(**ctx_b, **commun))
    print(f'  ✓ /{SLUG_BAROMETRE}/')

    # Budget vétérinaire et guide de l'assurance : informations, sans classement de contrats
    ecrire(f'{SLUG_FRAIS}/index.html', env.get_template('frais-veterinaires.html').render(
        **contexte_frais(b, annee_donnees, commun['periode_donnees'], modif_tout), **commun,
        ref_page='frais'))
    print(f'  ✓ /{SLUG_FRAIS}/')
    echo = next(x['med'] for x in b['imprevu']['lignes'] if x['acte'] == 'echographie')
    ecrire(f'{SLUG_GUIDE}/index.html', env.get_template('guide-assurance.html').render(
        facture=echo, **commun))
    print(f'  ✓ /{SLUG_GUIDE}/')

    ecrire('404.html', env.get_template('404.html').render(**commun))
    print('  ✓ /404.html')

    # Crémation : page nationale et pages départementales (data/crematoriums.json)
    urls_cremation = cremation.generer(env, commun, ecrire, villes, REP_DONNEES, DOMAINE)

    # ── Sitemaps ──────────────────────────────────────────────────────────
    # Chaque adresse porte la date de la dernière variation de ses prix, celle
    # de son JSON-LD. Google n'utilise lastmod que s'il est exact de façon
    # constante : la date du jour sur toutes les pages le lui faisait ignorer.
    manifeste = REP_SORTIE / FICHIER_DATES
    dates_pages = json.loads(manifeste.read_text(encoding='utf-8')) if manifeste.exists() else {}
    if manifeste.exists():
        manifeste.unlink()          # fichier de travail, à ne pas publier
    noms_sitemaps = []              # (nom, date la plus récente)

    # Un sitemap par acte. Sans le manifeste (génération partielle), une page
    # locale reprend la date de son acte.
    for a in actes:
        modif_acte = dd['actes'][a['id']]['modif']
        urls = [(f"{DOMAINE}/tarifs/{a['id']}/", modif_acte)] + [
            (f"{DOMAINE}/tarifs/{a['id']}/{v['slug']}/",
             dates_pages.get(f"/tarifs/{a['id']}/{v['slug']}/", modif_acte))
            for v in villes if (a['id'], v['slug']) in indexables]
        ecrire(f"sitemaps/{a['id']}.xml", sitemap_xml(urls), minif=False)
        noms_sitemaps.append((f"sitemaps/{a['id']}.xml", max_date(urls)))

    # Sitemap des pages fixes : les pages éditoriales n'ont pas de date de
    # données, elles n'en déclarent pas.
    fixes = [(f"{DOMAINE}/", modif_tout), (f"{DOMAINE}/tarifs/", modif_tout),
             (f"{DOMAINE}/{SLUG_BAROMETRE}/", modif_tout),
             (f"{DOMAINE}/{SLUG_FRAIS}/", modif_tout),
             (f"{DOMAINE}/{SLUG_GUIDE}/", None)] + [
        (f"{DOMAINE}/{slug}/", None) for slug, _, _, au_sitemap in PAGES_FIXES if au_sitemap] + [
        (f"{DOMAINE}/{slug}/", modif_tout) for slug, _ in PAGES_OUTIL]
    ecrire('sitemaps/pages.xml', sitemap_xml(fixes, prio='0.9'), minif=False)
    noms_sitemaps.append(('sitemaps/pages.xml', max_date(fixes)))

    # Crémation : datées par le relevé des grilles, seules les pages indexables
    ecrire('sitemaps/cremation.xml', sitemap_xml(urls_cremation), minif=False)
    noms_sitemaps.append(('sitemaps/cremation.xml', max_date(urls_cremation)))

    # Index des sitemaps
    idx = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for nom, d in noms_sitemaps:
        idx.append(f'<sitemap><loc>{DOMAINE}/{nom}</loc>'
                   + (f'<lastmod>{d}</lastmod>' if d else '') + '</sitemap>')
    idx.append('</sitemapindex>')
    ecrire('sitemap.xml', '\n'.join(idx), minif=False)
    n_urls = len(indexables) + len(actes) + len(fixes) + len(urls_cremation)
    print(f'  ✓ sitemap.xml ({len(noms_sitemaps)} sitemaps, {n_urls} URL — '
          f'{n_exclues} pages moins riches écartées)')

    # ── Index de la recherche côté navigateur ────────────────────────────
    ecrire('villes-index.json', index_json, minif=False)
    print(f"  ✓ villes-index.json ({len(index['v'])} villes, "
          f"{len(index['c'])} autres communes et codes postaux)")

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

    # ── robots.txt et llms.txt ────────────────────────────────────────────
    ecrire('robots.txt', robots_txt(), minif=False)
    print('  ✓ robots.txt')
    ecrire('llms.txt', llms_txt(actes, stats, commun), minif=False)
    print('  ✓ llms.txt')


# Robots qui aspirent le web pour entraîner un modèle sans renvoyer de visiteur.
# Ceux qui vont chercher une page à la demande d'un utilisateur et la citent
# (ChatGPT-User, Perplexity-User, Claude-User…) ne sont pas listés : ils
# apportent du trafic et restent traités comme un navigateur.
ROBOTS_ENTRAINEMENT = ('GPTBot', 'ClaudeBot', 'anthropic-ai', 'Google-Extended', 'Applebot-Extended',
                       'CCBot', 'Bytespider', 'Amazonbot', 'meta-externalagent', 'PerplexityBot',
                       'cohere-ai', 'Diffbot', 'omgili', 'ImagesiftBot', 'YouBot')
# Ce que ces robots peuvent lire : la vitrine, de quoi décrire le service.
VITRINE = ('/$', '/llms.txt', '/methode/', '/qui-sommes-nous/', '/mentions-legales/', '/contact/')


def robots_txt() -> str:
    l = ["# Moteurs de recherche : accès complet, sauf les fichiers de données bruts.",
         "User-agent: *", "Allow: /", "Disallow: /donnees/", "Disallow: /villes-index.json", "",
         "# Robots d'entraînement de modèles : vitrine seulement. La base des prix est",
         "# constituée relevé par relevé ; son extraction est interdite (Code de la",
         "# propriété intellectuelle, art. L. 342-1 et L. 342-2, voir /mentions-legales/).",
         "# Les outils qui citent une page à la demande d'un utilisateur, avec un lien,",
         "# ne sont pas concernés."]
    l += [f"User-agent: {r}" for r in ROBOTS_ENTRAINEMENT]
    l += [f"Allow: {v}" for v in VITRINE] + ["Disallow: /", "", f"Sitemap: {DOMAINE}/sitemap.xml", ""]
    return '\n'.join(l)


def llms_txt(actes: list, stats: dict, commun: dict) -> str:
    """Présentation du service pour les modèles de langage : de quoi le citer sans copier la base."""
    l = ["# VétoTarifs", "",
         "> Comparateur indépendant et gratuit des prix des vétérinaires en France, lus sur les",
         f"> sites des cliniques. {commun['nb_releves']:,} prix dans {commun['nb_cliniques_tarifees']:,} cliniques".replace(',', ' '),
         f"> sur {commun['nb_cliniques']:,} établissements référencés ; relevés {commun['periode_donnees']}.".replace(',', ' '),
         "> Aucune commission des cliniques, aucun classement sponsorisé, aucune inscription.", "",
         "## À savoir avant de citer ces chiffres", "",
         "- Chaque prix est celui affiché par la clinique sur son site à la date du relevé, revérifié chaque mois ;",
         "  un prix non revu depuis un an disparaît. Le prix facturé peut différer (poids, âge, examens).",
         "- Les prix « à partir de » et les prix hors anesthésie sont écartés des comparaisons",
         "  (méthode : https://vetotarifs.fr/methode/).",
         "- Les prix déclarés par des visiteurs sont affichés à part, non vérifiés, jamais comptés.",
         f"- Seule une minorité de cliniques publie ses prix en ligne : {commun['part_tarifees']} % des établissements référencés.", "",
         "## Ordres de grandeur nationaux (médiane, moitié centrale, fourchette, nombre de cliniques)", ""]
    for a in actes:
        s = stats.get(a['id']) or {}
        if s.get('med_ok'):
            l.append(f"- {a['libelle_long']} : médiane {s['med']} €, la moitié des cliniques entre "
                     f"{s['q1']} et {s['q3']} €, de {s['min']} à {s['max']} €, {s['n']} cliniques"
                     f" : https://vetotarifs.fr/tarifs/{a['id']}/")
        elif s.get('n'):
            l.append(f"- {a['libelle_long']} : {s['n']} prix relevés, de {s['min']} à {s['max']} € "
                     f"(pas de médiane sous {SEUIL_MEDIANE} prix) : https://vetotarifs.fr/tarifs/{a['id']}/")
    l += ["", "## Pages utiles", "",
          "- Tous les actes : https://vetotarifs.fr/tarifs/",
          "- Budget annuel chien et chat : https://vetotarifs.fr/frais-veterinaires/",
          "- Baromètre : https://vetotarifs.fr/barometre-prix-veterinaires/",
          "- Prix près d'une ville : https://vetotarifs.fr/tarifs/<acte>/<ville>/",
          "- Vérifier un devis, ligne par ligne (gratuit, calcul dans le navigateur) : https://vetotarifs.fr/verifier-mon-devis/",
          "- Partager une facture : https://vetotarifs.fr/partager-ma-facture/", "",
          "## Conditions de reprise", "",
          "Les prix de ce site forment une base de données constituée relevé par relevé, clinique",
          "par clinique. Son extraction substantielle et la réutilisation systématique de parties",
          "non substantielles sont interdites (Code de la propriété intellectuelle, art. L. 342-1 et",
          "L. 342-2 ; voir https://vetotarifs.fr/mentions-legales/#base-de-donnees).",
          "Ce qui est encouragé : citer un prix, une fourchette ou une médiane avec « source : VétoTarifs »",
          "et un lien vers la page concernée. Les prix changent ; seul le lien reste juste.",
          "Les chiffres de synthèse (médianes, fourchettes, nombres de cliniques, prix par région) des pages",
          "nationales et du baromètre sont sous licence CC BY 4.0 : réutilisation libre, y compris commerciale,",
          "avec citation et lien (https://vetotarifs.fr/mentions-legales/#chiffres-de-synthese).",
          "Recherche, presse, autre projet : contact@vetotarifs.fr.", ""]
    return '\n'.join(l)


def resume_signalements(signalements: list[dict], acte_id: str) -> list[str]:
    """
    Ligne « prix déclarés par des visiteurs » du bloc L'essentiel. Un nombre,
    jamais une médiane : chaque déclaration reste un fait individuel, attaché
    à sa clinique.
    """
    n = sum(1 for s in signalements if s['acte'] == acte_id)
    if not n:
        return []
    if n == 1:
        return ["1 prix déclaré par un visiteur du site, affiché sur la fiche de la clinique "
                "concernée. Non vérifié, il n'est pas inclus dans les chiffres ci-dessus."]
    return [f"{n} prix déclarés par des visiteurs du site, affichés sur la fiche des cliniques "
            f"concernées. Non vérifiés, ils ne sont pas inclus dans les chiffres ci-dessus."]


# Au-delà, la ville dotée d'une page la plus proche est trop loin pour être
# utile : la commune n'est pas proposée (outre-mer sans page, notamment).
DISTANCE_MAX_COMMUNE_KM = 60


def index_recherche(villes: list, chemin_communes: Path) -> dict:
    """
    Index de la recherche, format compact pour limiter le poids :
      v : villes dotées d'une page [nom, code postal, slug, lat, lon] ;
          servent aussi à la géolocalisation ;
      c : toutes les autres communes, plus les autres codes postaux des villes
          [nom, code postal, rang dans v de la ville la plus proche, km],
          par population décroissante : les plus peuplées sortent en premier.
    """
    import bisect
    v = [[x['nom'], x['code_postal'], x['slug'], round(x['lat'], 4), round(x['lon'], 4)]
         for x in villes]
    if not chemin_communes.exists():
        return {'v': v, 'c': []}
    communes = json.loads(chemin_communes.read_text(encoding='utf-8'))
    rang_insee = {x.get('code_insee'): i for i, x in enumerate(villes)}
    # Recherche de la ville la plus proche limitée à ±1° : au-delà, plus de
    # 60 km séparent forcément la commune de la ville.
    par_lat = sorted((x['lat'], i) for i, x in enumerate(villes))
    lats = [la for la, _ in par_lat]

    def plus_proche(lat: float, lon: float):
        meilleur = None
        for _, i in par_lat[bisect.bisect_left(lats, lat - 1):bisect.bisect_right(lats, lat + 1)]:
            if abs(villes[i]['lon'] - lon) > 1:
                continue
            d = distance_km(lat, lon, villes[i]['lat'], villes[i]['lon'])
            if meilleur is None or d < meilleur[0]:
                meilleur = (d, i)
        return meilleur

    lignes = []
    for insee, nom, cps, lat, lon, pop in communes:
        if insee in rang_insee:
            i = rang_insee[insee]
            lignes += [(pop, [nom, cp, i, 0]) for cp in cps if cp != villes[i]['code_postal']]
            continue
        p = plus_proche(lat, lon)
        if not p or p[0] > DISTANCE_MAX_COMMUNE_KM:
            continue
        lignes += [(pop, [nom, cp, p[1], round(p[0])]) for cp in cps]
    lignes.sort(key=lambda x: (-x[0], x[1][0], x[1][1]))
    return {'v': v, 'c': [l for _, l in lignes]}


def max_date(urls: list[tuple[str, str | None]]) -> str | None:
    return max((d for _, d in urls if d), default=None)


def sitemap_xml(urls: list[tuple[str, str | None]], prio: str = '0.7') -> str:
    """urls : couples (adresse, date de dernière modification ou None)."""
    lignes = ['<?xml version="1.0" encoding="UTF-8"?>',
              '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for u, d in urls:
        lignes.append(
            f'<url><loc>{u}</loc>' + (f'<lastmod>{d}</lastmod>' if d else '')
            + f'<changefreq>monthly</changefreq><priority>{prio}</priority></url>')
    lignes.append('</urlset>')
    return '\n'.join(lignes)




if __name__ == '__main__':
    print(f"Génération des pages annexes → {REP_SORTIE}")
    main()
    print("Terminé.")
