"""
outil_devis.py : données du vérificateur de devis et du partage de facture
=========================================================================
Deux pages partagent le même outil (gabarits/outil_devis.html, static/js/devis.js) :
- /verifier-mon-devis/ : le propriétaire saisit les lignes d'un devis ; chaque
  ligne est comparée, dans son navigateur, aux prix publiés par les cliniques ;
- /partager-ma-facture/ : même saisie pour une facture déjà payée, avec le
  partage des prix mis en avant.

Rien n'est envoyé au site pendant la comparaison. Seul le bouton « Partager »
envoie les lignes, avec la clinique et l'accord explicite du propriétaire, à
/api/signalement : elles suivent alors le circuit des prix déclarés
(contributions.py), avec la nature « devis » ou « paye ».

Ce module prépare :
- les chiffres de chaque acte (médiane, moitié centrale, extrêmes, prix du
  petit et du très grand chien), insérés dans la page ;
- la liste des cliniques référencées, pour choisir la sienne
  (/donnees/cliniques.json, chargée seulement quand on la cherche).
"""
from __future__ import annotations

import json

import couverture_actes
import poids_chien
import types_actes
from contributions import cle_clinique
from regles_tarifs import stats_acte

CONDITIONS = ('Base de données protégée (CPI, art. L. 342-1 et L. 342-2). Extraction interdite ; '
              'citation ponctuelle avec lien bienvenue : https://vetotarifs.fr/mentions-legales/#base-de-donnees')


def donnees_outil(actes: list[dict], tarifs: list) -> dict:
    """Chiffres et conseils par acte, pour la comparaison faite dans le navigateur."""
    out = []
    for a in actes:
        if a.get('sans_tarif'):
            continue
        st = stats_acte(a['id'], tarifs)
        if not st['n']:
            continue
        texte = couverture_actes.TEXTES.get(a['id'], {})
        pr = poids_chien.stats_poids(a['id'], tarifs)
        ty = types_actes.prix_par_type(a['id'], tarifs)
        out.append({
            'id': a['id'], 'libelle': a['libelle_long'], 'especes': a.get('especes', []),
            'n': st['n'], 'med': st['med'], 'q1': st['q1'], 'q3': st['q3'],
            'min': st['min'], 'max': st['max'], 'medOk': st['med_ok'],
            'exclut': texte.get('exclut', [])[:3], 'conseil': texte.get('conseil', ''),
            **({'poids': [{'kg': l['kg'], 'libelle': l['libelle'], 'med': l['med'],
                           'q1': l['q1'], 'q3': l['q3']} for l in pr['lignes']]} if pr else {}),
            # Repères par type d'examen (échographie : abdominale, cardiaque…)
            **({'types': [{'nom': t['nom'], 'med': t['med']} for t in ty['types']]} if ty else {}),
        })
    return {'actes': out}


def cliniques_json(cliniques: list[dict]) -> str:
    """
    Toutes les cliniques référencées : clé de fiche, nom, commune, code postal,
    position arrondie (environ 10 m). Sert à choisir sa clinique et à comparer
    avec les cliniques voisines.
    """
    lignes = []
    for c in cliniques:
        if not c.get('lat') or not c.get('nom'):
            continue
        lignes.append([cle_clinique(c), c['nom'], c.get('ville', ''), c.get('code_postal', ''),
                       round(c['lat'], 4), round(c['lon'], 4)])
    lignes.sort(key=lambda x: (x[2], x[1]))
    doc = {'source': 'https://vetotarifs.fr', 'conditions': CONDITIONS,
           'champs': ['cle', 'nom', 'commune', 'code_postal', 'lat', 'lon'], 'v': lignes}
    return json.dumps(doc, ensure_ascii=False, separators=(',', ':'))
