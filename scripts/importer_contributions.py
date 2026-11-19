"""
importer_contributions.py — Ajoute des prix déclarés à data/contributions.json
==============================================================================
Sources acceptées :
  - la liste /api/signalements du site (chaque nuit, .github/workflows/signalements.yml) ;
  - un export Formspree (onglet Submissions, bouton Export, JSON ou CSV) ;
  - une saisie à la main, à partir du courriel de notification.

Chaque déclaration doit porter la clé de la fiche de la clinique (champ
clinique, voir contributions.cle_clinique) : sans elle, elle n'est pas publiée.

Les messages de contact ou d'inscription des vétérinaires, envoyés au même
formulaire, sont ignorés : seuls comptent ceux qui portent un acte et un prix.
L'adresse électronique éventuelle n'est jamais conservée.

Usage :
    python3 scripts/importer_contributions.py --fichier export.json
    python3 scripts/importer_contributions.py --ajouter date=2026-10-01 \\
        acte=vaccination-chien prix=60 annee=2026 clinique=o1219738409
    python3 scripts/importer_contributions.py            # état des signalements

Pour écarter un signalement (test, doublon, abus) : dans le fichier, ajouter
"ecarte": true et "motif": "..." sur sa ligne.

La même liste du site porte les prix signalés comme erronés (« erreurs ») :
ils vont à data/erreurs_signalees.json, le prix visé est masqué et, pour le
motif « le prix a changé », la page de la clinique est relue aussitôt
(scripts/erreurs.py). --sans-relecture saute cette lecture (essais hors ligne).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from contributions import (FICHIER, charger, ecrire, index_cliniques, motif_rejet,  # noqa: E402
                           normaliser, retraits)
from regles_tarifs import definir_masques, medianes_par_acte, tarifs_affichables  # noqa: E402
import erreurs  # noqa: E402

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
    if s.get('facture'):
        c['facture'] = True          # une facture a été jointe ; « verifie » est posé à la main
    if s.get('nature') == 'devis':
        c['nature'] = 'devis'        # prix proposé sur un devis, pas encore payé
    if s.get('lot'):
        c['lot'] = str(s['lot'])[:12]   # lignes d'un même devis ou d'une même facture
    if s.get('verifie'):
        c['verifie'] = str(s['verifie'])[:10]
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


def lire_erreurs(chemin: Path) -> list[dict]:
    """Prix signalés comme erronés, dans la liste /api/signalements du site."""
    if chemin.suffix.lower() != '.json':
        return []
    d = json.loads(chemin.read_text(encoding='utf-8'))
    return (d.get('erreurs') or []) if isinstance(d, dict) else []


def traiter_erreurs(liste: list[dict], cliniques: list[dict], aujourd: date, relire: bool) -> list[str]:
    """Clôt les signalements devenus sans objet, relit les pages visées ; rend le journal."""
    journal = []
    n = erreurs.clore_obsoletes(liste, cliniques, aujourd)
    if n:
        journal.append(f"{n} signalement(s) clos : le prix visé n'est plus publié")
    cles = erreurs.a_relire(liste)
    if relire and cles:
        import actualiser_tarifs                # réseau : seulement quand il y a lieu
        resultats = actualiser_tarifs.reverifier(cles)
        n = erreurs.appliquer_relecture(liste, resultats, aujourd)
        illisibles = sum(1 for r in resultats.values() if not r.get('lue'))
        journal.append(f"{len(cles)} page(s) de clinique relue(s) : {n} signalement(s) résolu(s), "
                       f"{illisibles} page(s) illisible(s)")
    return journal


def cle(c: dict) -> tuple:
    return (c['date'], c['acte'], c['prix'], c.get('clinique', ''), normaliser(c.get('ville', '')))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--fichier', type=Path, help='export Formspree (JSON ou CSV)')
    ap.add_argument('--ajouter', nargs='+', metavar='champ=valeur', help='saisie manuelle')
    ap.add_argument('--sans-relecture', action='store_true',
                    help='ne pas relire les pages des cliniques visées par un signalement d\'erreur')
    args = ap.parse_args()

    # Prix signalés comme erronés : garde-fou avant toute écriture
    erreurs_avant = erreurs.charger()
    erreurs_nouvelles = erreurs.nouveaux(lire_erreurs(args.fichier), erreurs_avant) if args.fichier else []
    if len(erreurs_nouvelles) > erreurs.SEUIL_AVALANCHE:
        print(f"Garde-fou : {len(erreurs_nouvelles)} prix signalés comme erronés depuis le dernier import "
              f"(maximum {erreurs.SEUIL_AVALANCHE}). Rien n'est importé : vérifier qu'il ne s'agit pas "
              f"d'un abus, puis décider à la main (scripts/erreurs.py).")
        return 2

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
    actes = {a['id']: a for a in json.loads((REP / 'actes.json').read_text(encoding='utf-8'))}
    cliniques = json.loads((REP / 'cliniques_france.json').read_text(encoding='utf-8'))
    aujourd = date.today()
    medianes = medianes_par_acte([dict(c, tarifs=tarifs_affichables(c, aujourd)) for c in cliniques])
    fiches, retires = index_cliniques(cliniques, aujourd), retraits()
    # Erreurs : ajout, clôture des signalements sans objet, relecture des pages
    liste_erreurs = [dict(e) for e in erreurs_avant] + erreurs_nouvelles
    journal = traiter_erreurs(liste_erreurs, cliniques, aujourd, relire=not args.sans_relecture)
    if liste_erreurs != erreurs_avant:
        erreurs.ecrire(liste_erreurs)
    definir_masques(None)                       # la base et les masques ont pu changer
    cliniques = json.loads((REP / 'cliniques_france.json').read_text(encoding='utf-8'))
    medianes = medianes_par_acte([dict(c, tarifs=tarifs_affichables(c, aujourd)) for c in cliniques])
    fiches = index_cliniques(cliniques, aujourd)

    print(f"{len(nouvelles)} signalement(s) ajouté(s), {len(existantes) + len(nouvelles)} au total\n")
    for c in charger():
        motif = motif_rejet(c, actes, medianes, fiches, aujourd, retires)
        etat = 'publié' if motif is None else f'non publié : {motif}'
        fiche = fiches.get(c.get('clinique', ''))
        lieu = f"{fiche['nom']} ({fiche['ville']})" if fiche else c.get('ville') or '?'
        print(f"  {c['date']} | {c['acte']:22s} | {c['prix']:>5} € | {lieu[:44]:44s} | {etat}")
    print(f"\n{len(erreurs_nouvelles)} prix signalé(s) comme erroné(s) ajouté(s), {len(liste_erreurs)} au total")
    for ligne in journal:
        print(f"  {ligne}")
    print('\n'.join(erreurs.etat(liste_erreurs, cliniques)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
