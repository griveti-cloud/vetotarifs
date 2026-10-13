"""
importer_contributions.py — Ajoute des prix signalés à data/contributions.json
=============================================================================
Sources acceptées :
  - un export Formspree (onglet Submissions, bouton Export, JSON ou CSV) ;
  - une saisie à la main, à partir du courriel de notification.

Les messages de contact ou d'inscription des vétérinaires, envoyés au même
formulaire, sont ignorés : seuls comptent ceux qui portent un acte et un prix.
L'adresse électronique éventuelle n'est jamais conservée.

Usage :
    python3 scripts/importer_contributions.py --fichier export.json
    python3 scripts/importer_contributions.py --ajouter date=2026-10-01 \\
        acte=vaccination-chien prix=60 ville=Beauvais annee=2026
    python3 scripts/importer_contributions.py            # état des signalements

Pour écarter un signalement (test, doublon, abus) : dans le fichier, ajouter
"ecarte": true et "motif": "..." sur sa ligne.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from contributions import FICHIER, Localisateur, charger, ecrire, motif_rejet, normaliser  # noqa: E402
from regles_tarifs import medianes_par_acte, tarifs_affichables  # noqa: E402

REP = Path(__file__).parent.parent / 'data'
CHAMPS = ('date', 'acte', 'prix', 'ville', 'annee', 'page', 'clinique')


def entier(v) -> int | None:
    try:
        return int(str(v).strip().replace('€', '').replace(' ', '').split(',')[0].split('.')[0])
    except (TypeError, ValueError):
        return None


def normaliser_soumission(s: dict) -> dict | None:
    """Une soumission Formspree, ou une saisie, au format du fichier."""
    if not s.get('prix') or not s.get('acte'):
        return None                              # contact, référencement…
    if s.get('essai'):
        return None                              # essai du circuit, jamais publié
    jour = str(s.get('date') or s.get('_date') or s.get('Date') or '')[:10]
    if len(jour) != 10:
        return None
    c = {'date': jour, 'acte': str(s['acte']).strip(), 'prix': entier(s['prix']),
         'ville': str(s.get('ville') or '').strip(), 'annee': entier(s.get('annee'))}
    for champ in ('page', 'clinique'):
        valeur = s.get(champ) or s.get('_' + champ) or s.get('_referrer' if champ == 'page' else '')
        if valeur:
            c[champ] = str(valeur).strip()
    if c.get('page', '').startswith('http'):
        c['page'] = '/' + c['page'].split('://', 1)[1].split('/', 1)[-1]
    return c


def lire_export(chemin: Path) -> list[dict]:
    if chemin.suffix.lower() == '.json':
        d = json.loads(chemin.read_text(encoding='utf-8'))
        if isinstance(d, dict):     # export Formspree, ou /api/signalements du site
            return d.get('submissions') or d.get('signalements') or []
        return d
    with open(chemin, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def cle(c: dict) -> tuple:
    return (c['date'], c['acte'], c['prix'], normaliser(c.get('ville', '')))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--fichier', type=Path, help='export Formspree (JSON ou CSV)')
    ap.add_argument('--ajouter', nargs='+', metavar='champ=valeur', help='saisie manuelle')
    args = ap.parse_args()

    existantes = charger()
    connues = {cle(c) for c in existantes}
    brutes = []
    if args.fichier:
        brutes += lire_export(args.fichier)
    if args.ajouter:
        brutes.append(dict(x.split('=', 1) for x in args.ajouter))
    nouvelles = []
    for s in brutes:
        c = normaliser_soumission(s)
        if c and cle(c) not in connues:
            nouvelles.append(c)
            connues.add(cle(c))
    if nouvelles:
        ecrire(existantes + nouvelles)

    # État de chaque signalement, avec les règles appliquées à la publication
    villes = json.loads((REP / 'villes.json').read_text(encoding='utf-8'))
    actes = {a['id']: a for a in json.loads((REP / 'actes.json').read_text(encoding='utf-8'))}
    cliniques = json.loads((REP / 'cliniques_france.json').read_text(encoding='utf-8'))
    aujourd = date.today()
    medianes = medianes_par_acte([dict(c, tarifs=tarifs_affichables(c, aujourd)) for c in cliniques])
    loc = Localisateur(villes)
    print(f"{len(nouvelles)} signalement(s) ajouté(s), {len(existantes) + len(nouvelles)} au total\n")
    for c in charger():
        lieu = loc.localiser(c)
        motif = motif_rejet(c, actes, medianes, lieu, aujourd)
        etat = 'publié' if motif is None else f'non publié : {motif}'
        print(f"  {c['date']} | {c['acte']:22s} | {c['prix']:>5} € | "
              f"{(lieu[0] if lieu else c.get('ville', '?'))[:28]:28s} | {etat}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
