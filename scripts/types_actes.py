"""
types_actes.py — Prix par type d'examen, à partir du libellé publié
===================================================================
« Échographie » recouvre des examens très différents : une échographie
cardiaque coûte environ deux fois une abdominale, une échographie ciblée sur
un organe deux fois moins. Le libellé relevé sur le site de chaque clinique
(« Échographie abdominale », « Échographie de gestation »…) permet de les
distinguer.

Règles dans data/types_actes.json, par acte : chaque type a un motif et, au
besoin, des exclusions (un libellé « abdominale et cardiaque » ne compte dans
aucun des deux). Le premier type qui correspond l'emporte. Un libellé
imprécis (« Échographie ») reste non classé : il compte dans les chiffres
nationaux de l'acte, jamais dans un type.

Un type n'est publié qu'à partir de SEUIL_TYPE tarifs, nombre affiché.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

from statistiques import mediane

FICHIER = Path(__file__).parent.parent / 'data' / 'types_actes.json'
SEUIL_TYPE = 5
TYPES = json.loads(FICHIER.read_text(encoding='utf-8')) if FICHIER.exists() else {}
_ESPECES = re.compile(r'chien|chat|canin|f[ée]lin', re.I)


def type_tarif(acte_id: str, libelle: str) -> dict | None:
    """Type d'examen désigné par le libellé publié, ou None."""
    # Forme composée : un « é » saisi en deux caractères échappait aux motifs
    l = unicodedata.normalize('NFC', libelle or '').lower()
    for t in TYPES.get(acte_id, {}).get('types', []):
        if re.search(t['motif'], l) and not (t.get('exclure') and re.search(t['exclure'], l)):
            return t
    return None


def prix_par_type(acte_id: str, tarifs: list) -> dict | None:
    """
    Médiane et écart par type, sur les tarifs publiables (un par clinique).
    None si l'acte n'a pas de types ou si moins de deux types atteignent le seuil.
    """
    if acte_id not in TYPES:
        return None
    from regles_tarifs import premier_par_acte
    groupes: dict[str, list[int]] = {}
    total = non_classes = especes = 0
    for c in tarifs:
        t = premier_par_acte(c.get('tarifs', [])).get(acte_id)
        if not t:
            continue
        total += 1
        lib = t.get('libelle_brut', '')
        especes += bool(_ESPECES.search(lib))
        ty = type_tarif(acte_id, lib)
        if ty:
            groupes.setdefault(ty['id'], []).append(t['prix_bas'])
        else:
            non_classes += 1
    ordre = [t['id'] for t in TYPES[acte_id]['types']]
    types = []
    for t in TYPES[acte_id]['types']:
        p = groupes.get(t['id'], [])
        if len(p) >= SEUIL_TYPE:
            types.append({**{k: t[k] for k in ('id', 'nom', 'court', 'question', 'phrase')},
                          'n': len(p), 'min': min(p), 'max': max(p), 'med': mediane(p)})
    if len(types) < 2:
        return None
    # Les plus fournis d'abord ; à égalité, l'ordre du fichier
    types.sort(key=lambda x: (-x['n'], ordre.index(x['id'])))
    return {
        'titre': TYPES[acte_id]['titre'],
        'question_espece': TYPES[acte_id].get('question_espece'),
        'types': types,
        'principaux': types[:2],
        'total': total,
        'non_classes': non_classes,
        'especes_citees': especes,
        'seuil': SEUIL_TYPE,
    }


# Castration et stérilisation du chien : le prix dépend du poids, mais la
# plupart des cliniques ne publient que le premier palier (« < 10 kg »,
# « petit chien ») ou une fourchette « selon le poids ». Le prix bas, seul
# retenu pour les chiffres nationaux, est donc surtout celui des petits chiens.
# Les fourchettes publiées donnent l'autre bout : le haut correspond en général
# aux chiens les plus lourds.
POIDS = {
    'castration-chien': {
        'question': "Combien coûte la castration d'un grand chien ?",
        'question_poids': "Le prix de la castration dépend-il du poids du chien ?",
        'acte': "la castration",
    },
    'sterilisation-chienne': {
        'question': "Combien coûte la stérilisation d'une grande chienne ?",
        'question_poids': "Le prix de la stérilisation dépend-il du poids de la chienne ?",
        'acte': "la stérilisation",
    },
}
SEUIL_POIDS = 10
_POIDS = re.compile(r'poids|gabarit|\bkg\b|\d\s*kg|petit|grand|taille', re.I)


def prix_selon_poids(acte_id: str, tarifs: list) -> dict | None:
    """
    Médianes du bas et du haut des fourchettes publiées (un tarif par clinique,
    le premier de l'acte), et nombre de libellés qui citent le poids. None hors
    POIDS ou sous SEUIL_POIDS fourchettes.
    """
    if acte_id not in POIDS:
        return None
    from regles_tarifs import premier_par_acte
    bas, haut, total, cites = [], [], 0, 0
    for c in tarifs:
        t = premier_par_acte(c.get('tarifs', [])).get(acte_id)
        if not t:
            continue
        total += 1
        cites += bool(_POIDS.search(t.get('libelle_brut', '')))
        if t.get('prix_haut') and t['prix_haut'] > t['prix_bas']:
            bas.append(t['prix_bas'])
            haut.append(t['prix_haut'])
    if len(haut) < SEUIL_POIDS:
        return None
    return {**POIDS[acte_id], 'n': len(haut), 'total': total, 'poids_cite': cites,
            'med_bas': mediane(bas), 'med_haut': mediane(haut),
            'min_haut': min(haut), 'max_haut': max(haut), 'min_bas': min(bas), 'max_bas': max(bas)}
