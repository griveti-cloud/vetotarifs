"""
poids_chien.py : prix du chien selon son poids
==============================================
Castration, stérilisation et détartrage du chien sont presque toujours
facturés par tranche de poids (« moins de 10 kg : 250 € ; 10 à 25 kg :
310 € ; plus de 25 kg : 380 € »). Le comparateur ne retenait que le premier
prix de la grille, celui du plus petit chien : la médiane mélangeait donc des
paliers différents et ne disait rien du prix pour un grand chien.

Ce module :
1. lit les tranches de poids sur la page de tarifs d'une clinique
   (`tranches_page`), à la collecte et à l'actualisation mensuelle ;
2. les rattache au prix déjà retenu pour l'acte (`associer`), seulement si la
   première tranche donne ce même prix : sinon la grille lue n'est pas celle
   du prix publié ;
3. calcule, pour quatre poids de référence, le prix de chaque clinique puis la
   médiane et la moitié centrale (`stats_poids`).

Règles de comparaison, pour un poids donné :
- tranches lues : le prix de la tranche qui contient ce poids ;
- prix unique sans mention de poids : il vaut pour tous les poids ;
- prix unique dont le libellé cite une tranche (« chienne < 10 kg ») : il ne
  vaut que pour les poids de cette tranche ;
- fourchette sans tranches (« 250 à 400 € selon le poids ») : en chirurgie,
  le bas vaut pour le petit chien et le haut pour le très grand chien, les
  poids intermédiaires restent inconnus ; pour le détartrage, où l'écart tient
  surtout à l'état des dents, la fourchette est écartée.
Une médiane n'est affichée qu'à partir de SEUIL_MEDIANE prix pour le poids.
"""
from __future__ import annotations

import re
from typing import Optional

from regles_tarifs import SEUIL_MEDIANE, quartiles

ACTES_POIDS = ('castration-chien', 'sterilisation-chienne', 'detartrage-chien')

# Deux poids de référence, choisis hors des seuils usuels des grilles (5, 10,
# 15, 20, 25, 30, 40, 45, 50 kg) pour qu'aucun ne tombe sur une borne. Pas de
# poids intermédiaire : une fourchette publiée ne dit que ses deux extrêmes, et
# un poids moyen calculé sur les seules grilles complètes porterait sur
# d'autres cliniques que les deux extrêmes (lignes non comparables entre elles).
REFERENCES = [
    {'kg': 7,  'libelle': 'Petit chien', 'exemple': 'Jack Russell, Shih Tzu'},
    {'kg': 47, 'libelle': 'Très grand chien', 'exemple': 'Dogue allemand, Montagne des Pyrénées'},
]

# Début d'une section de grille pour chaque acte. La section s'arrête au début
# d'une section d'un autre acte, ou au plus FENETRE caractères plus loin.
_ANCRES = {
    'castration-chien': re.compile(
        r'(?:castration|orchiectomie)[^€\n]{0,40}?\bchiens?\b(?!ne)|\bchiens?\s+m[aâ]les?\b[^€\n]{0,25}?castr', re.I),
    'sterilisation-chienne': re.compile(
        r'(?:st[ée]rilisation|ovariectomie|ovario-?hyst[ée]rectomie|\bovh\b)[^€\n]{0,40}?chiennes?'
        r'|chiennes?\b[^€\n]{0,25}?(?:st[ée]rilisation|ovariectomie)', re.I),
    'detartrage-chien': re.compile(
        r'd[ée]tartrage[^€\n]{0,40}?\bchiens?\b(?!ne)|\bchiens?\b[^€\n]{0,25}?d[ée]tartrage', re.I),
}
# Ce qui ouvre une autre section : une ligne qui commence par un autre acte
_AUTRE_SECTION = re.compile(
    r'\n\s*(?:[-•*·]\s*)?(?:castration|st[ée]rilisation|ovariectomie|ovario|d[ée]tartrage|vaccin|'
    r'consultation|radio|[ée]chograph|euthanas|identification|puce|chatte|chats?\b|lapin|furet|nac\b|'
    r'bilan|hospitalisation|extraction|avulsion|tumeur|fracture|endoscopie|anesth)', re.I)
FENETRE = 400

_N = r'(\d{1,3})'
_KG = r'\s*(?:kg|kilos?)\b'
# Tranches, dans l'ordre où elles sont essayées
_TRANCHES = [
    # « 10 kg < P < 30 kg »
    ('entre', re.compile(_N + _KG.replace(r'\b', '') + r'\s*<\s*p(?:oids)?\s*<\s*' + _N + _KG, re.I)),
    # « 10 à 20 kg », « de 10 kg à 20 kg », « 10-20 kg », « 10/20 kg »
    ('entre', re.compile(r'(?:de\s+|entre\s+)?' + _N + r'(?:' + _KG + r')?\s*(?:à|a|-|/|et)\s*' + _N + _KG, re.I)),
    # « moins de 10 kg », « < 10 kg », « jusqu'à 10 kg », « inférieur à 10 kg »
    ('jusqu', re.compile(r'(?:<|≤|=<|<=|moins\s+de|jusqu.?\s*(?:à|a)|inf[ée]rieure?s?\s+(?:à|a)|'
                         r'max(?:imum)?|en\s+dessous\s+de|-\s*de)\s*' + _N + _KG, re.I)),
    # « plus de 40 kg », « > 40 kg », « au-delà de 40 kg », « supérieur à 40 kg »
    ('plus', re.compile(r'(?:>|≥|>=|plus\s+de|\+\s*de|au.?del[àa]\s+de|au.?dessus\s+de|'
                        r'sup[ée]rieure?s?\s+(?:à|a)|\+)\s*' + _N + _KG, re.I)),
    # « 40 kg et plus », « 40 kg et + », « 40 kg + »
    ('plus', re.compile(_N + _KG + r'\s*(?:et\s+plus|et\s*\+|\+|et\s+au.?del[àa])', re.I)),
]
_PRIX = re.compile(r'(\d{2,4})(?:[,.](\d{1,2}))?\s*(?:€|euros?\b|eur\b|ttc\b)', re.I)
PRIX_MIN, PRIX_MAX = 40, 2500


def _normaliser(texte: str) -> str:
    texte = texte.replace('–', '-').replace('—', '-').replace(' ', ' ').replace(' ', ' ')
    return re.sub(r'[ \t]+', ' ', texte)


def _tranche(segment: str) -> Optional[tuple[int, Optional[int], int]]:
    """Première tranche de poids du segment : (de, à, position de fin)."""
    meilleur = None
    for genre, motif in _TRANCHES:
        m = motif.search(segment)
        if not m or (meilleur and m.start() >= meilleur[3]):
            continue
        if genre == 'entre':
            de, a = int(m.group(1)), int(m.group(2))
            if not de < a:
                continue
            t = (de, a, m.end(), m.start())
        elif genre == 'jusqu':
            t = (0, int(m.group(1)), m.end(), m.start())
        else:
            t = (int(m.group(1)), None, m.end(), m.start())
        meilleur = t
    return meilleur[:3] if meilleur else None


def _valides(tranches: list) -> bool:
    """Au moins deux tranches, croissantes en poids, prix croissants ou égaux."""
    if len(tranches) < 2:
        return False
    for (d1, a1, p1), (d2, a2, p2) in zip(tranches, tranches[1:]):
        if d2 < d1 or (a1 is not None and d2 < a1 - 1) or a1 is None or p2 < p1:
            return False
        if a1 is not None and d2 > a1 + 1:      # trou dans la grille
            return False
    return all(PRIX_MIN <= p <= PRIX_MAX for _, _, p in tranches)


def _lire_section(section: str) -> list:
    """Suite « tranche puis prix » d'une section : [(de, à, prix), …]."""
    out, pos = [], 0
    while pos < len(section):
        t = _tranche(section[pos:])
        if not t:
            break
        de, a, fin = t
        reste = section[pos + fin: pos + fin + 70]
        # Le prix suit la tranche, avant la tranche suivante
        suivante = _tranche(reste)
        borne = suivante[2] - 1 if suivante else len(reste)
        mp = _PRIX.search(reste[:max(borne, 0)] if suivante else reste)
        if not mp:
            pos += fin
            continue
        out.append((de, a, int(mp.group(1))))
        pos += fin + mp.end()
    return out


def _grilles_texte(texte: str, acte_id: str) -> list[list]:
    """
    Grilles par poids lues dans le texte, sous deux formes :
    - une section qui liste les tranches (« Stérilisation chienne : moins de
      10 kg 280 € ; 10 à 20 kg 315 € ; plus de 20 kg 350 € ») ;
    - des lignes successives qui répètent l'acte (« Castration chien < 20 kg
      205 € », puis « Castration chien > 20 kg 225 € »), réunies en une grille.
    """
    ancres = list(_ANCRES[acte_id].finditer(texte))
    grilles, suite, fin_prec = [], [], None
    for i, m in enumerate(ancres):
        fin = m.start() + FENETRE
        if i + 1 < len(ancres):
            fin = min(fin, ancres[i + 1].start())
        autre = _AUTRE_SECTION.search(texte, m.end(), fin)
        fin = autre.start() if autre else fin
        lues = _lire_section(texte[m.end():fin])
        contigue = fin_prec is not None and not texte[fin_prec:m.start()].strip(' \n-•*·:;,.')
        if len(lues) >= 2:
            if _valides(suite):
                grilles.append(suite)
            suite = []
            if _valides(lues):
                grilles.append(lues)
        elif len(lues) == 1:
            if suite and contigue:
                suite.append(lues[0])
            else:
                if _valides(suite):
                    grilles.append(suite)
                suite = [lues[0]]
        fin_prec = fin
    if _valides(suite):
        grilles.append(suite)
    return grilles


def _tableaux(soup) -> dict[str, list[list]]:
    """
    Grilles en colonnes : une ligne d'en-tête de tranches (« < 10 kg | 10-25 kg |
    > 25 kg ») et une ligne par acte avec un prix par colonne.
    """
    out: dict[str, list[list]] = {}
    for table in soup.find_all('table'):
        entetes = None
        for tr in table.find_all('tr'):
            cellules = [_normaliser(c.get_text(' ', strip=True)) for c in tr.find_all(['td', 'th'])]
            tranches = [_tranche(c) for c in cellules[1:]]
            if sum(1 for t in tranches if t) >= 2:
                entetes = tranches
                continue
            if not entetes or not cellules:
                continue
            for acte_id, ancre in _ANCRES.items():
                if not ancre.search(cellules[0]):
                    continue
                lues = []
                for t, c in zip(entetes, cellules[1:]):
                    mp = _PRIX.search(c) or re.fullmatch(r'\s*(\d{2,4})(?:[,.]\d{1,2})?\s*', c)
                    if t and mp:
                        lues.append((t[0], t[1], int(mp.group(1))))
                if _valides(lues):
                    out.setdefault(acte_id, []).append(lues)
    return out


def tranches_page(soup) -> dict[str, list[list]]:
    """
    Toutes les grilles par poids lisibles sur la page, par acte, dans l'ordre
    de la page : {acte_id: [[(de, à, prix), …], …]}.
    """
    resultat = _tableaux(soup)
    texte = _normaliser(soup.get_text('\n'))
    for acte_id in ACTES_POIDS:
        for lues in _grilles_texte(texte, acte_id):
            if lues not in resultat.get(acte_id, []):
                resultat.setdefault(acte_id, []).append(lues)
    return resultat


def associer(tarifs: list[dict], soup) -> list[dict]:
    """
    Ajoute 'tranches' au prix retenu pour chaque acte du chien quand la page
    donne une grille par poids dont la première tranche est ce même prix.
    """
    grilles = tranches_page(soup)
    for t in tarifs:
        g = grilles.get(t.get('acte_id'))
        if not g:
            continue
        for lues in g:
            if lues[0][2] == t.get('prix_bas'):
                t['tranches'] = [list(x) for x in lues]
                break
    return tarifs


# ── Statistiques ──────────────────────────────────────────────────────────────

_TRANCHE_LIBELLE = re.compile(r'\d\s*(?:kg|kilo)', re.I)
_SELON = re.compile(r'selon|suivant|en fonction|à partir|a partir|dès|des\s+\d', re.I)


# Actes dont la fourchette publiée suit le poids : bas pour le plus petit
# chien, haut pour le plus grand
FOURCHETTE_AU_POIDS = ('castration-chien', 'sterilisation-chienne')


def prix_pour_poids(t: dict, kg: int) -> Optional[int]:
    """Prix d'une clinique pour un chien de `kg` kilos, ou None si inconnu."""
    tr = t.get('tranches')
    if tr:
        for de, a, p in tr:
            if de < kg and (a is None or kg <= a):
                return p
        return None
    lib = t.get('libelle_brut', '')
    if t.get('prix_haut'):
        if t.get('acte_id') in FOURCHETTE_AU_POIDS:
            if kg == REFERENCES[0]['kg']:
                return t['prix_bas']
            if kg == REFERENCES[-1]['kg']:
                return t['prix_haut']
        return None                       # poids intermédiaire : inconnu
    if _SELON.search(lib):
        return None                       # « selon le poids » sans grille lue
    if _TRANCHE_LIBELLE.search(lib):
        tranche = _tranche(_normaliser(lib))
        if not tranche:
            return None
        de, a, _ = tranche
        return t['prix_bas'] if de < kg and (a is None or kg <= a) else None
    return t['prix_bas']                  # prix unique, sans mention de poids


def stats_poids(acte_id: str, tarifs: list) -> Optional[dict]:
    """
    Prix d'un petit et d'un très grand chien (médiane et moitié centrale), sur
    les mêmes cliniques, et écart médian entre les deux pour une même clinique.
    Chirurgies seulement (FOURCHETTE_AU_POIDS) ; None sous SEUIL_MEDIANE cliniques.
    """
    if acte_id not in FOURCHETTE_AU_POIDS:
        return None
    from regles_tarifs import premier_par_acte
    paires, avec_grille, fourchettes, uniques = [], 0, 0, 0
    for c in tarifs:
        t = premier_par_acte(c.get('tarifs', [])).get(acte_id)
        if not t:
            continue
        bas, haut = (prix_pour_poids(t, r['kg']) for r in REFERENCES)
        if bas and haut:
            paires.append((bas, haut))
            avec_grille += bool(t.get('tranches'))
            fourchettes += bool(t.get('prix_haut') and not t.get('tranches'))
            uniques += bas == haut
    n = len(paires)
    if n < SEUIL_MEDIANE:
        return None

    def resume(valeurs: list) -> dict:
        v = sorted(valeurs)
        med = v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) // 2
        q1, q3 = quartiles(v)
        return {'med': med, 'q1': q1, 'q3': q3, 'min': v[0], 'max': v[-1]}

    lignes = [{**r, **resume([p[i] for p in paires])} for i, r in enumerate(REFERENCES)]
    ecarts = sorted(h - b for b, h in paires)
    return {'lignes': lignes, 'n': n, 'avec_grille': avec_grille, 'fourchettes': fourchettes,
            'uniques': uniques, 'ecart_med': resume(ecarts)['med'],
            'part_prix_unique': round(100 * uniques / n)}


def resume_tranches(t: dict) -> str:
    """« jusqu'à 10 kg : 250 € · 10 à 25 kg : 310 € · plus de 25 kg : 380 € »"""
    morceaux = []
    for de, a, p in t.get('tranches') or []:
        if a is None:
            morceaux.append(f"plus de {de} kg : {p} €")
        elif de == 0:
            morceaux.append(f"jusqu'à {a} kg : {p} €")
        else:
            morceaux.append(f"{de} à {a} kg : {p} €")
    return ' · '.join(morceaux)
