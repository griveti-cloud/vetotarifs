"""
cremation.py — Pages « crémation d'un animal »
==============================================
Une page nationale (/cremation-animaux/) et une page par département de
métropole (/cremation-animaux/<code>-<nom>/), alimentées par
data/crematoriums.json : crématoriums en activité et grilles de prix publiées
par les crématoriums eux-mêmes, relevées à la main et datées.

Principes, les mêmes que pour les tarifs vétérinaires :
  - aucun prix estimé : un crématorium sans grille publiée apparaît « sans prix
    publié en ligne », jamais avec une fourchette inventée ;
  - chaque prix renvoie à la page où il a été lu, avec sa date de relevé ;
  - une grille non revérifiée depuis JOURS_VALIDITE jours n'est plus affichée,
    comme un prix de clinique (regles_tarifs.py) : verifier_crematoriums.py la
    relit chaque mois et rafraîchit sa date quand tous ses montants y figurent ;
  - une page départementale sans aucun crématorium tarifé dans le rayon est
    en noindex ; seules celles qui en comparent au moins SEUIL_SITEMAP sont
    soumises au sitemap.

Appelé par pages_annexes.py ; ne s'exécute pas seul.
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from datetime import date, timedelta
from pathlib import Path

from francais import de_lieu
from regles_tarifs import JOURS_VALIDITE
from statistiques import insecables

# Distance à vol d'oiseau. Un crématorium dessert couramment plusieurs
# départements ; certains prennent l'animal en charge jusqu'à 300 km.
RAYON_KM = 150
MAX_LISTE = 10
# Même logique que les pages ville × acte : indexable dès un prix proche, mais
# seules les pages qui en comparent au moins deux sollicitent l'exploration.
SEUIL_INDEX = 1
SEUIL_SITEMAP = 2
SLUG_SECTION = 'cremation-animaux'
# L'euthanasie se fait chez son propre vétérinaire ou près de chez soi : rayon
# plus court que pour les crématoriums.
RAYON_EUTHANASIE_KM = 50
MAX_EUTHANASIE = 6

# (clé, intitulé de colonne, intitulé court, explication)
FORMULES = [
    ('collective', 'Collective', 'Coll.',
     "avec d'autres animaux ; les cendres ne sont pas restituées"),
    ('individuelle', 'Individuelle', 'Indiv.',
     "l'animal seul ; ses cendres sont restituées dans une urne"),
    ('recueillement', 'Avec recueillement', 'Recueil.',
     "crémation individuelle précédée d'un moment auprès de l'animal"),
]
MOIS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août',
        'septembre', 'octobre', 'novembre', 'décembre']


def date_fr(iso: str) -> str:
    """'2026-10-21' → '21 octobre 2026' ; '2026' → '2026'."""
    if len(iso) == 4:
        return iso
    a, m, j = iso[:10].split('-')
    return f"{int(j)}{'er' if j == '01' else ''} {MOIS[int(m) - 1]} {a}"


def slug(texte: str) -> str:
    t = unicodedata.normalize('NFKD', texte).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '-', t).strip('-')


def distance_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371.0
    lat1, lon1, lat2, lon2 = map(math.radians, (lat1, lon1, lat2, lon2))
    a = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return r * 2 * math.asin(math.sqrt(a))


def grilles_valides(donnees: dict, aujourd: date) -> dict:
    """
    Retire les grilles non revérifiées depuis plus de JOURS_VALIDITE jours : leurs
    crématoriums apparaissent alors « prix non revérifiés », sans montant.
    """
    limite = (aujourd - timedelta(days=JOURS_VALIDITE)).isoformat()
    perimees = {k for k, g in donnees['grilles'].items() if g['date_releve'] < limite}
    grilles = {k: {**g, 'date_modif': g.get('date_modif') or g['date_releve']}
               for k, g in donnees['grilles'].items() if k not in perimees}
    cremas = [{**c, 'grille': None, 'statut': 'prix_non_verifies'}
              if c.get('grille') in perimees else c for c in donnees['crematoriums']]
    return {**donnees, 'grilles': grilles, 'crematoriums': cremas}


def releves(grilles: list[dict]) -> str:
    """« le 21 octobre 2026 » ou « entre le 2 septembre 2026 et le 21 octobre 2026 »."""
    dates = sorted({g['date_releve'] for g in grilles})
    if not dates:
        return ''
    if len(dates) == 1:
        return f"le {date_fr(dates[0])}"
    return f"entre le {date_fr(dates[0])} et le {date_fr(dates[-1])}"


def euthanasies_valides(rep_donnees: Path, aujourd: date) -> list[dict]:
    """
    Prix d'euthanasie publiés par des cliniques (data/euthanasie.json), relevés à
    la main et revérifiés chaque mois ; retirés au bout de JOURS_VALIDITE jours
    sans confirmation, comme les autres prix du site.
    """
    f = rep_donnees / 'euthanasie.json'
    if not f.exists():
        return []
    limite = (aujourd - timedelta(days=JOURS_VALIDITE)).isoformat()
    return [{**e, 'date_modif': e.get('date_modif') or e['date_releve']}
            for e in json.loads(f.read_text(encoding='utf-8'))['cliniques']
            if e['date_releve'] >= limite]


def euros(v: float) -> str:
    """79.67 → « 79,67 » ; 110.0 → « 110 »."""
    return f"{v:.2f}".replace('.', ',') if v != int(v) else str(int(v))


def montant_euthanasie(p: dict | None) -> str:
    if not p:
        return ''
    if p.get('prix_haut'):
        return f"{euros(p['prix'])} à {euros(p['prix_haut'])}\u00a0€"
    return f"{'dès ' if p.get('a_partir_de') else ''}{euros(p['prix'])}\u00a0€"


def stats_euthanasie(entrees: list[dict], espece: str) -> dict | None:
    """
    Fourchette et médiane en clinique pour une espèce. Une grille partagée par
    plusieurs cliniques d'un même groupe ne compte qu'une fois ; les visites à
    domicile, plus chères par nature, sont mises à part.
    """
    tarifs = list({e['page_source']: e[espece] for e in entrees
                   if e.get(espece) and e.get('lieu', 'clinique') == 'clinique'}.values())
    bas = sorted(p['prix'] for p in tarifs)
    if not bas:
        return None
    hauts = [p.get('prix_haut') or p['prix'] for p in tarifs]
    n = len(bas)
    med = bas[n // 2] if n % 2 else (bas[n // 2 - 1] + bas[n // 2]) / 2
    return {'n': n, 'min': euros(min(bas)), 'max': euros(max(hauts)), 'med': euros(round(med))}


def ligne_euthanasie(e: dict, distance: int | None = None) -> dict:
    return {**e, 'distance': distance,
            'prix_chat': montant_euthanasie(e.get('chat')),
            'prix_chien': montant_euthanasie(e.get('chien'))}


def euthanasie_proches(ref: dict, entrees: list[dict]) -> list[dict]:
    lignes = []
    for e in entrees:
        d = distance_km(ref['lat'], ref['lon'], e['lat'], e['lon'])
        if d <= RAYON_EUTHANASIE_KM:
            lignes.append(ligne_euthanasie(e, round(d)))
    lignes.sort(key=lambda l: l['distance'])
    return lignes[:MAX_EUTHANASIE]


def faq_euthanasie(entrees: list[dict]) -> list[tuple[str, str]]:
    chat, chien = stats_euthanasie(entrees, 'chat'), stats_euthanasie(entrees, 'chien')
    if not (chat or chien):
        return []
    morceaux = []
    if chat:
        morceaux.append(f"de {chat['min']} à {chat['max']} € pour un chat (médiane "
                        f"{chat['med']} €, {chat['n']} tarifs)")
    if chien:
        morceaux.append(f"de {chien['min']} à {chien['max']} € pour un chien (médiane "
                        f"{chien['med']} €, {chien['n']} tarifs)")
    return [("Combien coûte l'euthanasie d'un chien ou d'un chat ?",
             insecables(f"En clinique, les vétérinaires qui publient ce prix affichent "
                        f"{' et '.join(morceaux)}. Le prix d'un chien dépend souvent de son "
                        f"poids. Plusieurs cliniques précisent que la sédation est comprise "
                        f"mais pas la crémation, facturée à part."))]


def charger(rep_donnees: Path, aujourd: date | None = None) -> tuple[dict, list[dict]]:
    donnees = json.loads((rep_donnees / 'crematoriums.json').read_text(encoding='utf-8'))
    donnees = grilles_valides(donnees, aujourd or date.today())
    donnees['euthanasie'] = euthanasies_valides(rep_donnees, aujourd or date.today())
    deps = json.loads((rep_donnees / 'departements.json').read_text(encoding='utf-8'))
    # Métropole seulement : aucun crématorium recensé outre-mer.
    deps = [d for d in deps if not d['code'].startswith('97')]
    for d in deps:
        d['slug'] = f"{d['code'].lower()}-{slug(d['nom'])}"
    return donnees, deps


def prix_formule(grilles: dict, crema: dict, formule: str) -> dict | None:
    g = grilles.get(crema.get('grille') or '')
    return (g or {}).get('formules', {}).get(formule)


def montant(p: dict | None) -> str:
    """Texte d'un prix : « 110 € », « dès 250 € », « 70 à 100 € »."""
    if not p:
        return ''
    if p.get('prix_haut'):
        return f"{p['prix']} à {p['prix_haut']} €"
    return f"{'dès ' if p.get('a_partir_de') else ''}{p['prix']} €"


def fourchette(cremas: list[dict], grilles: dict, formule: str) -> tuple[int, int] | None:
    """Prix le plus bas et le plus haut publiés pour une formule."""
    bas, haut = [], []
    for c in cremas:
        p = prix_formule(grilles, c, formule)
        if p:
            bas.append(p['prix'])
            haut.append(p.get('prix_haut') or p['prix'])
    return (min(bas), max(haut)) if bas else None


def texte_fourchette(f: tuple[int, int] | None) -> str:
    if not f:
        return ''
    return f"{f[0]} €" if f[0] == f[1] else f"{f[0]} à {f[1]} €"


def point_reference(dep: dict, villes: list[dict], communes: list) -> dict:
    """Ville la plus peuplée du département : origine des distances affichées."""
    code = dep['code']
    candidates = [v for v in villes if v.get('lat') and str(v.get('code_insee', '')).startswith(code)]
    if candidates:
        v = max(candidates, key=lambda x: x.get('population', 0))
        return {'nom': v['nom'], 'lat': v['lat'], 'lon': v['lon']}
    c = max((x for x in communes if x[0].startswith(code)), key=lambda x: x[5])
    return {'nom': c[1], 'lat': c[3], 'lon': c[4]}


def lignes_proches(ref: dict, cremas: list[dict], grilles: dict) -> list[dict]:
    lignes = []
    for c in cremas:
        d = distance_km(ref['lat'], ref['lon'], c['lat'], c['lon'])
        if d <= RAYON_KM:
            lignes.append(_ligne(c, grilles, round(d)))
    lignes.sort(key=lambda l: l['distance'])
    return lignes[:MAX_LISTE]


def _ligne(c: dict, grilles: dict, distance: int | None = None) -> dict:
    g = grilles.get(c.get('grille') or '')
    return {
        **c,
        'distance': distance,
        'tarife': bool(g),
        'prix': {f: montant(prix_formule(grilles, c, f)) for f, *_ in FORMULES},
        'source': (g or {}).get('page_source'),
        'date_releve': (g or {}).get('date_releve'),
        'date_tarif': (g or {}).get('date_tarif'),
    }


def _titre(prefixe: str, f: tuple[int, int] | None, suffixe: str = '') -> str:
    """Titre sous 60 caractères, prix en clair : il décide du clic."""
    essais = []
    if f:
        essais += [f"{prefixe} : {texte_fourchette(f)}{suffixe}".replace(' ', ' '),
                   f"{prefixe} : dès {f[0]} €"]
    essais.append(f"{prefixe} : prix des crématoriums")
    essais.append(prefixe)
    return next((e for e in essais if len(e) <= 60), essais[-1])


def titre_departement(dep: dict, ref: dict, indiv: tuple[int, int] | None) -> str:
    """
    Titre d'une page départementale, ville principale comprise : les recherches
    « crématorium animaux Toulouse », « … Lyon », « … Bordeaux » plafonnaient en
    16e à 31e position (Search Console, 3/11/2026). Pas de page par ville : sur
    les 30 plus grandes, 28 sont déjà la ville de référence de leur département
    et les 2 autres (Villeurbanne, Aix-en-Provence) auraient la même liste de
    crématoriums que lui. Ordre : ville et fourchette, puis fourchette seule,
    puis ville et « dès », puis les repli de _titre.
    """
    avec = f"Crémation animale {dep['nom']} ({ref['nom']})" if ref['nom'] != dep['nom'] else None
    sans = f"Crémation animale {dep['nom']}"
    if indiv:
        essais = ([f"{avec} : {texte_fourchette(indiv)}"] if avec else []) + \
                 [f"{sans} : {texte_fourchette(indiv)}"] + \
                 ([f"{avec} : dès {indiv[0]} €"] if avec else [])
        for e in essais:
            # Espace ordinaire dans le titre, comme _titre
            e = e.replace(' ', ' ')
            if len(e) <= 60:
                return e
    return _titre(avec if avec and len(avec) <= 60 else sans, indiv)


def faq_commune(nb_tarifes: int, nb_total: int) -> list[tuple[str, str]]:
    return [
        ("Quelle différence entre crémation collective et individuelle ?",
         "La crémation collective, dite aussi partagée ou plurielle, se fait avec "
         "d'autres animaux : les cendres ne sont pas restituées. La crémation "
         "individuelle restitue les cendres de votre animal seul, dans une urne. "
         "Les formules avec recueillement y ajoutent un moment auprès de l'animal "
         "avant la crémation."),
        ("Peut-on choisir son crématorium soi-même ?",
         "Oui. La clinique vétérinaire travaille en général avec un crématorium "
         "partenaire, mais vous pouvez en choisir un autre et le contacter "
         "directement : selon les crématoriums, l'animal est pris en charge à la "
         "clinique, au crématorium ou à domicile."),
        ("D'où viennent ces prix ?",
         insecables(f"Ils sont publiés par les crématoriums sur leur propre site et "
                    f"relevés à la main par VétoTarifs. Sur {nb_total} crématoriums "
                    f"recensés en activité, {nb_tarifes} affichent au moins un prix ; "
                    f"les autres ne les publient pas en ligne. Des suppléments peuvent "
                    f"s'appliquer pour le transport, l'urne ou un animal lourd.")),
    ]


def _json_ld(titre: str, description: str, fil: list[tuple[str, str | None]],
             faq: list[tuple[str, str]], date_modif: str, domaine: str) -> dict:
    graphe = [
        {'@type': 'WebPage', 'name': titre, 'description': description,
         'inLanguage': 'fr-FR', 'dateModified': date_modif},
        {'@type': 'BreadcrumbList', 'itemListElement': [
            {'@type': 'ListItem', 'position': i + 1, 'name': nom,
             **({'item': f'{domaine}{url}'} if url else {})}
            for i, (nom, url) in enumerate(fil)]},
    ]
    if faq:
        graphe.append({'@type': 'FAQPage', 'mainEntity': [
            {'@type': 'Question', 'name': q,
             'acceptedAnswer': {'@type': 'Answer', 'text': r}} for q, r in faq]})
    return {'@context': 'https://schema.org', '@graph': graphe}


def contexte_departement(dep: dict, ref: dict, donnees: dict, domaine: str) -> dict:
    grilles = donnees['grilles']
    cremas = donnees['crematoriums']
    lignes = lignes_proches(ref, cremas, grilles)
    tarifes = [l for l in lignes if l['tarife']]
    indiv = fourchette(tarifes, grilles, 'individuelle')
    coll = fourchette(tarifes, grilles, 'collective')
    pres = de_lieu(ref['nom'])
    vues = [grilles[k] for k in dict.fromkeys(l['grille'] for l in tarifes)]
    quand = releves(vues) or releves(list(grilles.values()))
    euth = euthanasie_proches(ref, donnees.get('euthanasie', []))
    date_modif = max([g['date_modif'] for g in vues] + [e['date_modif'] for e in euth],
                     default=max(g['date_modif'] for g in grilles.values()))

    titre = titre_departement(dep, ref, indiv)
    if tarifes:
        formules = [f"collective dès {coll[0]} €" if coll else "collective non affichée",
                    f"individuelle {texte_fourchette(indiv)}" if indiv else "individuelle sur devis"]
        # Au-delà d'environ 160 caractères, Google coupe la description.
        description = insecables(
            f"Crématoriums pour animaux près {de_lieu(ref['nom'])} : "
            f"{', '.join(formules)}. Prix publiés par {len(tarifes)} crématorium"
            f"{'s' if len(tarifes) > 1 else ''}, relevés {quand}.")
    else:
        description = (f"Crématoriums pour animaux les plus proches {pres} : aucun ne publie "
                       f"ses prix à moins de {RAYON_KM} km. Formules et conseils pour choisir.")

    # « près de Lyon », « près d'Évry », « près du Mans » : de_lieu gère l'article.
    faq = []
    if tarifes:
        montants = [f"une crémation individuelle de {texte_fourchette(indiv)}" if indiv else '',
                    f"une crémation collective de {texte_fourchette(coll)}" if coll else '']
        sujet = (f"Les {len(tarifes)} crématoriums situés à moins de {RAYON_KM} km {pres} qui "
                 f"publient leurs prix affichent" if len(tarifes) > 1 else
                 f"Le seul crématorium situé à moins de {RAYON_KM} km {pres} qui publie ses "
                 f"prix affiche")
        faq.append((
            f"Combien coûte la crémation d'un chien ou d'un chat près {pres} ?",
            insecables(f"{sujet} {' et '.join(m for m in montants if m)}. Prix relevés sur "
                       f"{'leurs sites' if len(tarifes) > 1 else 'son site'} {quand}.")))
    nb_tarifes = sum(1 for c in cremas if c.get('grille'))
    faq += faq_commune(nb_tarifes, len(cremas))
    faq += faq_euthanasie(donnees.get('euthanasie', []))

    fil = [('Accueil', '/'), ("Crémation d'un animal", f'/{SLUG_SECTION}/'), (dep['nom'], None)]
    return {
        'dep': dep, 'ref': ref, 'lignes': lignes, 'tarifes': tarifes,
        'sans_prix': [l for l in lignes if not l['tarife']],
        'indiv': indiv, 'coll': coll, 'texte_fourchette': texte_fourchette,
        'indexable': len(tarifes) >= SEUIL_INDEX,
        'au_sitemap': len(tarifes) >= SEUIL_SITEMAP,
        'titre': titre, 'description': description, 'faq': faq,
        'formules': FORMULES, 'rayon': RAYON_KM, 'pres': pres,
        'releves': quand, 'date_modif': date_modif, 'date_fr': date_fr,
        'euthanasie': euth, 'rayon_euthanasie': RAYON_EUTHANASIE_KM,
        'releves_euthanasie': releves(euth),
        'url': f"/{SLUG_SECTION}/{dep['slug']}/",
        'donnees_structurees': _json_ld(titre, description, fil, faq, date_modif, domaine),
    }


def contexte_national(donnees: dict, deps_index: list[dict], domaine: str) -> dict:
    grilles = donnees['grilles']
    cremas = donnees['crematoriums']
    tarifes = [c for c in cremas if c.get('grille')]
    indiv = fourchette(tarifes, grilles, 'individuelle')
    coll = fourchette(tarifes, grilles, 'collective')
    quand = releves(list(grilles.values()))
    euth = donnees.get('euthanasie', [])
    date_modif = max([g['date_modif'] for g in grilles.values()] + [e['date_modif'] for e in euth])
    annee = max(g['date_releve'] for g in grilles.values())[:4]

    operateurs = []
    for cle, g in grilles.items():
        sites = [c for c in cremas if c.get('grille') == cle]
        operateurs.append({
            'cle': cle, 'nom': g['operateur'], 'n': len(sites),
            'communes': sorted(c['commune'] for c in sites),
            'prix': {f: montant(g['formules'].get(f)) for f, *_ in FORMULES},
            'source': g['page_source'], 'date_tarif': g.get('date_tarif'),
            'mention': g.get('mention'),
            'precisions': [p['precision'] for p in g['formules'].values() if p.get('precision')],
        })
    operateurs.sort(key=lambda o: (-o['n'], o['nom']))

    titre = _titre("Prix crémation chien et chat", indiv, f" ({annee})")
    description = insecables(
        f"Crémation d'un animal : collective de {texte_fourchette(coll)}, individuelle de "
        f"{texte_fourchette(indiv)}. Prix publiés par {len(tarifes)} crématoriums sur "
        f"{len(cremas)}, relevés {quand}.")
    faq = [(f"Combien coûte la crémation d'un chien ou d'un chat ?",
            insecables(f"D'après les prix publiés par les crématoriums, une crémation "
                       f"collective coûte de {texte_fourchette(coll)} et une crémation "
                       f"individuelle de {texte_fourchette(indiv)} pour un chien ou un chat. "
                       f"Les montants les plus hauts concernent les grands chiens, dans les "
                       f"grilles établies selon le poids."))]
    faq += faq_commune(len(tarifes), len(cremas))
    faq += faq_euthanasie(euth)
    fil = [('Accueil', '/'), ("Crémation d'un animal", None)]
    return {
        'titre': titre, 'description': description, 'faq': faq,
        'operateurs': operateurs, 'formules': FORMULES,
        'indiv': indiv, 'coll': coll, 'texte_fourchette': texte_fourchette,
        'nb_tarifes': len(tarifes), 'nb_total': len(cremas),
        'sans_prix': sorted((c for c in cremas if not c.get('grille')), key=lambda c: c['departement']),
        'departements': deps_index,
        'releves': quand, 'date_modif': date_modif, 'date_fr': date_fr,
        'euthanasie': sorted((ligne_euthanasie(e) for e in euth),
                             key=lambda l: ((l.get('chat') or l.get('chien'))['prix'], l['nom'])),
        'stats_chat': stats_euthanasie(euth, 'chat'), 'stats_chien': stats_euthanasie(euth, 'chien'),
        'releves_euthanasie': releves(euth),
        'donnees_structurees': _json_ld(titre, description, fil, faq, date_modif, domaine),
    }


def generer(env, commun: dict, ecrire, villes: list[dict], rep_donnees: Path,
            domaine: str) -> list[tuple[str, str]]:
    """Écrit les pages ; renvoie les adresses à soumettre au sitemap."""
    donnees, deps = charger(rep_donnees)
    communes = json.loads((rep_donnees / 'communes_france.json').read_text(encoding='utf-8'))
    gab = env.get_template('cremation_departement.html')
    indexables = []
    for dep in deps:
        ref = point_reference(dep, villes, communes)
        ctx = contexte_departement(dep, ref, donnees, domaine)
        ecrire(f"{SLUG_SECTION}/{dep['slug']}/index.html", gab.render(**ctx, **commun))
        if ctx['indexable']:
            indexables.append({**dep, 'indiv': ctx['indiv'], 'n': len(ctx['tarifes']),
                               'au_sitemap': ctx['au_sitemap'], 'date_modif': ctx['date_modif']})
    ctx_n = contexte_national(donnees, indexables, domaine)
    ecrire(f"{SLUG_SECTION}/index.html",
           env.get_template('cremation.html').render(**ctx_n, **commun))
    print(f"  ✓ /{SLUG_SECTION}/ et {len(deps)} pages départementales "
          f"({len(indexables)} indexables, {sum(d['au_sitemap'] for d in indexables)} au sitemap)")
    return ([(f"{domaine}/{SLUG_SECTION}/", ctx_n['date_modif'])]
            + [(f"{domaine}/{SLUG_SECTION}/{d['slug']}/", d['date_modif']) for d in indexables
               if d['au_sitemap']])
