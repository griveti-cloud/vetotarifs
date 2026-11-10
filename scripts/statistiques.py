"""
statistiques.py — Chiffres des pages nationales et du baromètre des prix
========================================================================
Tout chiffre publié est calculé ici à partir des prix relevés ; aucune phrase
ne contient de valeur écrite à la main. Une statistique n'est publiée que si
elle repose sur au moins SEUIL_REGION prix : une médiane de trois cliniques
ne dit rien d'une région.

Biais à garder en tête, rappelé sur les pages : seules les cliniques qui
publient leurs prix en ligne sont représentées, soit moins d'une sur dix.
"""
from __future__ import annotations

import re

from regions import region
from regles_tarifs import premier_par_acte

SEUIL_REGION = 10
REGION_CAPITALE = 'Île-de-France'


def mediane(v: list[int]) -> int:
    t = sorted(v)
    n = len(t)
    return t[n // 2] if n % 2 else (t[n // 2 - 1] + t[n // 2]) // 2


def quartiles(v: list[int]) -> tuple[int, int]:
    """Premier et troisième quartiles : la moitié des prix se situe entre les deux."""
    t = sorted(v)
    n = len(t)
    return t[max(0, (n + 1) // 4 - 1)], t[min(n - 1, (3 * (n + 1)) // 4 - 1)]


def nombre_fr(x: float) -> str:
    """1.5 → « 1,5 » ; 2.0 → « 2 »."""
    s = f"{x:.1f}".replace('.', ',')
    return s[:-2] if s.endswith(',0') else s


def prix_par_acte(tarifs: list) -> dict[str, list[tuple[str, int]]]:
    """Acte → liste de (région, prix), un prix par clinique."""
    out: dict[str, list[tuple[str, int]]] = {}
    for c in tarifs:
        r = region(c.get('code_postal', ''))
        for a, t in premier_par_acte(c.get('tarifs', [])).items():
            out.setdefault(a, []).append((r, t['prix_bas']))
    return out


def stats_regions(prix: list[tuple[str, int]]) -> list[dict]:
    """Régions comptant au moins SEUIL_REGION prix, de la plus chère à la moins chère."""
    par: dict[str, list[int]] = {}
    for r, p in prix:
        if r:
            par.setdefault(r, []).append(p)
    lignes = [{'nom': r, 'n': len(v), 'med': mediane(v), 'min': min(v), 'max': max(v)}
              for r, v in par.items() if len(v) >= SEUIL_REGION]
    return sorted(lignes, key=lambda x: (-x['med'], x['nom']))


def capitale_contre_reste(prix: list[tuple[str, int]]) -> dict | None:
    """Médianes Île-de-France et reste de la France, si chacune est assez fournie."""
    idf = [p for r, p in prix if r == REGION_CAPITALE]
    reste = [p for r, p in prix if r and r != REGION_CAPITALE]
    if len(idf) < SEUIL_REGION or len(reste) < SEUIL_REGION:
        return None
    m_idf, m_reste = mediane(idf), mediane(reste)
    return {'idf': m_idf, 'n_idf': len(idf), 'reste': m_reste, 'n_reste': len(reste),
            'ecart_pct': round((m_idf - m_reste) * 100 / m_reste)}


def insecables(phrase: str) -> str:
    """« 37 € » et « 14 % » ne doivent pas se couper en fin de ligne."""
    return re.sub(r'(\d) ([€%])', '\\1\u00a0\\2', phrase)


def ecart_fr(pct: int) -> str:
    if pct > 0:
        return f"{pct} % plus cher"
    if pct < 0:
        return f"{-pct} % moins cher"
    return "au même niveau"


def essentiel_acte(acte: dict, st: dict, prix: list[tuple[str, int]],
                   periode: str) -> list[str]:
    """Trois à quatre constats chiffrés en tête de page nationale."""
    if not st.get('n'):
        return []
    valeurs = [p for _, p in prix]
    q1, q3 = quartiles(valeurs)
    points = [
        f"Prix médian : {st['med']} €. La moitié des cliniques demandent entre "
        f"{q1} et {q3} € ; les extrêmes vont de {st['min']} à {st['max']} €.",
        f"Prix publiés par {st['n']} clinique{'s' if st['n'] > 1 else ''} sur "
        f"{'leur' if st['n'] > 1 else 'son'} propre site, relevés {periode}.",
    ]
    regs = stats_regions(prix)
    if len(regs) >= 3:      # « la plus chère » de deux régions ne dit pas grand-chose
        haut, bas = regs[0], regs[-1]
        points.append(
            f"Région la plus chère : {haut['nom']} ({haut['med']} € en médiane) ; "
            f"la moins chère : {bas['nom']} ({bas['med']} €), parmi les "
            f"{len(regs)} régions comptant au moins {SEUIL_REGION} prix relevés.")
    cap = capitale_contre_reste(prix)
    if cap:
        points.append(
            f"Île-de-France : {cap['idf']} € en médiane, {ecart_fr(cap['ecart_pct'])} "
            f"que dans le reste de la France ({cap['reste']} €).")
    return [insecables(x) for x in points]


def contexte_barometre(actes: list, stats: dict, tarifs: list, periode: str) -> dict:
    """Tableaux et constats du baromètre, tous calculés."""
    pa = prix_par_acte(tarifs)
    lignes_actes = []
    for a in actes:
        st = stats[a['id']]
        if not st.get('n'):
            continue
        q1, q3 = quartiles([p for _, p in pa[a['id']]])
        lignes_actes.append({'acte': a, 'n': st['n'], 'med': st['med'], 'q1': q1, 'q3': q3,
                             'min': st['min'], 'max': st['max']})

    regions_consult = stats_regions(pa.get('consultation', []))
    capitale = []
    for a in actes:
        cap = capitale_contre_reste(pa.get(a['id'], []))
        if cap:
            capitale.append({'acte': a, **cap})

    med = {l['acte']['id']: l for l in lignes_actes}
    constats = []
    if 'consultation' in med:
        c = med['consultation']
        constats.append(f"Une consultation coûte {c['med']} € en médiane : la moitié des "
                        f"cliniques facturent entre {c['q1']} et {c['q3']} €.")
    for femelle, male, animal in (('sterilisation-chatte', 'castration-chat', 'chat'),
                                  ('sterilisation-chienne', 'castration-chien', 'chien')):
        if femelle in med and male in med:
            f_, m_ = med[femelle]['med'], med[male]['med']
            constats.append(
                f"Stériliser une {'chatte' if animal == 'chat' else 'chienne'} coûte "
                f"{f_} € en médiane, contre {m_} € pour castrer un {animal} : "
                f"{nombre_fr(f_ / m_)} fois plus.")
    if 'sterilisation-chienne' in med:
        s = med['sterilisation-chienne']
        constats.append(f"Pour une même stérilisation de chienne, les prix relevés vont de "
                        f"{s['min']} à {s['max']} €, soit {nombre_fr(s['max'] / s['min'])} "
                        f"fois plus entre la clinique la moins chère et la plus chère.")
    if len(regions_consult) >= 3:
        h, b = regions_consult[0], regions_consult[-1]
        constats.append(f"Consultation : {h['nom']} affiche la médiane la plus élevée "
                        f"({h['med']} €), {b['nom']} la plus basse ({b['med']} €).")
    cap_c = next((x for x in capitale if x['acte']['id'] == 'consultation'), None)
    if cap_c:
        constats.append(f"En Île-de-France, la consultation coûte {cap_c['idf']} € en "
                        f"médiane, {ecart_fr(cap_c['ecart_pct'])} qu'ailleurs "
                        f"({cap_c['reste']} €).")

    return {'lignes_actes': lignes_actes, 'regions_consult': regions_consult,
            'capitale': capitale, 'constats': [insecables(c) for c in constats],
            'seuil_region': SEUIL_REGION}


# ── Observatoire : qui publie ses prix, et la consultation par département ───

SEUIL_DEPARTEMENT = 5


def publication_par_region(osm: list, tarifs: list) -> dict:
    """
    Part des cliniques qui publient au moins un prix, en France et par région.
    `osm` : toutes les cliniques référencées ; `tarifs` : celles qui ont un prix
    affichable. Une région n'est listée qu'à partir de 30 cliniques référencées.
    """
    cles = {(c.get('lat'), c.get('lon')) for c in tarifs}
    total: dict[str, int] = {}
    avec: dict[str, int] = {}
    for c in osm:
        r = region(c.get('code_postal', ''))
        if not r:
            continue
        total[r] = total.get(r, 0) + 1
        if (c.get('lat'), c.get('lon')) in cles:
            avec[r] = avec.get(r, 0) + 1
    lignes = [{'nom': r, 'total': n, 'avec': avec.get(r, 0), 'pct': round(avec.get(r, 0) * 100 / n, 1)}
              for r, n in total.items() if n >= 30]
    lignes.sort(key=lambda x: (-x['pct'], x['nom']))
    n_tot, n_avec = len(osm), len(tarifs)
    return {'regions': lignes, 'total': n_tot, 'avec': n_avec,
            'pct': round(n_avec * 100 / n_tot, 1) if n_tot else 0}


def consultation_par_departement(tarifs: list, departements: list[dict]) -> list[dict]:
    """Médiane de la consultation par département, dès SEUIL_DEPARTEMENT prix."""
    noms = {d['code']: d['nom'] for d in departements}
    par: dict[str, list[int]] = {}
    for c in tarifs:
        t = premier_par_acte(c.get('tarifs', [])).get('consultation')
        cp = str(c.get('code_postal', ''))
        if not t or len(cp) < 2:
            continue
        code = '2A' if cp.startswith('200') or cp.startswith('201') else ('2B' if cp.startswith('20') else cp[:2])
        if cp.startswith('97') or cp.startswith('98'):
            code = cp[:3]
        par.setdefault(code, []).append(t['prix_bas'])
    lignes = [{'code': k, 'nom': noms.get(k, k), 'n': len(v), 'med': mediane(v), 'min': min(v), 'max': max(v)}
              for k, v in par.items() if len(v) >= SEUIL_DEPARTEMENT]
    return sorted(lignes, key=lambda x: (-x['med'], x['code']))
