"""
erreurs.py — Prix signalés comme erronés (lien « Prix erroné ? » des fiches)
============================================================================
Circuit :
  1. functions/api/erreur.js enregistre le signalement (Workers KV, « e: ») ;
  2. chaque jour, .github/workflows/signalements.yml le lit par /api/signalements
     et scripts/importer_contributions.py l'ajoute à data/erreurs_signalees.json,
     statut « en_attente » : le prix visé est aussitôt masqué partout
     (regles_tarifs.masque) ;
  3. motif « le prix a changé » : la page de tarifs de la clinique est relue
     tout de suite (actualiser_tarifs.reverifier). Prix vu à l'identique :
     « confirme », il revient. Prix changé : « corrige », le nouveau s'affiche.
     Page illisible ou prix absent : le signalement reste « en_attente ».
  4. autres motifs (autre soin, clinique fermée, autre) : le prix reste masqué
     jusqu'à une décision à la main (voir plus bas).

Le masque porte sur le montant signalé : si la clinique change son prix, le
signalement ne vise plus rien et passe à « corrige » à l'import suivant.

Garde-fou : plus de SEUIL_AVALANCHE nouveaux signalements en un import
trahissent un abus (un concurrent qui voudrait vider la carte) ; rien n'est
alors importé, l'import échoue et un ticket prévient le propriétaire.

Décision à la main :
    python3 scripts/erreurs.py                         # liste et état
    python3 scripts/erreurs.py ID confirme             # prix juste : il revient
    python3 scripts/erreurs.py ID retire               # prix faux : masqué tant qu'il est identique
    python3 scripts/erreurs.py ID ecarte               # signalement abusif ou sans objet
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from regles_tarifs import FICHIER_ERREURS, STATUTS_MASQUES, cle_fiche, tarif_valide  # noqa: E402

MOTIFS = {'prix-change': 'le prix a changé', 'autre-soin': 'ce prix concerne un autre soin',
          'fermee': 'la clinique a fermé ou déménagé', 'autre': 'autre'}
STATUTS = {'en_attente': 'prix masqué, en attente', 'confirme': 'prix confirmé, affiché',
           'corrige': 'prix changé depuis', 'retire': 'prix faux, masqué',
           'ecarte': 'signalement écarté'}
DECISIONS_MANUELLES = ('confirme', 'retire', 'ecarte')
SEUIL_AVALANCHE = 15
FICHIER = Path(os.environ.get('VETO_ERREURS', FICHIER_ERREURS))


def charger(chemin: Path = FICHIER) -> list[dict]:
    if not chemin.exists():
        return []
    return json.loads(chemin.read_text(encoding='utf-8'))


def ecrire(erreurs: list[dict], chemin: Path = FICHIER) -> None:
    """Un signalement par ligne : les différences quotidiennes restent lisibles."""
    erreurs = sorted(erreurs, key=lambda e: (e['date'], e['id']))
    chemin.write_text('[\n' + ',\n'.join(json.dumps(e, ensure_ascii=False) for e in erreurs)
                      + '\n]\n', encoding='utf-8')


def normaliser(s: dict) -> dict | None:
    """Un signalement reçu (métadonnées KV) au format du fichier, ou None s'il est inutilisable."""
    if s.get('essai'):
        return None                              # essai du circuit, jamais appliqué
    try:
        prix = int(s['prix'])
    except (KeyError, TypeError, ValueError):
        return None
    if not s.get('id') or s.get('motif') not in MOTIFS or not s.get('clinique') or not s.get('acte'):
        return None
    e = {'id': str(s['id'])[:40], 'date': str(s.get('date', ''))[:10], 'acte': str(s['acte']),
         'clinique': str(s['clinique']), 'prix': prix, 'motif': s['motif'], 'statut': 'en_attente'}
    if len(e['date']) != 10:
        return None
    if s.get('prix_correct'):
        try:
            e['prix_correct'] = int(s['prix_correct'])
        except (TypeError, ValueError):
            pass
    if s.get('page'):
        e['page'] = str(s['page'])[:120]
    return e


def nouveaux(recus: list[dict], existants: list[dict]) -> list[dict]:
    """Signalements reçus absents du fichier (l'identifiant fait foi)."""
    connus = {e['id'] for e in existants}
    out = []
    for s in recus:
        e = normaliser(s)
        if e and e['id'] not in connus:
            out.append(e)
            connus.add(e['id'])
    return out


def prix_actuels(cliniques: list[dict], aujourd: date) -> dict[tuple[str, str], set[int]]:
    """(clé de fiche, acte) → montants encore publiés par la clinique, masques ignorés."""
    out: dict[tuple[str, str], set[int]] = {}
    for c in cliniques:
        for t in c.get('tarifs', []):
            if t.get('acte_id') and tarif_valide(t, aujourd):
                out.setdefault((cle_fiche(c), t['acte_id']), set()).add(t['prix_bas'])
    return out


def clore_obsoletes(erreurs: list[dict], cliniques: list[dict], aujourd: date) -> int:
    """
    Un signalement en attente dont le montant visé ne figure plus parmi les prix
    de la clinique (relevé mensuel, prix trop ancien) ne vise plus rien : « corrige ».
    """
    actuels = prix_actuels(cliniques, aujourd)
    n = 0
    for e in erreurs:
        if e['statut'] == 'en_attente' and e['prix'] not in actuels.get((e['clinique'], e['acte']), set()):
            e.update(statut='corrige', resolu=aujourd.isoformat(), par='import')
            n += 1
    return n


def a_relire(erreurs: list[dict]) -> set[str]:
    """Fiches dont la page de tarifs doit être relue : motif « le prix a changé », en attente."""
    return {e['clinique'] for e in erreurs if e['statut'] == 'en_attente' and e['motif'] == 'prix-change'}


def appliquer_relecture(erreurs: list[dict], resultats: dict[str, dict], aujourd: date) -> int:
    """
    Résultats d'actualiser_tarifs.reverifier, par clé de fiche : {'lue': bool,
    'evenements': [...]}. Prix confirmé → « confirme » ; prix modifié → « corrige » ;
    sinon le signalement reste en attente (prix masqué).
    """
    n = 0
    for e in erreurs:
        r = resultats.get(e['clinique'])
        if e['statut'] != 'en_attente' or e['motif'] != 'prix-change' or not r or not r.get('lue'):
            continue
        ev = next((x for x in r.get('evenements', []) if x.get('acte') == e['acte']), None)
        if ev and ev['type'] == 'confirmé' and ev.get('prix') == e['prix']:
            e.update(statut='confirme', resolu=aujourd.isoformat(), par='site')
            n += 1
        elif ev and ev['type'] == 'modifié' and ev.get('ancien') == e['prix']:
            e.update(statut='corrige', resolu=aujourd.isoformat(), par='site', nouveau=ev['nouveau'])
            n += 1
    return n


def decider(erreurs: list[dict], ident: str, statut: str, aujourd: date) -> dict:
    """Décision à la main sur un signalement."""
    if statut not in DECISIONS_MANUELLES:
        raise ValueError(f"statut inconnu : {statut} (attendu : {', '.join(DECISIONS_MANUELLES)})")
    e = next((e for e in erreurs if e['id'] == ident), None)
    if e is None:
        raise KeyError(f"signalement introuvable : {ident}")
    e.update(statut=statut, resolu=aujourd.isoformat(), par='main')
    return e


def etat(erreurs: list[dict], cliniques: list[dict]) -> list[str]:
    """Une ligne lisible par signalement, les plus récents d'abord."""
    noms = {cle_fiche(c): f"{c.get('nom', '?')} ({c.get('ville', '')})" for c in cliniques}
    lignes = []
    for e in sorted(erreurs, key=lambda e: e['date'], reverse=True):
        lignes.append(f"  {e['id']:20s} | {e['acte']:22s} | {e['prix']:>5} € | "
                      f"{noms.get(e['clinique'], e['clinique'])[:40]:40s} | {MOTIFS[e['motif']]:30s} | "
                      f"{STATUTS.get(e['statut'], e['statut'])}")
    return lignes


def main(argv: list[str]) -> int:
    erreurs = charger()
    cliniques = json.loads((Path(__file__).parent.parent / 'data' / 'cliniques_france.json')
                           .read_text(encoding='utf-8'))
    if len(argv) == 2:
        e = decider(erreurs, argv[0], argv[1], date.today())
        ecrire(erreurs)
        print(f"{e['id']} : {STATUTS[e['statut']]}")
        return 0
    if argv:
        print(__doc__)
        return 1
    masques = sum(1 for e in erreurs if e['statut'] in STATUTS_MASQUES)
    print(f"{len(erreurs)} signalement(s), dont {masques} prix masqué(s)\n")
    print('\n'.join(etat(erreurs, cliniques)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
