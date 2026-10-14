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
    }
