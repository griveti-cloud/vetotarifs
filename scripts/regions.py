"""
regions.py — Rattachement d'une clinique à sa région administrative
===================================================================
Le champ « departement » de la base est parfois faux (une clinique d'Écully,
dans le Rhône, y figure dans l'Ain) ; le code postal est fiable. Ses deux
premiers chiffres donnent le département, à de rares exceptions près de
communes desservies par le bureau d'un département voisin.
"""
from __future__ import annotations

REGIONS: dict[str, tuple[str, ...]] = {
    'Auvergne-Rhône-Alpes': ('01', '03', '07', '15', '26', '38', '42', '43', '63', '69', '73', '74'),
    'Bourgogne-Franche-Comté': ('21', '25', '39', '58', '70', '71', '89', '90'),
    'Bretagne': ('22', '29', '35', '56'),
    'Centre-Val de Loire': ('18', '28', '36', '37', '41', '45'),
    'Corse': ('20',),
    'Grand Est': ('08', '10', '51', '52', '54', '55', '57', '67', '68', '88'),
    'Hauts-de-France': ('02', '59', '60', '62', '80'),
    'Île-de-France': ('75', '77', '78', '91', '92', '93', '94', '95'),
    'Normandie': ('14', '27', '50', '61', '76'),
    'Nouvelle-Aquitaine': ('16', '17', '19', '23', '24', '33', '40', '47', '64', '79', '86', '87'),
    'Occitanie': ('09', '11', '12', '30', '31', '32', '34', '46', '48', '65', '66', '81', '82'),
    'Pays de la Loire': ('44', '49', '53', '72', '85'),
    "Provence-Alpes-Côte d'Azur": ('04', '05', '06', '13', '83', '84'),
}
OUTRE_MER = {'971': 'Guadeloupe', '972': 'Martinique', '973': 'Guyane',
             '974': 'La Réunion', '976': 'Mayotte'}

_PAR_DEPT = {d: r for r, depts in REGIONS.items() for d in depts}


def region(code_postal: str) -> str | None:
    """Région d'un code postal français, ou None s'il est inexploitable."""
    cp = (code_postal or '').strip().replace(' ', '')
    if len(cp) != 5 or not cp.isdigit():
        return None
    if cp.startswith('97'):
        return OUTRE_MER.get(cp[:3])
    return _PAR_DEPT.get(cp[:2])


def departement(code_postal: str) -> str | None:
    """
    Département déduit du code postal : « 69004 » → « 69 », « 20137 » → « 2A »,
    « 20200 » → « 2B », « 97400 » → « 974 ». None si le code est invalide.

    Le champ « departement » des fiches venait de la zone de téléchargement
    OpenStreetMap (563 fiches fausses, dont Lyon en « 01 ») ou manquait
    (2 084 fiches Google Places) : audit du 13/12/2026.
    """
    cp = (code_postal or '').strip().replace(' ', '')
    if len(cp) != 5 or not cp.isdigit():
        return None
    if cp.startswith('97') or cp.startswith('98'):
        return cp[:3]
    if cp.startswith('20'):
        return '2A' if cp < '20200' else '2B'
    return cp[:2]
