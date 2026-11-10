"""
couverture_actes.py — Section « Ce que couvre le tarif » des pages nationales
=============================================================================
Deux parties pour chaque acte :

1. Un texte rédigé (data/couverture_actes.json) : ce que le prix comprend en
   général, ce qu'il exclut, un conseil pour comparer. Termes généraux, jamais
   absolus : aucune règle ne vaut pour toutes les cliniques.
2. Ce que disent nos relevés : comptage, dans les libellés publiés par les
   cliniques, des mentions qui précisent le contenu du tarif (consultation
   comprise, anesthésie, poids, cliché, I-CAD…). Une ligne n'est affichée que
   si au moins trois cliniques la justifient, et le nombre total de cliniques
   comparées est rappelé pour que le lecteur juge le poids de chaque mention.

Rien n'est écrit en dur dans la partie 2 : elle change avec les relevés.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from regles_tarifs import premier_par_acte

MINIMUM = 3

with open(Path(__file__).parent.parent / 'data' / 'couverture_actes.json', encoding='utf-8') as _f:
    TEXTES = {k: v for k, v in json.load(_f).items() if not k.startswith('_')}

# Mentions cherchées dans les libellés, par acte. (motif, phrase) : la phrase
# reçoit le nombre de cliniques concernées.
_MENTIONS: dict[str, list[tuple[str, str]]] = {
    'consultation': [
        (r'\bnac\b|lapin|rongeur|furet', "{n} tarifs visent les NAC (lapins, rongeurs, furets) ; le prix de la consultation d'un chien ou d'un chat peut différer."),
        (r'suivi|contr[ôo]le', "{n} grilles distinguent une consultation de suivi, moins chère."),
    ],
    'consultation-urgence': [
        (r'nuit|f[ée]ri|dimanche|week', "{n} tarifs précisent la tranche horaire (nuit, dimanche, jours fériés) ; le prix de jour est souvent différent."),
        (r'sans (rdv|rendez)', "{n} grilles appliquent ce tarif à toute visite sans rendez-vous, même en journée."),
    ],
    'castration-chien': [
        (r'poids|kg|taille|gabarit', "{n} cliniques affichent un prix selon le poids ; le montant comparé ici est celui du plus petit gabarit."),
        (r'anesth', "{n} libellés mentionnent l'anesthésie (comprise ou non : la fiche le précise)."),
    ],
    'sterilisation-chienne': [
        (r'poids|kg|taille|gabarit', "{n} cliniques affichent un prix selon le poids ; le montant comparé ici est celui du plus petit gabarit."),
        (r'hyst[ée]r', "{n} grilles nomment une ovario-hystérectomie, intervention plus longue que l'ovariectomie."),
        (r'anesth', "{n} libellés mentionnent l'anesthésie (comprise ou non : la fiche le précise)."),
    ],
    'castration-chat': [
        (r'anesth', "{n} libellés mentionnent l'anesthésie (comprise ou non : la fiche le précise)."),
        (r'puce|identif', "{n} grilles proposent un forfait castration et identification."),
    ],
    'sterilisation-chatte': [
        (r'anesth', "{n} libellés mentionnent l'anesthésie (comprise ou non : la fiche le précise)."),
        (r'hyst[ée]r', "{n} grilles nomment une ovario-hystérectomie."),
        (r'puce|identif', "{n} grilles proposent un forfait stérilisation et identification."),
    ],
    'vaccination-chien': [
        (r'consult', "{n} cliniques parlent de « consultation vaccinale » : l'examen clinique est compris dans ce prix."),
        (r'\brage\b|\bR\b', "{n} libellés mentionnent la rage (comprise, en option ou exclue : la fiche le dit)."),
        (r'toux|chenil|\bkc\b|\bbb\b', "{n} tarifs incluent la toux du chenil."),
        (r'chiot|primo', "{n} grilles distinguent la primovaccination du chiot."),
    ],
    'vaccination-chat': [
        (r'consult', "{n} cliniques parlent de « consultation vaccinale » : l'examen clinique est compris dans ce prix."),
        (r"leucose|felv|tcl|\bl\b(?!['\u2019])", "{n} tarifs incluent la leucose."),
        (r'\brage\b', "{n} libellés mentionnent la rage."),
        (r'int[ée]rieur|appartement|sort', "{n} grilles distinguent le chat d'intérieur du chat qui sort."),
    ],
    'detartrage-chien': [
        (r'anesth', "{n} libellés mentionnent l'anesthésie (comprise ou non : la fiche le précise)."),
        (r'poids|kg|taille', "{n} cliniques affichent un prix selon le poids."),
        (r'poliss', "{n} grilles précisent que le polissage est compris."),
        (r'extract', "{n} grilles distinguent les extractions, facturées en plus."),
    ],
    'detartrage-chat': [
        (r'anesth', "{n} libellés mentionnent l'anesthésie (comprise ou non : la fiche le précise)."),
        (r'poliss', "{n} grilles précisent que le polissage est compris."),
        (r'extract', "{n} grilles distinguent les extractions, facturées en plus."),
    ],
    'puce-electronique': [
        (r'i-?cad|fichier|enregistr', "{n} libellés nomment l'enregistrement I-CAD (compris ou facturé à part : la fiche le dit)."),
        (r'consult|visite', "{n} grilles précisent si la consultation est comprise."),
        (r'passeport', "{n} grilles associent le passeport."),
    ],
    'radio-veterinaire': [
        (r'clich|incidence|\b1 radio|premi', "{n} tarifs sont donnés par cliché ; un examen en demande souvent deux."),
        (r'thorax|abdo|bassin|hanche', "{n} grilles distinguent la zone radiographiée."),
        (r's[ée]dation|anesth|tranquil', "{n} libellés mentionnent une sédation."),
    ],
    'echographie': [
        (r'abdo', "{n} tarifs portent explicitement sur l'abdomen."),
        (r'compl[eè]t', "{n} grilles distinguent l'échographie abdominale complète d'un examen ciblé."),
        (r'cardi|c[œoe]ur', "{n} grilles affichent aussi une échographie cardiaque, à un autre prix."),
        (r'sp[ée]cialis|r[ée]f[ée]r|externe|intervenant', "{n} cliniques précisent que l'examen est fait par un spécialiste ou un intervenant extérieur."),
    ],
    'bilan-sanguin': [
        (r'pr[ée]-?anesth', "{n} tarifs correspondent à un bilan préanesthésique, plus court qu'un bilan complet."),
        (r'\bnf\b|num[ée]ration|formule', "{n} grilles nomment la numération-formule."),
        (r'biochim|param', "{n} grilles nomment les paramètres biochimiques analysés."),
        (r'pr[ée]l[èe]vement|prise de sang|\bps\b', "{n} grilles précisent si la prise de sang est comprise."),
    ],
    'garde-veterinaire': [],
}


def _libelles(acte_id: str, tarifs: list) -> list[str]:
    out = []
    for c in tarifs:
        if c.get('statut') != 'ok':
            continue
        t = premier_par_acte(c.get('tarifs', [])).get(acte_id)
        if t:
            out.append(t.get('libelle_brut', ''))
    return out


def couverture(acte_id: str, tarifs: list) -> dict | None:
    """Bloc complet pour la page nationale ; None si aucun texte rédigé."""
    texte = TEXTES.get(acte_id)
    if not texte:
        return None
    libs = _libelles(acte_id, tarifs)
    releves = []
    for motif, phrase in _MENTIONS.get(acte_id, []):
        n = sum(1 for l in libs if re.search(motif, l, re.I))
        if n >= MINIMUM:
            releves.append(phrase.format(n=n))
    return {'comprend': texte['comprend'], 'exclut': texte['exclut'], 'conseil': texte.get('conseil', ''),
            'releves': releves, 'n': len(libs)}
