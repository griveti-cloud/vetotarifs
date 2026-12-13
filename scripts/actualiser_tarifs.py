"""
actualiser_tarifs.py — Revérification mensuelle des prix publiés
================================================================
Revisite chaque page de tarifs connue, relit les prix et met à jour la base,
sans intervention : lancé chaque mois par .github/workflows/actualisation-tarifs.yml.

Pour chaque clinique :
  - page lue, prix identique      → prix confirmé, date de relevé rafraîchie ;
  - page lue, variation crédible  → nouveau prix publié, historisé ;
  - page lue, variation excessive → ancien prix conservé « à confirmer », écart signalé ;
  - prix absent de la page        → ancien prix conservé « à confirmer » ;
  - page illisible ou interdite   → prix et dates inchangés, mais « à confirmer ».
Un prix non confirmé deux relevés de suite est retiré ; un prix jamais
reconfirmé disparaît au bout d'un an (regles_tarifs.py, CLE_NON_RETROUVE).

Garde-fous globaux : si trop peu de pages sont lues, ou si trop de prix
changent d'un coup, rien n'est écrit et le programme sort en erreur (code 2).
Le flux GitHub ouvre alors un ticket.

Usage :
    python3 scripts/actualiser_tarifs.py                     # toutes les pages
    python3 scripts/actualiser_tarifs.py --lot 20 --simulation
    python3 scripts/actualiser_tarifs.py --rapport rapport.md --message message.txt
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from urllib import robotparser
from urllib.parse import urlparse

import requests

sys.path.insert(0, str(Path(__file__).parent))
import collecte_tarifs                                   # noqa: E402
from chercher_pages_tarifs import chercher               # noqa: E402
from regles_tarifs import fusionner_clinique, medianes_par_acte, premier_par_acte  # noqa: E402

REP = Path(__file__).parent.parent / 'data'
CLINIQUES  = REP / 'cliniques_france.json'
BRUTS      = REP / 'tarifs_france.json'
PAGES      = REP / 'pages_tarifs.json'
HISTORIQUE = REP / 'historique_tarifs.jsonl'

# Garde-fous. Un taux de lecture effondré trahit un blocage réseau ou une
# panne, pas des cliniques qui ont toutes fermé leur site le même mois ;
# une avalanche de variations trahit une erreur de lecture systématique.
TAUX_LECTURE_MIN = 0.6
TAUX_VARIATION_MAX = 0.5

FILS = 8   # requêtes simultanées, chacune vers un site différent

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s', datefmt='%H:%M:%S')
log = logging.getLogger('actualisation')
logging.getLogger(collecte_tarifs.__name__).setLevel(logging.WARNING)


def cle(c: dict) -> str:
    return c.get('place_id') or str(c.get('osm_id'))


# ── Lecture des pages ─────────────────────────────────────────────────────────

_ROBOTS: dict[str, robotparser.RobotFileParser | None] = {}


def autorise(url: str) -> bool:
    """Respecte le robots.txt du site ; en son absence, la page est lisible."""
    p = urlparse(url)
    hote = f"{p.scheme}://{p.netloc}"
    if hote not in _ROBOTS:
        rp = None
        try:
            r = requests.get(hote + '/robots.txt', timeout=8,
                             headers=collecte_tarifs.EN_TETE_HTTP)
            if r.status_code == 200 and 'html' not in r.headers.get('content-type', ''):
                rp = robotparser.RobotFileParser()
                rp.parse(r.text.splitlines())
        except requests.RequestException:
            pass
        _ROBOTS[hote] = rp
    rp = _ROBOTS[hote]
    return rp is None or rp.can_fetch('*', url)


def relever(cible: dict) -> dict:
    """Lit une page de tarifs ; une erreur imprévue rend la page illisible."""
    try:
        return _relever(cible)
    except Exception as e:                # une page atypique ne doit rien interrompre
        return {'lue': False, 'motif': f"erreur de lecture : {e}"[:120], 'url': cible['url']}


def _relever(cible: dict) -> dict:
    """Lit une page de tarifs. Tente de retrouver la page si elle a disparu."""
    url = cible['url']
    if not autorise(url):
        return {'lue': False, 'motif': 'interdit par robots.txt', 'url': url}
    res = collecte_tarifs.collecter_clinique(url, cible['nom'], cible['ville'], cible['cp'])
    if res['statut'] == 'erreur' and cible.get('site'):
        erreur = res.get('erreur', '')
        if any(code in erreur for code in ('404', '410')):
            nouvelle, _ = chercher(cible['site'])
            if nouvelle and nouvelle != url and autorise(nouvelle):
                res = collecte_tarifs.collecter_clinique(nouvelle, cible['nom'],
                                                         cible['ville'], cible['cp'])
                url = nouvelle
    if res['statut'] == 'erreur':
        return {'lue': False, 'motif': res.get('erreur', 'erreur')[:120], 'url': url}
    return {'lue': True, 'url': url, 'tarifs': res['tarifs'], 'statut': res['statut']}


# ── Programme principal ───────────────────────────────────────────────────────

def charger() -> tuple[list, dict, dict]:
    cliniques = json.loads(CLINIQUES.read_text(encoding='utf-8'))
    bruts = json.loads(BRUTS.read_text(encoding='utf-8'))
    pages = json.loads(PAGES.read_text(encoding='utf-8')) if PAGES.exists() else {}
    return cliniques, bruts, pages


def cibles_a_relever(cliniques: list, bruts: dict, pages: dict) -> list[dict]:
    """Toutes les pages de tarifs connues dont la clinique figure dans la base."""
    par_cle = {cle(c): c for c in cliniques}
    cibles = []
    for k in sorted(set(bruts) | set(pages)):
        c = par_cle.get(k)
        if not c:
            continue                      # page hors base (éducateur, pension…)
        url = (bruts.get(k) or {}).get('url_tarifs') or (pages.get(k) or {}).get('url_tarifs') \
            or c.get('url_tarifs')
        if url:
            cibles.append({'cle': k, 'url': url, 'nom': c['nom'], 'ville': c.get('ville', ''),
                           'cp': c.get('code_postal', ''), 'site': c.get('site', '')})
    return cibles


def reverifier(cles_fiches: set[str], jour: str | None = None) -> dict[str, dict]:
    """
    Relit sans attendre le relevé mensuel la page de tarifs de quelques
    cliniques : prix signalés comme erronés (scripts/erreurs.py). Mêmes règles
    que le relevé mensuel (robots.txt, fusionner_clinique) ; écrit la base et
    l'historique si un prix est confirmé ou change.

    Retourne, par clé de fiche (« o » + OSM ou « g » + Google, comme
    contributions.cle_clinique) : {'lue': bool, 'evenements': [...], 'motif': ...}.
    """
    if not cles_fiches:
        return {}
    jour = jour or date.today().isoformat()
    cliniques, bruts, pages = charger()
    fiche = lambda c: f"o{c['osm_id']}" if c.get('osm_id') else f"g{c.get('place_id')}"  # noqa: E731
    visees = [c for c in cliniques if fiche(c) in cles_fiches]
    cles_visees = {cle(c) for c in visees}
    cibles = [x for x in cibles_a_relever(cliniques, bruts, pages) if x['cle'] in cles_visees]
    with ThreadPoolExecutor(max_workers=FILS) as pool:
        releves = dict(zip((x['cle'] for x in cibles), pool.map(relever, cibles)))
    medianes = medianes_par_acte([c for c in cliniques if c.get('tarifs')])
    resultats, historique, modifie = {}, [], False
    for c in visees:
        r = releves.get(cle(c))
        if r is None:
            resultats[fiche(c)] = {'lue': False, 'motif': 'aucune page de tarifs connue', 'evenements': []}
            continue
        avant = c.get('tarifs', [])
        apres, evenements = fusionner_clinique(avant, r['tarifs'] if r['lue'] else None, medianes, jour)
        resultats[fiche(c)] = {'lue': r['lue'], 'motif': r.get('motif', ''), 'evenements': evenements}
        if apres != avant:
            c['tarifs'] = apres
            c['date_tarifs'] = max(t['date_releve'] for t in apres if t.get('date_releve'))
            modifie = True
        for e in evenements:
            if e['type'] in ('modifié', 'ajouté'):
                historique.append({'date': jour, 'cle': cle(c), 'acte': e['acte'], 'ancien': e.get('ancien'),
                                   'nouveau': e.get('nouveau', e.get('prix'))})
    if modifie:
        ecrire_cliniques(cliniques)
    if historique:
        with open(HISTORIQUE, 'a', encoding='utf-8') as f:
            for h in historique:
                f.write(json.dumps(h, ensure_ascii=False) + '\n')
    return resultats


def ecrire_cliniques(cliniques: list) -> None:
    """Une clinique par ligne : les différences mensuelles restent lisibles."""
    CLINIQUES.write_text('[\n' + ',\n'.join(json.dumps(c, ensure_ascii=False) for c in cliniques)
                         + '\n]\n', encoding='utf-8')


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--lot', type=int, default=0, help='limiter à N pages (essai)')
    ap.add_argument('--simulation', action='store_true', help="n'écrire aucune donnée")
    ap.add_argument('--rapport', type=Path, help='rapport Markdown')
    ap.add_argument('--message', type=Path, help='message de commit')
    args = ap.parse_args()

    jour = date.today().isoformat()
    cliniques, bruts, pages = charger()
    par_cle = {cle(c): c for c in cliniques}
    medianes = medianes_par_acte([c for c in cliniques if c.get('tarifs')])
    cibles = cibles_a_relever(cliniques, bruts, pages)
    if args.lot:
        cibles = cibles[:args.lot]
    log.info(f"{len(cibles)} pages de tarifs à revérifier")

    with ThreadPoolExecutor(max_workers=FILS) as pool:
        releves = dict(zip((c['cle'] for c in cibles), pool.map(relever, cibles)))

    stats, journal, historique = Counter(), [], []
    publiees = [c for c in cibles if par_cle[c['cle']].get('tarifs')]
    publies_avant = sum(len(premier_par_acte(c.get('tarifs', []))) for c in cliniques)
    for cible in cibles:
        k, r = cible['cle'], releves[cible['cle']]
        clin = par_cle[k]
        extraits = r['tarifs'] if r['lue'] else None
        avant = clin.get('tarifs', [])
        apres, evenements = fusionner_clinique(avant, extraits, medianes, jour)
        stats['pages lues' if r['lue'] else 'pages illisibles'] += 1
        for e in evenements:
            stats[e['type']] += 1
            if e['type'] in ('modifié', 'ajouté', 'écart suspect', 'rejeté'):
                journal.append({'clinique': clin['nom'], 'ville': clin.get('ville', ''), **e})
            if e['type'] in ('modifié', 'ajouté'):
                historique.append({'date': jour, 'cle': k, 'acte': e['acte'],
                                   'ancien': e.get('ancien'),
                                   'nouveau': e.get('nouveau', e.get('prix'))})
        if not r['lue']:
            journal.append({'clinique': clin['nom'], 'ville': clin.get('ville', ''),
                            'type': 'illisible', 'motif': r['motif']})
        if apres != avant:
            clin['tarifs'] = apres
            dates = [t['date_releve'] for t in apres if t.get('date_releve')]
            if dates:
                clin['date_tarifs'] = max(dates)
        if r['lue']:
            clin['url_tarifs'] = r['url']
            brut = bruts.setdefault(k, {'nom': clin['nom'], 'ville': clin.get('ville', ''),
                                        'code_postal': clin.get('code_postal', ''),
                                        'lat': clin['lat'], 'lon': clin['lon'],
                                        'telephone': clin.get('telephone', '')})
            brut.update({'url_tarifs': r['url'], 'statut': r['statut'],
                         'nb_tarifs': len(r['tarifs']), 'tarifs': r['tarifs'],
                         'date_collecte': jour})
            brut.pop('echec', None)
        elif k in bruts:
            bruts[k]['echec'] = {'date': jour, 'motif': r['motif']}

    # ── Garde-fous ────────────────────────────────────────────────────────
    lues_publiees = sum(1 for c in publiees if releves[c['cle']]['lue'])
    taux_lecture = lues_publiees / len(publiees) if publiees else 0
    compares = stats['confirmé'] + stats['modifié'] + stats['écart suspect']
    taux_variation = stats['modifié'] / compares if compares else 1
    alertes = []
    if taux_lecture < TAUX_LECTURE_MIN:
        alertes.append(f"seulement {taux_lecture:.0%} des pages déjà tarifées ont pu être lues "
                       f"(minimum {TAUX_LECTURE_MIN:.0%})")
    if not compares:
        alertes.append("aucun prix n'a pu être comparé à sa valeur précédente")
    elif taux_variation > TAUX_VARIATION_MAX:
        alertes.append(f"{taux_variation:.0%} des prix comparés auraient changé "
                       f"(maximum {TAUX_VARIATION_MAX:.0%})")

    rapport = rediger_rapport(jour, len(cibles), stats, taux_lecture, taux_variation,
                              journal, alertes, args.simulation, publies_avant)
    if args.rapport:
        args.rapport.write_text(rapport, encoding='utf-8')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write(rapport)
    print(rapport)

    if alertes:
        log.error("Garde-fou déclenché : aucune donnée écrite.")
        return 2
    if args.simulation:
        return 0

    ecrire_cliniques(cliniques)
    BRUTS.write_text(json.dumps(bruts, ensure_ascii=False, indent=1), encoding='utf-8')
    if historique:
        with open(HISTORIQUE, 'a', encoding='utf-8') as f:
            for h in historique:
                f.write(json.dumps(h, ensure_ascii=False) + '\n')
    if args.message:
        args.message.write_text(
            f"Actualisation des tarifs du {jour}\n\n"
            f"{stats['pages lues']} pages lues sur {len(cibles)} ; "
            f"{stats['confirmé']} prix confirmés, {stats['modifié']} modifiés, "
            f"{stats['ajouté']} ajoutés, {stats['écart suspect']} écarts mis de côté.\n",
            encoding='utf-8')
    return 0


def rediger_rapport(jour, n_cibles, stats, taux_lecture, taux_variation, journal,
                    alertes, simulation, publies_avant) -> str:
    l = [f"## Actualisation des tarifs du {jour}", '']
    if alertes:
        l += ['**Garde-fou déclenché : rien n\'a été publié.**', '']
        l += [f"- {a}" for a in alertes] + ['']
    elif simulation:
        l += ['Simulation : aucune donnée écrite.', '']
    l += ['| Indicateur | Valeur |', '|---|---|',
          f"| Pages de tarifs visitées | {n_cibles} |",
          f"| Pages lues | {stats['pages lues']} |",
          f"| Pages illisibles ou interdites | {stats['pages illisibles']} |",
          f"| Taux de lecture des pages déjà tarifées | {taux_lecture:.0%} |",
          f"| Prix publiés avant actualisation | {publies_avant} |",
          f"| Prix confirmés | {stats['confirmé']} |",
          f"| Prix modifiés | {stats['modifié']} ({taux_variation:.0%} des prix comparés) |",
          f"| Prix ajoutés | {stats['ajouté']} |",
          f"| Écarts mis de côté (ancien prix conservé) | {stats['écart suspect']} |",
          f"| Prix absents de la page (ancien prix conservé) | {stats['absent']} |",
          f"| Lectures écartées par les règles | {stats['rejeté']} |", '']
    # Les lectures écartées se comptent par centaines (prix « à partir de »,
    # libellés hors actes courants) : seul leur décompte par motif est utile.
    motifs = Counter(e['motif'] for e in journal if e['type'] == 'rejeté')
    if motifs:
        l += ['### Lectures écartées par motif', '', '| Motif | Nombre |', '|---|---|']
        l += [f"| {m} | {n} |" for m, n in motifs.most_common()] + ['']
    for titre, types in (('Prix modifiés', ('modifié',)), ('Prix ajoutés', ('ajouté',)),
                         ('Écarts mis de côté', ('écart suspect',)),
                         ('Pages illisibles', ('illisible',))):
        lignes = [e for e in journal if e['type'] in types]
        if not lignes:
            continue
        l += [f"### {titre} ({len(lignes)})", '']
        for e in lignes[:60]:
            if e['type'] in ('modifié', 'écart suspect'):
                l.append(f"- {e['clinique']} ({e['ville']}), {e['acte']} : {e['ancien']} € → {e['nouveau']} €")
            elif e['type'] == 'ajouté':
                l.append(f"- {e['clinique']} ({e['ville']}), {e['acte']} : {e['prix']} €")
            else:
                l.append(f"- {e['clinique']} ({e['ville']}) : {e['motif']}")
        if len(lignes) > 60:
            l.append(f"- … et {len(lignes) - 60} autres")
        l.append('')
    return '\n'.join(l) + '\n'


if __name__ == '__main__':
    sys.exit(main())
