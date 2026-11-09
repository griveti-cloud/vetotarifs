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
    url_jeune, actes_jeune : lien vers la page chiots et chatons du partenaire et
                 actes où l'animal est souvent jeune (vaccins, puce, stérilisation) :
                 la carte qui suit la liste des cliniques y renvoie ;
    remuneration : « devis » si le partenaire paie chaque demande de devis,
                   « contrat » s'il paie chaque contrat souscrit ;
    bouton     : texte du bouton (facultatif, « Demander un devis » par défaut) ;
    plateforme : réseau d'affiliation qui enregistre le clic (facultatif, cité
                 dans les mentions légales).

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


def charger(chemin: Path = FICHIER) -> dict:
    """Configuration active, ou {} si aucun partenaire n'est renseigné."""
    if not Path(chemin).exists():
        return {}
    c = json.loads(Path(chemin).read_text(encoding='utf-8'))
    url, nom = str(c.get('url') or '').strip(), str(c.get('partenaire') or '').strip()
    if not url.startswith('https://') or not nom:
        return {}
    return {
        'partenaire': nom,
        'url': url,
        'remuneration': 'contrat' if c.get('remuneration') == 'contrat' else 'devis',
        'bouton': str(c.get('bouton') or 'Demander un devis').strip(),
        'plateforme': str(c.get('plateforme') or '').strip(),
        'parametre_reference': str(c.get('parametre_reference') or '').strip(),
        'liens': {e: str(c[f'url_{e}']).strip() for e in ('chien', 'chat', 'jeune')
                  if str(c.get(f'url_{e}') or '').startswith('https://')},
        'actes_jeune': [str(x) for x in c.get('actes_jeune') or []],
        'actes_exclus': [str(x) for x in c.get('actes_exclus') or []],
    }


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
    """Vrai si la carte de cet acte doit renvoyer vers la page chiots et chatons."""
    return bool(conf.get('liens', {}).get('jeune')) and acte_id in conf.get('actes_jeune', [])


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
