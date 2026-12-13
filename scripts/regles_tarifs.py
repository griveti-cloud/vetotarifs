"""
regles_tarifs.py — Règles de publication des prix et calendrier des relevés
===========================================================================
Module partagé par l'actualisation mensuelle (actualiser_tarifs.py) et par
les deux générateurs. Aucune dépendance réseau : tout se teste hors ligne.

Trois responsabilités :
  1. Écarter les prix douteux avant publication (les cinq règles annoncées
     sur la page « Notre méthode », plus un plafond pour les ajouts).
  2. Fusionner un nouveau relevé avec les prix déjà publiés, sans jamais
     laisser une erreur de lecture remplacer un prix crédible.
  3. Dater honnêtement : chaque prix porte la date à laquelle il a été vu
     pour la dernière fois sur le site de la clinique (date_releve) et celle
     à laquelle sa valeur a changé (date_modif). Les pages affichent ces
     dates, jamais la date de construction du site.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

MOIS_FR = ['', 'janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet',
           'août', 'septembre', 'octobre', 'novembre', 'décembre']

# Un prix non revu sur le site de la clinique depuis ce délai n'est plus
# affiché : il a pu changer sans que nous le sachions.
JOURS_VALIDITE = 365

# Relu chaque mois, un prix a d'ordinaire moins de deux mois. Au-delà de six
# mois sans nouvelle lecture (site en panne, page déplacée), il reste affiché
# jusqu'à JOURS_VALIDITE, mais avec la mention « à confirmer » : le visiteur
# sait qu'il doit appeler la clinique avant de compter dessus.
JOURS_A_CONFIRMER = 183

# Variation admise d'un relevé à l'autre pour un même acte d'une même
# clinique. Une revalorisation annuelle dépasse rarement quelques dizaines de
# pour cent ; au-delà de +50 % ou de -33 %, l'écart vient plus probablement
# d'une erreur de lecture (autre ligne du tableau, seuil de poids) : l'ancien
# prix est conservé et l'écart signalé dans le rapport.
RATIO_VARIATION_MAX = 1.5

# En dessous de cinq prix, une médiane ne dit presque rien (deux prix sur
# trois font la « médiane » d'une petite ville) : on montre alors les prix
# observés et leur nombre, sans médiane ni moitié centrale.
SEUIL_MEDIANE = 5

# Bornes relatives à la médiane nationale de l'acte. La borne basse est la
# règle « quart de la médiane » de la page méthode ; la borne haute protège
# les ajouts automatiques (aucun prix publié ne dépasse aujourd'hui 4 fois
# la médiane de son acte).
FACTEUR_MEDIANE = 4

# Libellé qui s'arrête sur un mot de liaison : le montant lu n'est pas le
# prix de l'acte (« Remise immédiate jusqu'à 14 € »). La règle écarte aussi
# les prix « à partir de » : un plancher, souvent pour le plus petit animal,
# tirerait les fourchettes vers le bas. C'est le choix fait pour la base de
# septembre 2026 ; « dès 60 € » y a été conservé, « dès » n'est donc pas listé.
_LIAISON = re.compile(
    r"(?:^|\s)(?:de|du|des|d['’]|à|a|au|aux|pour|par|et|ou|en|sur|avec|sans|"
    r"le|la|les|l['’]|un|une|jusqu['’]à|entre|moins|plus|que|selon)$", re.I)
# Fragment de numéro de téléphone dans le libellé.
_TELEPHONE = re.compile(r'(?:\d{2}[ .]){2,}\d{2}|\bt[ée]l\b|t[ée]l[ée]phone', re.I)

# Ajouts automatiques : plus prudents que la publication d'origine, relue à la
# main. Le premier essai mensuel a montré ce que l'extraction rattache à tort
# à un acte courant : une consultation de comportement classée consultation,
# un supplément de jour férié classé urgence. Ces libellés ne sont jamais
# publiés automatiquement, ni en ajout ni en remplacement.
_LIBELLES_EXCLUS = re.compile(
    r'comportement|ost[ée]opath|acupunct|hom[ée]opath|physioth|r[ée][ée]ducation|'
    r'sp[ée]cialis|r[ée]f[ée]r[ée]|domicile|d[ée]placement|kilom|\bkm\b|'
    r'suppl[ée]ment|\bsuppl?\b|majoration|hospitalisation|par jour|/\s*jour|'
    r'\bnac\b|lapin|furet|rongeur|oiseau|reptile|[ée]quin|cheval|chevaux|bovin|ovin|caprin',
    re.I)
# Bornes des ajouts, relatives à la médiane de l'acte : les prix publiés
# aujourd'hui vont de 0,33 à 3,9 fois la médiane, les ajouts automatiques
# restent dans [0,4 ; 3].
BORNES_AJOUT = (0.4, 3.0)
# Un libellé qui cite plusieurs actes (« Imagerie : radiographie,
# échographie… 50 € ») ne dit pas à quel acte le montant appartient.
_FAMILLES_ACTES = [re.compile(m, re.I) for m in (
    r'radio', r'[ée]chograph', r'vaccin', r'castration', r'st[ée]rilis|ovari',
    r'd[ée]tartrage', r'identification|puce|transpondeur', r'bilan|prise de sang|analyse')]


# ── Règles de publication ─────────────────────────────────────────────────────

def motif_rejet(tarif: dict, medianes: dict[str, int]) -> Optional[str]:
    """Raison d'écarter un prix, ou None s'il est publiable."""
    lib = (tarif.get('libelle_brut') or '').strip().rstrip(' :')
    bas, haut = tarif.get('prix_bas'), tarif.get('prix_haut')
    if not isinstance(bas, int) or bas <= 0:
        return 'montant illisible'
    if _LIAISON.search(lib):
        return 'libellé interrompu'
    if any(v and 1990 <= v <= 2040 for v in (bas, haut)):
        return 'millésime'
    if _TELEPHONE.search(lib):
        return 'numéro de téléphone'
    med = medianes.get(tarif.get('acte_id') or '')
    if med:
        if bas * FACTEUR_MEDIANE < med:
            return 'fragmentaire (moins du quart de la médiane)'
        if bas > med * FACTEUR_MEDIANE:
            return 'hors échelle (plus de 4 fois la médiane)'
    return None


def motif_rejet_automatique(tarif: dict, medianes: dict[str, int],
                            ajout: bool) -> Optional[str]:
    """
    Raison de ne pas publier sans relecture un prix lu automatiquement.
    `ajout` : l'acte n'avait encore aucun prix publié pour cette clinique.
    """
    motif = motif_rejet(tarif, medianes)
    if motif:
        return motif
    if _LIBELLES_EXCLUS.search(tarif.get('libelle_brut') or ''):
        return 'libellé hors acte courant'
    if ajout and sum(1 for f in _FAMILLES_ACTES if f.search(tarif.get('libelle_brut') or '')) > 1:
        return 'libellé citant plusieurs actes'
    med = medianes.get(tarif.get('acte_id') or '')
    if ajout and med:
        bas, haut = BORNES_AJOUT
        if not bas * med <= tarif['prix_bas'] <= haut * med:
            return f"ajout hors de [{bas} ; {haut}] fois la médiane"
    return None


def premier_par_acte(tarifs: list[dict]) -> dict[str, dict]:
    """Premier prix de chaque acte : la règle que suivent les générateurs."""
    vus: dict[str, dict] = {}
    for t in tarifs:
        a = t.get('acte_id')
        if a and a not in vus:
            vus[a] = t
    return vus


def medianes_par_acte(cliniques: list[dict]) -> dict[str, int]:
    """Médiane nationale des prix publiés, acte par acte."""
    prix: dict[str, list[int]] = {}
    for c in cliniques:
        for a, t in premier_par_acte(c.get('tarifs', [])).items():
            prix.setdefault(a, []).append(t['prix_bas'])
    return {a: sorted(v)[len(v) // 2] for a, v in prix.items() if v}


def stats_acte(acte_id: str, tarifs: list) -> dict:
    """
    Fourchette nationale pour un acte. Partagée par la page nationale de l'acte
    et la ligne « En France » des pages ville : les deux affichent les mêmes
    chiffres.
    """
    prix = []
    for c in tarifs:
        if c.get('statut') != 'ok':
            continue
        for t in c.get('tarifs', []):
            if t.get('acte_id') == acte_id:
                prix.append(t['prix_bas'])
                break
    if not prix:
        return {'n': 0, 'min': 0, 'max': 0, 'med': 0, 'q1': 0, 'q3': 0, 'med_ok': False}
    tri = sorted(prix)
    n = len(tri)
    med = tri[n // 2] if n % 2 else (tri[n // 2 - 1] + tri[n // 2]) // 2
    q1, q3 = quartiles(tri)
    return {'n': n, 'min': min(tri), 'max': max(tri), 'med': med, 'q1': q1, 'q3': q3,
            'med_ok': n >= SEUIL_MEDIANE}


def quartiles(valeurs: list) -> tuple[int, int]:
    """
    Premier et troisième quartiles, pris parmi les prix relevés (même calcul
    que statistiques.quartiles, qui sert à « L'essentiel » et au baromètre) :
    la moitié des prix se situe entre les deux. (0, 0) sous SEUIL_MEDIANE.
    """
    if len(valeurs) < SEUIL_MEDIANE:
        return 0, 0
    t = sorted(valeurs)
    n = len(t)
    return t[max(0, (n + 1) // 4 - 1)], t[min(n - 1, (3 * (n + 1)) // 4 - 1)]


# ── Fusion d'un nouveau relevé ────────────────────────────────────────────────

def _cle_prix(t: dict) -> tuple:
    return (t.get('prix_bas'), t.get('prix_haut'), bool(t.get('a_partir_de')))


def _details(n: dict) -> dict:
    """Ce que le nouveau relevé dit en plus du montant : prix plancher, grille par poids."""
    return {**({'a_partir_de': True} if n.get('a_partir_de') else {}),
            **({'tranches': n['tranches']} if n.get('tranches') else {})}


def _sans_details(t: dict) -> dict:
    return {k: v for k, v in t.items() if k not in ('a_partir_de', 'tranches')}


def fusionner_clinique(anciens: list[dict], extraits: Optional[list[dict]],
                       medianes: dict[str, int], jour: str) -> tuple[list[dict], list[dict]]:
    """
    Fusionne les prix publiés d'une clinique avec un nouveau relevé.

    `extraits` vaut None quand la page n'a pas pu être lue : les prix et leurs
    dates ne changent pas, mais ils sont marqués « non retrouvés », comme un prix
    absent de la page ou contredit par un montant très différent (compteur
    CLE_NON_RETROUVE, remis à zéro dès que la page confirme ou modifie le prix).
    Un prix n'est jamais supprimé ici : son âge et ce compteur, appréciés à la
    génération, le font passer « à confirmer » puis le retirent.

    Retourne (tarifs fusionnés, événements pour le rapport).
    """
    evenements: list[dict] = []
    def non_retrouve(t: dict) -> dict:
        return {**t, CLE_NON_RETROUVE: t.get(CLE_NON_RETROUVE, 0) + 1} if t.get('acte_id') else t
    if extraits is None:
        # Page introuvable ou illisible : les prix ne sont pas confirmés
        return [non_retrouve(t) for t in anciens], [{'type': 'injoignable'}]

    anciens_actes = premier_par_acte(anciens)
    nouveaux: dict[str, dict] = {}
    for a, t in premier_par_acte(extraits).items():
        motif = motif_rejet_automatique(t, medianes, ajout=a not in anciens_actes)
        if motif:
            evenements.append({'type': 'rejeté', 'acte': a, 'prix': t.get('prix_bas'),
                               'motif': motif})
        else:
            nouveaux[a] = t

    resultat: list[dict] = []
    for t in anciens:
        a = t.get('acte_id')
        if not a or anciens_actes.get(a) is not t:
            resultat.append(t)          # libellés non rattachés : inchangés
            continue
        n = nouveaux.get(a)
        if n is None:
            evenements.append({'type': 'absent', 'acte': a, 'prix': t['prix_bas']})
            resultat.append(non_retrouve(t))
            continue
        brut = t                                   # compteur conservé si l'écart est suspect
        t = {k: v for k, v in t.items() if k != CLE_NON_RETROUVE}
        if _cle_prix(n) == _cle_prix(t):
            # Montant inchangé : la grille par poids suit la page si elle est lue
            garde = t if not n.get('tranches') else {**t, 'tranches': n['tranches']}
            resultat.append(dict(garde, date_releve=jour))
            evenements.append({'type': 'confirmé', 'acte': a, 'prix': t['prix_bas']})
            continue
        ratio = n['prix_bas'] / t['prix_bas']
        if 1 / RATIO_VARIATION_MAX <= ratio <= RATIO_VARIATION_MAX:
            resultat.append({**_sans_details(t), 'libelle_brut': n.get('libelle_brut', t.get('libelle_brut')),
                             'prix_bas': n['prix_bas'], 'prix_haut': n.get('prix_haut'),
                             'source_extraction': n.get('source_extraction', t.get('source_extraction')),
                             'date_releve': jour, 'date_modif': jour, **_details(n)})
            evenements.append({'type': 'modifié', 'acte': a, 'ancien': t['prix_bas'],
                               'nouveau': n['prix_bas']})
        else:
            resultat.append(non_retrouve(brut))
            evenements.append({'type': 'écart suspect', 'acte': a, 'ancien': t['prix_bas'],
                               'nouveau': n['prix_bas']})

    for a, n in nouveaux.items():
        if a not in anciens_actes:
            resultat.append({'libelle_brut': n.get('libelle_brut', ''), 'acte_id': a,
                             'prix_bas': n['prix_bas'], 'prix_haut': n.get('prix_haut'),
                             'source_extraction': n.get('source_extraction', ''),
                             'date_releve': jour, 'date_modif': jour, **_details(n)})
            evenements.append({'type': 'ajouté', 'acte': a, 'prix': n['prix_bas']})
    return resultat, evenements


# ── Validité et dates ─────────────────────────────────────────────────────────

# Relevés mensuels consécutifs où la page de la clinique ne confirme plus un prix
# (page introuvable, prix absent, ou montant très différent) : au premier, le
# prix passe « à confirmer » ; au deuxième, il est retiré. Audit du 13/12/2026 :
# des prix contredits par leur source restaient affichés jusqu'à six mois.
CLE_NON_RETROUVE = 'non_retrouve'
RELEVES_AVANT_RETRAIT = 2


def tarif_valide(t: dict, aujourd: date) -> bool:
    """Un prix reste affiché tant qu'il a été revu depuis moins d'un an et que sa source le confirme."""
    d = t.get('date_releve')
    if not d or t.get(CLE_NON_RETROUVE, 0) >= RELEVES_AVANT_RETRAIT:
        return False
    return date.fromisoformat(d) >= aujourd - timedelta(days=JOURS_VALIDITE)


def a_confirmer_tarif(t: dict, aujourd: Optional[date] = None) -> bool:
    """Vrai si le prix n'a pas été revu depuis six mois, ou si sa source ne l'a pas confirmé au dernier relevé."""
    return bool(t.get(CLE_NON_RETROUVE)) or a_confirmer(t.get('date_releve'), aujourd)


def a_confirmer(date_releve: Optional[str], aujourd: Optional[date] = None) -> bool:
    """Vrai si le prix n'a pas été revu sur le site de la clinique depuis plus de six mois."""
    if not date_releve:
        return False
    aujourd = aujourd or date.today()
    return date.fromisoformat(date_releve[:10]) < aujourd - timedelta(days=JOURS_A_CONFIRMER)


# Le comparateur porte sur les chiens et les chats. Un cabinet réservé aux
# chevaux publiait « échographie 36 € » (gestation de jument) : classé premier
# prix de France pour l'échographie du chien et du chat.
_HORS_CHAMP = re.compile(r'v[ée]t[ée]rinaire [ée]quin|cabinet [ée]quin|clinique [ée]quine|'
                         r'v[ée]to?[ -]?[ée]quin|maveto-equine|veterinaire-equin', re.I)


# Prix réservés aux NAC (lapins, furets, rongeurs…) : le site compare les prix
# du chien et du chat. Audit du 13/12/2026 : 9 prix (« Consultation NAC »,
# « Consultation lapin, lièvre », « Puce furet ») entraient dans les médianes,
# dont un « meilleur prix » de consultation près de Lyon. Un libellé qui cite
# aussi le chien ou le chat (« Consultation chien / chat / NAC ») reste comparé.
_NAC = re.compile(r"\bnac\b|lapin|li[èe]vre|furet|rongeur|cochon d.inde|mammif[èe]re|oiseau|reptile|exotique", re.I)
_CHIEN_CHAT = re.compile(r"chien|chat|chiot|chaton|canin|f[ée]lin", re.I)


def reserve_nac(t: dict) -> bool:
    """Vrai pour un prix réservé aux NAC : ni affiché ni compté."""
    lib = t.get('libelle_brut', '') or ''
    return bool(_NAC.search(lib)) and not _CHIEN_CHAT.search(lib)


def hors_champ(clinique: dict) -> bool:
    """Vrai pour un cabinet réservé aux chevaux : ni listé, ni compté dans les prix."""
    return bool(_HORS_CHAMP.search(f"{clinique.get('nom', '')} {clinique.get('site', '')}"))


# Actes faits sous anesthésie générale, dont le prix publié ne dit pas toujours
# s'il la comprend. « Détartrage chat (hors anesthésie et gestion de la
# douleur) 63 € » était le détartrage le moins cher de France, devant des prix
# « AG incluse » : un prix sans l'anesthésie n'entre dans aucune comparaison.
# Il reste affiché sur la fiche de sa clinique, avec la mention.
# Même défaut en chirurgie : « Castration chien (sans anesthésie) 104 € » et
# « Stérilisation chienne <10 kg (prix ne comprenant pas l'anesthésie) 175 € »
# étaient les minimums nationaux de leur acte.
ACTES_SOUS_ANESTHESIE = ('detartrage-chien', 'detartrage-chat', 'castration-chien',
                         'castration-chat', 'sterilisation-chienne', 'sterilisation-chatte')
# Mention sur chaque fiche et encadré : le détartrage seulement. En chirurgie,
# le prix publié comprend d'ordinaire l'anesthésie ; seule l'exclusion explicite
# compte.
ACTES_MENTION_ANESTHESIE = ('detartrage-chien', 'detartrage-chat')
_ANESTH = r"(?:anesth[ée]si\w*|narcose|\bag\b)"
_ANESTHESIE_EXCLUE = re.compile(
    rf"(?:hors|sans|non\s+compris\w*|en\s+sus\s+de|ne\s+compren\w*\s+pas)\W+(?:l'|de\s+l'|d')?\s*{_ANESTH}"
    rf"|{_ANESTH}\s+(?:non\s+compris\w*|en\s+sus|en\s+plus|en\s+suppl[ée]ment|factur[ée]\w*\s+en\s+plus)", re.I)
_ANESTHESIE_COMPRISE = re.compile(
    rf"{_ANESTH}\s+(?:g[ée]n[ée]rale\s+)?(?:inclus\w*|compris\w*)|(?:sous|avec)\s+{_ANESTH}", re.I)


def anesthesie(acte_id: str, libelle: str) -> Optional[str]:
    """
    Ce que le libellé publié dit de l'anesthésie : 'exclue', 'comprise' ou
    'non_precisee' ; None pour un acte hors ACTES_SOUS_ANESTHESIE. « Sous
    anesthésie » vaut « comprise » : le prix est celui de l'acte fait ainsi.
    """
    if acte_id not in ACTES_SOUS_ANESTHESIE:
        return None
    if _ANESTHESIE_EXCLUE.search(libelle or ''):
        return 'exclue'
    if _ANESTHESIE_COMPRISE.search(libelle or ''):
        return 'comprise'
    return 'non_precisee'


def mention_anesthesie(acte_id: str, libelle: str) -> Optional[str]:
    """Statut affiché sur la fiche : seulement pour ACTES_MENTION_ANESTHESIE."""
    return anesthesie(acte_id, libelle) if acte_id in ACTES_MENTION_ANESTHESIE else None


# Examens d'une autre nature que l'acte comparé (audit du 13/12/2026) :
# l'échographie de gestation (36 € au plus bas) tirait la fourchette de
# l'échographie diagnostique ; un test de leucose seul n'est pas le test
# combiné FIV et FeLV. Affichés sur la fiche, hors comparaison.
_A_PART = {
    'echographie': re.compile(r'gestation|gyn[ée]co', re.I),
    'test-fiv-felv': None,   # voir examen_a_part : exige FIV ou sida
}


def examen_a_part(t: dict) -> bool:
    """Vrai si le libellé décrit un examen différent de celui que l'acte compare."""
    a, lib = t.get('acte_id', ''), t.get('libelle_brut', '') or ''
    if a == 'test-fiv-felv':
        return not re.search(r'fiv|sida', lib, re.I)
    m = _A_PART.get(a)
    # « Échographie abdominale (hors diagnostic de gestation) » reste comparée
    return bool(m and m.search(lib)) and not re.search(r'abdo', lib, re.I)


def comparable(t: dict) -> bool:
    """
    Faux pour un prix publié sans l'anesthésie que l'acte exige, et pour un
    prix plancher (« à partir de 250 € ») : le prix réel est inconnu, il
    tirerait la médiane et le classement vers le bas.
    """
    if t.get('a_partir_de') or examen_a_part(t):
        return False
    return anesthesie(t.get('acte_id', ''), t.get('libelle_brut', '')) != 'exclue'


def motif_non_compare(t: dict) -> str:
    """'a_partir_de', 'examen_a_part' ou 'hors_anesthesie' : la mention affichée sur la fiche."""
    if t.get('a_partir_de'):
        return 'a_partir_de'
    return 'examen_a_part' if examen_a_part(t) else 'hors_anesthesie'


# ── Prix signalés comme erronés ───────────────────────────────────────────────
# Lien « Prix erroné ? » des fiches (functions/api/erreur.js, scripts/erreurs.py).
# Un prix visé par un signalement en attente, ou retiré après vérification, est
# masqué partout : fiche, médianes, classements, listes nationales. Le masque
# porte sur le montant signalé : si la clinique change son prix, le nouveau
# s'affiche sans attendre.
FICHIER_ERREURS = Path(os.environ.get('VETO_ERREURS',
                                      Path(__file__).resolve().parent.parent / 'data' / 'erreurs_signalees.json'))
STATUTS_MASQUES = ('en_attente', 'retire')
_masques: Optional[set] = None


def cle_fiche(clinique: dict) -> str:
    """Clé d'une fiche, identique à contributions.cle_clinique : « o » + OSM, sinon « g » + Google."""
    return f"o{clinique['osm_id']}" if clinique.get('osm_id') else f"g{clinique.get('place_id')}"


def charger_masques(chemin: Path = FICHIER_ERREURS) -> set[tuple[str, str, int]]:
    """(clé de fiche, acte, prix) des prix masqués d'après les signalements."""
    try:
        liste = json.loads(Path(chemin).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return set()
    return {(e['clinique'], e['acte'], e['prix']) for e in liste
            if e.get('statut') in STATUTS_MASQUES and e.get('clinique') and e.get('acte')}


def definir_masques(masques: Optional[set]) -> None:
    """Remplace les masques (essais) ; None les relit dans le fichier au prochain appel."""
    global _masques
    _masques = masques


def masque(clinique: dict, t: dict) -> bool:
    """Vrai si ce prix de cette clinique est masqué par un signalement."""
    global _masques
    if _masques is None:
        _masques = charger_masques()
    return bool(_masques) and (cle_fiche(clinique), t.get('acte_id'), t.get('prix_bas')) in _masques


def tarifs_affichables(clinique: dict, aujourd: date) -> list[dict]:
    """
    Prix d'une clinique encore assez récents pour être publiés et comparables :
    ce sont eux qui font les fourchettes, médianes, classements et titres.
    """
    if hors_champ(clinique):
        return []
    return [t for t in clinique.get('tarifs', [])
            if tarif_valide(t, aujourd) and comparable(t) and not masque(clinique, t) and not reserve_nac(t)]


def tarifs_non_compares(clinique: dict, aujourd: date) -> list[dict]:
    """Prix récents mais non comparables (hors anesthésie) : fiche de la clinique seulement."""
    if hors_champ(clinique):
        return []
    return [t for t in clinique.get('tarifs', [])
            if tarif_valide(t, aujourd) and not comparable(t) and not masque(clinique, t) and not reserve_nac(t)]


def bilan_anesthesie(acte_id: str, cliniques: list[dict], aujourd: date) -> dict:
    """Combien de prix publiés disent l'anesthésie comprise, exclue ou rien (premier prix de l'acte)."""
    n = {'comprise': 0, 'exclue': 0, 'non_precisee': 0}
    for c in cliniques:
        if hors_champ(c):
            continue
        t = next((t for t in c.get('tarifs', []) if t.get('acte_id') == acte_id
                  and tarif_valide(t, aujourd) and not masque(c, t)), None)
        if t:
            n[anesthesie(acte_id, t.get('libelle_brut', ''))] += 1
    n['total'] = sum(n.values())
    return n


def date_fr(iso: str) -> str:
    """'2026-09-05' → '5 septembre 2026' ; le premier du mois s'écrit « 1er »."""
    d = date.fromisoformat(iso)
    jour = '1er' if d.day == 1 else str(d.day)
    return f"{jour} {MOIS_FR[d.month]} {d.year}"


def mois_fr(iso: str) -> str:
    """'2026-09-05' → 'septembre 2026'."""
    d = date.fromisoformat(iso)
    return f"{MOIS_FR[d.month]} {d.year}"


def periode_fr(dates: list[str]) -> str:
    """
    Période couverte par un ensemble de relevés, prête à suivre « relevés » :
    « en septembre 2026 », « entre août et septembre 2026 »,
    « entre décembre 2026 et janvier 2027 ». Chaîne vide sans date.
    """
    ds = sorted(date.fromisoformat(d) for d in dates if d)
    if not ds:
        return ''
    a, b = ds[0], ds[-1]
    if (a.year, a.month) == (b.year, b.month):
        return f"en {MOIS_FR[a.month]} {a.year}"
    if a.year == b.year:
        return f"entre {MOIS_FR[a.month]} et {MOIS_FR[b.month]} {a.year}"
    return f"entre {MOIS_FR[a.month]} {a.year} et {MOIS_FR[b.month]} {b.year}"
