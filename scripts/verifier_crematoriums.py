"""
verifier_crematoriums.py — Revérification mensuelle des prix de crémation
=========================================================================
Relit la page source de chaque grille de data/crematoriums.json, sans
intervention : lancé chaque mois par .github/workflows/verification-crematoriums.yml.

Pour chaque grille :
  - page lue, tous les montants présents → grille confirmée : date_releve
    rafraîchie, date_modif inchangée ;
  - page lue, un montant absent → rien ne change ; la grille est signalée pour
    une relecture humaine. Un nouveau montant ne se rattache pas de façon sûre à
    une formule sans lire la page : il n'est jamais publié automatiquement ;
  - page illisible ou refusée (robots.txt, refus du serveur) → rien ne change,
    la grille est signalée pour une vérification à la main.
Une grille jamais reconfirmée disparaît du site au bout d'un an (cremation.py).

Le robot s'annonce sous son nom et respecte robots.txt. Un site qui le refuse
n'est pas contourné : sa grille se revérifie à la main.

Usage :
    python3 scripts/verifier_crematoriums.py
    python3 scripts/verifier_crematoriums.py --simulation
    python3 scripts/verifier_crematoriums.py --rapport rapport.md --message message.txt \\
        --anomalies anomalies.md
Code de sortie 0 dans tous les cas prévus ; le fichier --anomalies n'est écrit
que s'il y a quelque chose à revoir.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
from datetime import date
from pathlib import Path
from urllib import robotparser
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

FICHIER = Path(__file__).parent.parent / 'data' / 'crematoriums.json'
UA = 'Mozilla/5.0 (compatible; VetoTarifs/1.0; +https://vetotarifs.fr/methode/)'
EN_TETE = {'User-Agent': UA, 'Accept-Language': 'fr-FR,fr;q=0.9'}

# « 110 € », « 320.00 € », « 84 ,00 € » (montant et centimes dans deux balises),
# « 70 €* ». Le montant entier suffit : les grilles sont en euros ronds.
RE_MONTANT = re.compile(r'(?<![\d.,])(\d{1,4})\s*(?:[.,]\s*\d{2})?\s*(?:€|euros?\b|EUR\b)', re.I)


def montants_attendus(grille: dict) -> set[int]:
    """Montants chien et chat de la grille : ceux que le site affiche."""
    return {v for f in grille['formules'].values()
            for v in (f.get('prix'), f.get('prix_haut')) if v}


def montants_page(texte: str) -> set[int]:
    return {int(m) for m in RE_MONTANT.findall(texte.replace(' ', ' '))}


def autorise(url: str) -> bool:
    p = urlparse(url)
    rp = robotparser.RobotFileParser()
    try:
        r = requests.get(f"{p.scheme}://{p.netloc}/robots.txt", headers=EN_TETE, timeout=15)
        rp.parse(r.text.splitlines() if r.status_code == 200 else [])
    except requests.RequestException:
        rp.parse([])
    return rp.can_fetch(UA, url)


def lire(url: str) -> tuple[str | None, str]:
    """Texte de la page (HTML ou PDF) ; None et le motif si elle est illisible."""
    if not autorise(url):
        return None, 'interdit par robots.txt'
    try:
        r = requests.get(url, headers=EN_TETE, timeout=30)
    except requests.RequestException as e:
        return None, f"erreur réseau : {e}"[:120]
    if r.status_code != 200:
        return None, f"réponse {r.status_code} du serveur"
    if r.content[:4] == b'%PDF' or 'pdf' in r.headers.get('content-type', ''):
        from pypdf import PdfReader
        try:
            pdf = PdfReader(io.BytesIO(r.content))
            texte = ' '.join(p.extract_text() or '' for p in pdf.pages)
            # Certains PDF sortent lettre par lettre (« 1 1 4 € ») : on recolle
            # les chiffres entre eux et au symbole de l'euro.
            return re.sub(r'(?<=\d) (?=[\d€])', '', texte), 'ok'
        except Exception as e:            # PDF corrompu ou chiffré
            return None, f"PDF illisible : {e}"[:120]
    return BeautifulSoup(r.text, 'html.parser').get_text(' ', strip=True), 'ok'


def comparer(grille: dict, texte: str | None, motif: str = '') -> dict:
    """Confronte une grille au texte de sa page source (séparé pour les tests)."""
    if texte is None:
        return {'etat': 'illisible', 'motif': motif}
    trouves = montants_page(texte)
    absents = sorted(montants_attendus(grille) - trouves)
    if absents:
        return {'etat': 'à revoir', 'absents': absents,
                'trouves': sorted(m for m in trouves if 20 <= m <= 2000)}
    return {'etat': 'confirmée'}


def verifier(grille: dict) -> dict:
    texte, motif = lire(grille['page_source'])
    return comparer(grille, texte, motif)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--simulation', action='store_true', help="n'écrire aucune donnée")
    ap.add_argument('--rapport', type=Path)
    ap.add_argument('--message', type=Path)
    ap.add_argument('--anomalies', type=Path)
    args = ap.parse_args()

    jour = date.today().isoformat()
    donnees = json.loads(FICHIER.read_text(encoding='utf-8'))
    resultats = {cle: verifier(g) for cle, g in donnees['grilles'].items()}
    for cle, r in resultats.items():
        if r['etat'] == 'confirmée':
            donnees['grilles'][cle]['date_releve'] = jour

    lignes = [f"## Vérification des prix de crémation du {jour}", '',
              '| Grille | Crématoriums | État | Dernière vérification | Détail |', '|---|---|---|---|---|']
    a_revoir = []
    for cle, r in resultats.items():
        g = donnees['grilles'][cle]
        n = sum(1 for c in donnees['crematoriums'] if c.get('grille') == cle)
        detail = ''
        if r['etat'] == 'illisible':
            detail = f"{r['motif']} : vérifier à la main"
        elif r['etat'] == 'à revoir':
            detail = (f"absents de la page : {', '.join(map(str, r['absents']))} € ; "
                      f"montants lus : {', '.join(map(str, r['trouves'][:15]))}")
        lignes.append(f"| [{g['operateur']}]({g['page_source']}) | {n} | {r['etat']} | "
                      f"{g['date_releve']} | {detail} |")
        if r['etat'] != 'confirmée':
            a_revoir.append(cle)
    lignes += ['', "Une grille qui n'est plus confirmée pendant un an disparaît du site. "
               "Après relecture, corriger les montants dans data/crematoriums.json et "
               "mettre date_releve et date_modif au jour de la relecture.", '']
    rapport = '\n'.join(lignes)
    print(rapport)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(rapport)
    if args.rapport:
        args.rapport.write_text(rapport, encoding='utf-8')
    if args.anomalies and a_revoir:
        args.anomalies.write_text(rapport, encoding='utf-8')
    if args.simulation:
        return 0

    FICHIER.write_text(json.dumps(donnees, ensure_ascii=False, indent=1), encoding='utf-8')
    if args.message:
        confirmees = sum(1 for r in resultats.values() if r['etat'] == 'confirmée')
        args.message.write_text(
            f"Vérification des prix de crémation du {jour}\n\n"
            f"{confirmees} grilles confirmées sur {len(resultats)} ; "
            f"{len(a_revoir)} à revoir à la main.\n", encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main())
