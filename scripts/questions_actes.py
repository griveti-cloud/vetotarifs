"""
questions_actes.py — Questions fréquentes propres à un acte, tirées des tarifs
==============================================================================
Les pages nationales de la consultation, des vaccins et de la puce restaient
en 40e à 70e position sur des recherches précises (Search Console, export du
3 novembre 2026) : « prix consultation vétérinaire chat », « prix vaccin et
puce chat », « prix pucage chien », « rappel vaccin chien prix ». La page de
l'échographie, enrichie de questions chiffrées le 20 octobre, est passée de la
9e à la 7e place.

Chaque réponse vient des tarifs relevés ; rien n'est écrit en dur. Une
question n'est posée que si les données y répondent. Les questions servent à
la fois à la section visible et au balisage FAQPage (pages_annexes.py).
"""
from __future__ import annotations

import re

from regles_tarifs import premier_par_acte
from statistiques import capitale_contre_reste, ecart_fr, insecables

_CHIEN = re.compile(r'\bchiens?\b|\bchiots?\b|\bcanin', re.I)
_CHAT = re.compile(r'\bchats?\b|\bchatons?\b|\bf[ée]lin', re.I)
_EXAMEN = re.compile(r'consultation|examen|bilan|visite', re.I)


def _libelles(acte_id: str, tarifs: list) -> list[str]:
    """Libellé du premier tarif de l'acte, un par clinique."""
    out = []
    for c in tarifs:
        t = premier_par_acte(c.get('tarifs', [])).get(acte_id)
        if t:
            out.append(t.get('libelle_brut', ''))
    return out


def _une_espece(libelles: list[str]) -> int:
    """Libellés qui ne nomment que le chien ou que le chat."""
    return sum(1 for l in libelles if bool(_CHIEN.search(l)) != bool(_CHAT.search(l)))


def _seuls(k: int) -> str:
    """« seuls 3 visent », « un seul vise », « aucun ne vise » une seule espèce."""
    if k == 0:
        return "aucun ne vise une seule espèce"
    if k == 1:
        return "un seul vise une seule espèce"
    return f"seuls {k} visent une seule espèce"


def _pl(n: int, mot: str) -> str:
    return f"{n} {mot}{'s' if n > 1 else ''}"


def questions(acte_id: str, st: dict, tarifs: list, stats: dict,
              prix_acte: list[tuple[str, int]]) -> list[tuple[str, str]]:
    """Questions-réponses à ajouter à la page nationale de l'acte."""
    if not st.get('n'):
        return []
    faq: list[tuple[str, str]] = []
    libs = _libelles(acte_id, tarifs)
    vc, vch = stats.get('vaccination-chat', {}), stats.get('vaccination-chien', {})
    puce = stats.get('puce-electronique', {})

    if acte_id == 'consultation':
        k = _une_espece(libs)
        faq.append((
            "Une consultation coûte-t-elle plus cher pour un chien ou pour un chat ?",
            f"Non. Les cliniques affichent un seul prix de consultation pour le chien et le chat : "
            f"sur {st['n']} tarifs relevés, {_seuls(k)}. "
            f"La médiane est de {st['med']} €, de {st['min']} € à {st['max']} €."))
        cap = capitale_contre_reste(prix_acte)
        if cap:
            faq.append((
                "Une consultation vétérinaire coûte-t-elle plus cher à Paris et en Île-de-France ?",
                f"{'Oui' if cap['ecart_pct'] > 0 else 'Non'} : {cap['idf']} € en médiane en Île-de-France ({_pl(cap['n_idf'], 'clinique')}), "
                f"{ecart_fr(cap['ecart_pct'])} que dans le reste de la France ({cap['reste']} €)."))
        if vc.get('n') and vch.get('n'):
            libs_v = _libelles('vaccination-chat', tarifs) + _libelles('vaccination-chien', tarifs)
            ke = sum(1 for l in libs_v if _EXAMEN.search(l))
            faq.append((
                "Le vaccin est-il compris dans le prix de la consultation ?",
                f"Non : les cliniques publient un tarif distinct pour la vaccination. {ke} des "
                f"{len(libs_v)} tarifs de vaccin relevés s'intitulent « consultation vaccinale » ou "
                f"citent un examen. Médianes : {vc['med']} € pour le chat, "
                f"{vch['med']} € pour le chien, contre {st['med']} € pour une consultation seule."))

    elif acte_id in ('vaccination-chat', 'vaccination-chien'):
        chat = acte_id == 'vaccination-chat'
        ke = sum(1 for l in libs if _EXAMEN.search(l))
        cons = stats.get('consultation', {})
        if cons.get('n'):
            faq.append((
                f"Le prix du vaccin {'du chat' if chat else 'du chien'} comprend-il la consultation ?",
                f"Pas toujours dit : {ke} des {st['n']} tarifs relevés s'intitulent « consultation "
                f"vaccinale » ou citent un examen, les autres ne précisent pas. Une consultation "
                f"seule coûte {cons['med']} € en médiane, le vaccin {st['med']} € : demandez si "
                f"l'examen est compris."))
        if puce.get('n'):
            petit = 'chaton' if chat else 'chiot'
            faq.append((
                f"Combien coûtent le vaccin et la puce d'un {petit} ?",
                f"Comptez environ {st['med'] + puce['med']} € : médiane du vaccin ({st['med']} €) plus "
                f"médiane de la puce électronique ({puce['med']} €), deux actes souvent faits le même "
                f"jour. Ce total additionne deux médianes nationales : demandez le prix groupé à la "
                f"clinique."))

    elif acte_id == 'puce-electronique':
        k = _une_espece(libs)
        faq.append((
            "Le puçage coûte-t-il plus cher pour un chien ou pour un chat ?",
            f"Non. La pose d'une puce électronique (puçage, identification) a le même prix pour le "
            f"chien et le chat : sur {st['n']} tarifs relevés, {_seuls(k)}. "
            f"La médiane est de {st['med']} €, de {st['min']} € à {st['max']} €."))
        if vc.get('n') and vch.get('n'):
            faq.append((
                "Combien coûtent la puce et le premier vaccin ?",
                f"Environ {st['med'] + vc['med']} € pour un chaton et {st['med'] + vch['med']} € pour "
                f"un chiot : médiane de la puce ({st['med']} €) plus celle du vaccin ({vc['med']} € "
                f"pour le chat, {vch['med']} € pour le chien). Ces totaux additionnent deux médianes "
                f"nationales : demandez le prix groupé à la clinique."))

    return [(q, insecables(r)) for q, r in faq]


def accroche(acte_id: str, st: dict, tarifs: list) -> str:
    """Complément de description pour les résultats de recherche, ou chaîne vide."""
    # Seulement si moins d'un tarif sur dix vise une seule espèce
    if acte_id in ('consultation', 'puce-electronique') and st.get('n'):
        libs = _libelles(acte_id, tarifs)
        if libs and _une_espece(libs) * 10 < len(libs):
            return "Même prix pour chien et chat."
    return ''
