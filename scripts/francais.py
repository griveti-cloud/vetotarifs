"""
francais.py — Prépositions devant un nom de commune
===================================================
« à Le Havre », « de Le Mans » ou « près de Orly » ne s'écrivent pas : l'article
se contracte (au Havre, du Mans, aux Lilas, des Abymes) et « de » s'élide
devant une voyelle (d'Orly, d'Yerres). « La » et « L' » restent tels quels
(à La Rochelle, de L'Haÿ-les-Roses).

Le h n'entraîne pas d'élision : la plupart des communes en H se disent avec un
h aspiré (de Hazebrouck, de Hénin-Beaumont), et une élision fautive se remarque
davantage qu'un « de » conservé.
"""
from __future__ import annotations

VOYELLES = 'AEIOUYÂÀÉÈÊËÎÏÔÛÙÜŒ'


def _article(nom: str) -> tuple[str, str]:
    """('le', 'Havre') pour « Le Havre », ('', nom) sans article contractable."""
    for art in ('Les', 'Le'):
        if nom.startswith(art + ' ') or nom.startswith(art + '-'):
            return art.lower(), nom[len(art) + 1:]
    return '', nom


def a_lieu(nom: str) -> str:
    """« à Paris », « au Havre », « aux Lilas »."""
    art, reste = _article(nom)
    return {'le': 'au ', 'les': 'aux '}.get(art, 'à ') + (reste if art else nom)


def de_lieu(nom: str) -> str:
    """« de Paris », « du Havre », « des Abymes », « d'Orly »."""
    art, reste = _article(nom)
    if art:
        return {'le': 'du ', 'les': 'des '}[art] + reste
    if nom[:1].upper() in VOYELLES:
        return "d'" + nom
    return 'de ' + nom


# Genre du premier mot des libellés d'actes. La règle « une devant une
# voyelle » écrivait « le prix d'un castration chien », « d'un consultation »,
# « d'un stérilisation chatte » dans les questions fréquentes.
_FEMININS = {'castration', 'consultation', 'stérilisation', 'puce', 'radiographie',
             'échographie', 'vaccination', 'identification', 'radio', 'ovariectomie'}


def un_une(libelle: str) -> str:
    """Article indéfini du libellé d'un acte : « une castration », « un détartrage »."""
    mot = (libelle or '').split(' ', 1)[0].lower()
    return 'une' if mot in _FEMININS else 'un'
