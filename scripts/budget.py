"""
budget.py — Ce que coûtent les soins d'un chien ou d'un chat, d'après les prix relevés
=====================================================================================
Page /frais-veterinaires/ et encart « Le coût d'un imprévu » des pages locales.

Tous les montants sont des médianes nationales des prix publiés par les
cliniques, calculées comme sur les pages nationales (un prix par clinique et
par acte). Rien n'est estimé : un acte sans prix relevé ne figure pas au budget.
Seule hypothèse, écrite sur la page : deux injections de vaccin la première
année (le protocole exact dépend du vétérinaire).
"""
from __future__ import annotations

from regles_tarifs import premier_par_acte
from statistiques import mediane, quartiles
from types_actes import type_tarif

# (acte, quantité, libellé) ; « ou » : stérilisation de la femelle ou castration du mâle
PREMIERE_ANNEE = {
    'chien': [('consultation', 1, 'Consultation de bilan'),
              ('vaccination-chien', 2, 'Vaccination, deux injections'),
              ('puce-electronique', 1, 'Identification par puce'),
              ('sterilisation-chienne', 1, 'Stérilisation (femelle)'),
              ('castration-chien', 1, 'ou castration (mâle)')],
    'chat': [('consultation', 1, 'Consultation de bilan'),
             ('vaccination-chat', 2, 'Vaccination, deux injections'),
             ('puce-electronique', 1, 'Identification par puce'),
             ('sterilisation-chatte', 1, 'Stérilisation (femelle)'),
             ('castration-chat', 1, 'ou castration (mâle)')],
}
ANNUEL = {
    'chien': [('consultation', 1, 'Visite annuelle'), ('vaccination-chien', 1, 'Rappel de vaccin')],
    'chat': [('consultation', 1, 'Visite annuelle'), ('vaccination-chat', 1, 'Rappel de vaccin')],
}
OCCASIONNEL = {'chien': ('detartrage-chien', 'Détartrage, selon l\'état des dents'),
               'chat': ('detartrage-chat', 'Détartrage, selon l\'état des dents')}
IMPREVU = [('consultation-urgence', "Consultation d'urgence"),
           ('radio-veterinaire', 'Radiographie'),
           ('echographie', 'Échographie abdominale'),
           ('bilan-sanguin', 'Bilan sanguin')]


def prix_nationaux(tarifs: list) -> dict[str, list[int]]:
    """Acte → prix publiés, un par clinique (même règle que les pages nationales)."""
    out: dict[str, list[int]] = {}
    for c in tarifs:
        for a, t in premier_par_acte(c.get('tarifs', [])).items():
            out.setdefault(a, []).append(t['prix_bas'])
    return out


def _ligne(acte: str, qte: int, libelle: str, prix: dict) -> dict | None:
    p = prix.get(acte)
    if not p:
        return None
    q1, q3 = quartiles(p)
    med = mediane(p)
    return {'acte': acte, 'libelle': libelle, 'qte': qte, 'med': med, 'q1': q1, 'q3': q3,
            'n': len(p), 'total': qte * med}


def cout_imprevu(tarifs: list, prix: dict | None = None) -> dict | None:
    """Urgence, radiographie, échographie abdominale et bilan sanguin : médianes et total."""
    prix = dict(prix or prix_nationaux(tarifs))
    # L'échographie d'un imprévu est abdominale : on ne garde que ce type
    prix['echographie'] = [t['prix_bas'] for c in tarifs
                           for a, t in premier_par_acte(c.get('tarifs', [])).items()
                           if a == 'echographie'
                           and (type_tarif(a, t.get('libelle_brut', '')) or {}).get('id') == 'abdominale']
    lignes = [_ligne(a, 1, lib, prix) for a, lib in IMPREVU]
    if any(l is None for l in lignes):
        return None
    return {'lignes': lignes, 'total': sum(l['total'] for l in lignes)}


def budget(tarifs: list) -> dict:
    """Budget par espèce : première année (femelle, mâle), années suivantes, imprévu."""
    prix = prix_nationaux(tarifs)
    out = {'imprevu': cout_imprevu(tarifs, prix), 'especes': {}}
    for esp in ('chien', 'chat'):
        pa = [_ligne(a, q, lib, prix) for a, q, lib in PREMIERE_ANNEE[esp]]
        an = [_ligne(a, q, lib, prix) for a, q, lib in ANNUEL[esp]]
        if any(l is None for l in pa + an):
            continue
        commun = [l for l in pa if l['acte'] not in (PREMIERE_ANNEE[esp][3][0], PREMIERE_ANNEE[esp][4][0])]
        base = sum(l['total'] for l in commun)
        femelle, male = pa[3], pa[4]
        occ = _ligne(OCCASIONNEL[esp][0], 1, OCCASIONNEL[esp][1], prix)
        out['especes'][esp] = {
            'premiere_annee': pa,
            'total_femelle': base + femelle['total'],
            'total_male': base + male['total'],
            'calcul_femelle': ' + '.join(f"{l['qte']} × {l['med']}" if l['qte'] > 1 else str(l['med'])
                                         for l in commun + [femelle]),
            'calcul_male': ' + '.join(f"{l['qte']} × {l['med']}" if l['qte'] > 1 else str(l['med'])
                                      for l in commun + [male]),
            'annuel': an,
            'total_annuel': sum(l['total'] for l in an),
            'occasionnel': occ,
        }
    return out


def resume(b: dict) -> dict | None:
    """Chiffres des cartes de renvoi vers la page budget."""
    ch, ct = b['especes'].get('chien'), b['especes'].get('chat')
    if not (ch and ct and b.get('imprevu')):
        return None
    return {'chiot': (ch['total_male'], ch['total_femelle']),
            'chaton': (ct['total_male'], ct['total_femelle']),
            'annuel': min(ch['total_annuel'], ct['total_annuel']),
            'imprevu': b['imprevu']['total']}
