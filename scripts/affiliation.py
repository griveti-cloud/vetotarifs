"""
affiliation.py — Lien commercial vers une assurance santé animale
=================================================================
Le bloc « Assurance santé animale » n'apparaît que si data/affiliation.json
contient un lien réel : sans partenaire, aucune page n'affiche de bouton mort
ni de mention « partenaire » trompeuse, et les pages « Qui sommes-nous » et
« Mentions légales » disent qu'il n'y a pas d'affiliation.

Pour l'activer, renseigner dans data/affiliation.json :
    partenaire : nom affiché (« SantéVet », « Assurland »…) ;
    url        : lien de suivi fourni par le programme (https://…) ;
    url_chien, url_chat : liens vers les pages chien et chat du partenaire
                 (facultatifs), utilisés sur les pages d'actes propres à une espèce ;
    actes_jeune : actes où l'animal est souvent jeune (vaccins, puce, stérilisation) :
                 le bandeau et la carte y parlent d'adoption ;
    url_jeune  : page chiots et chatons du partenaire, s'il en a une (facultatif) :
                 sur ces actes, le bandeau et la carte y renvoient ;
    remuneration : « devis » si le partenaire paie chaque demande de devis,
                   « contrat » s'il paie chaque contrat souscrit ;
    bouton     : texte du bouton (facultatif, « Demander un devis » par défaut) ;
    plateforme : réseau d'affiliation qui enregistre le clic (facultatif, cité
                 dans les mentions légales) ;
    criteres   : ce dont dépend le tarif du partenaire, tel qu'il le dit (facultatif ;
                 sans lui, la carte dit seulement qu'un devis est proposé en ligne).
    logo       : logo fourni par le programme, copié dans static/partenaires/
                 (facultatif, « /static/partenaires/… », 220 pixels de large) ; il
                 figure sur la carte et le bloc latéral, jamais sans « Lien commercial ».

Plusieurs partenaires : une liste « partenaires » de ces mêmes blocs, et au
premier niveau « actes_exclus ». Le partenaire sans clé « actes » est celui par
défaut (accueil, pages générales, actes non listés) ; chacun des autres prend les
pages des actes de sa liste « actes » (pages ville et page nationale de l'acte).
« inactifs » garde les partenaires mis de côté, ignorés à la construction :
pour en réactiver un, le remettre dans « partenaires ».

Cadre retenu (art. L511-1 et R511-3 du Code des assurances, page « Intermédiaires
d'assurance » de l'ACPR) : un site qui se borne à mettre en relation n'a pas à
s'immatriculer à l'ORIAS, à condition de ne pas évoquer le contenu des contrats
ni de les comparer ou de les recommander. Le bloc s'en tient donc à un lien,
signalé comme commercial ; le contrôle de non-régression refuse les mots qui
décriraient des garanties.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

FICHIER = Path(os.environ.get('VETO_AFFILIATION',
                              Path(__file__).parent.parent / 'data' / 'affiliation.json'))


def _partenaire(c: dict) -> dict:
    """Un partenaire valide (lien https et nom), ou {}."""
    url, nom = str(c.get('url') or '').strip(), str(c.get('partenaire') or '').strip()
    if not url.startswith('https://') or not nom:
        return {}
    return {
        'partenaire': nom,
        'url': url,
        'remuneration': 'contrat' if c.get('remuneration') == 'contrat' else 'devis',
        'bouton': str(c.get('bouton') or 'Demander un devis').strip(),
        'plateforme': str(c.get('plateforme') or '').strip(),
        'criteres': str(c.get('criteres') or '').strip(),
        'logo': logo if (logo := str(c.get('logo') or '').strip()).startswith('/static/partenaires/') else '',
        'parametre_reference': str(c.get('parametre_reference') or '').strip(),
        'liens': {e: str(c[f'url_{e}']).strip() for e in ('chien', 'chat', 'jeune')
                  if str(c.get(f'url_{e}') or '').startswith('https://')},
        'actes_jeune': [str(x) for x in c.get('actes_jeune') or []],
    }


def charger(chemin: Path = FICHIER) -> dict:
    """
    Configuration active, ou {} si aucun partenaire n'est renseigné. Le résultat
    est le partenaire par défaut, complété par « par_acte » (acte → partenaire
    dédié), « tous » (partenaires actifs, celui par défaut en tête, pour les
    mentions légales) et « actes_exclus ».
    """
    if not Path(chemin).exists():
        return {}
    c = json.loads(Path(chemin).read_text(encoding='utf-8'))
    bruts = c['partenaires'] if isinstance(c.get('partenaires'), list) else [c]
    valides = [(b, p) for b, p in ((b, _partenaire(b)) for b in bruts) if p]
    if not valides:
        return {}
    defaut = next((p for b, p in valides if not b.get('actes')), None)
    if defaut is None:
        # Erreur de saisie : sans partenaire par défaut, l'accueil et les pages
        # générales n'auraient aucun lien. On arrête la construction.
        raise ValueError(f"{chemin} : aucun partenaire sans « actes » (partenaire par défaut)")
    par_acte = {str(a): p for b, p in valides if p is not defaut for a in b.get('actes') or []}
    return {
        **defaut,
        'actes_exclus': [str(x) for x in c.get('actes_exclus') or []],
        'par_acte': par_acte,
        'tous': [defaut] + [p for _, p in valides if p is not defaut],
    }


def pour_acte(conf: dict, acte_id: str | None):
    """
    Partenaire des pages d'un acte : None si l'acte est exclu (urgence, garde),
    son partenaire dédié s'il en a un, sinon le partenaire par défaut.
    """
    if not conf:
        return conf
    if acte_id and exclu(conf, acte_id):
        return None
    return conf.get('par_acte', {}).get(acte_id or '') or conf


def exclu(conf: dict, acte_id: str) -> bool:
    """
    Vrai si aucune offre ne doit paraître sur les pages de cet acte. Urgence et
    garde : le visiteur fait face à un problème en cours, qu'aucune assurance
    souscrite aujourd'hui ne prendrait en charge (affections antérieures exclues).
    """
    return acte_id in conf.get('actes_exclus', [])


def espece(especes) -> str:
    """« chien » ou « chat » si l'acte ne concerne qu'une espèce, sinon ''."""
    especes = list(especes or [])
    return especes[0] if len(especes) == 1 and especes[0] in ('chien', 'chat') else ''


def jeune(conf: dict, acte_id: str) -> bool:
    """
    Vrai si le bandeau et la carte de cet acte parlent d'adoption. Ils renvoient
    alors à la page chiots et chatons du partenaire s'il en a une (url_jeune),
    sinon à son devis habituel.
    """
    return acte_id in conf.get('actes_jeune', [])


def reference(page: str | None, emplacement: str) -> str:
    """
    Référence de clic : type de page puis emplacement (« ville-bandeau »,
    « nat-carte-jeune », « accueil-laterale »), en minuscules, chiffres et
    tirets seulement. Les rapports du réseau la regroupent ligne par ligne.
    """
    brut = f"{page}-{emplacement}" if page and emplacement else (emplacement or '')
    return re.sub(r'[^a-z0-9-]+', '-', brut.lower()).strip('-')


def lien(conf: dict, especes, emplacement: str = '') -> str:
    """
    Page du partenaire adaptée à l'espèce de l'acte, sinon son accueil. Si le
    réseau accepte une référence de clic (parametre_reference), l'emplacement y
    est inscrit : les rapports du réseau disent alors quel emplacement convertit.
    """
    liens = conf.get('liens', {})
    url = (liens.get('jeune') if emplacement.endswith('jeune') else None) \
        or liens.get(espece(especes)) or conf.get('url', '')
    param = conf.get('parametre_reference')
    if url and param and emplacement:
        url += ('&' if '?' in url else '?') + f'{param}={emplacement}'
    return url
