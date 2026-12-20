"""
collecte_tarifs.py
==================
Collecte les tarifs publiés sur les sites des cliniques vétérinaires.

Stratégie d'extraction (par priorité décroissante) :
1. Tableaux HTML   → structure la plus fiable
2. Listes à puces  → présentation courante sur les sites de cliniques
3. Texte libre     → fallback, qualité moindre

Chaque tarif extrait est normalisé vers un identifiant d'acte connu.
Les données sont sauvegardées dans data/tarifs.json.

Usage :
    python scripts/collecte_tarifs.py --source data/sources_cliniques.json
    python scripts/collecte_tarifs.py --url https://exemple.fr/tarifs --ville Lyon --nom "Ma Clinique"
"""

import argparse
import json
import logging
import re
import time
from datetime import date
from pathlib import Path
from typing import Optional

import requests
from bs4 import BeautifulSoup

import poids_chien

# ── Configuration ──────────────────────────────────────────────────────────────

REPERTOIRE_DONNEES = Path(__file__).parent.parent / 'data'

EN_TETE_HTTP = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
    'Accept-Language': 'fr-FR,fr;q=0.9',
    'Accept': 'text/html,application/xhtml+xml',
}

DELAI_ENTRE_REQUETES = 1.5  # secondes — politesse envers les serveurs

# Correspondance libellé brut → identifiant d'acte normalisé
PATTERNS_ACTES: dict[str, list[str]] = {
    'consultation':          [r'consultation(?!\s+(?:vaccin|urgence|spécial|dermato|cardio|ophtalmo))'],
    'consultation-urgence':  [r'urgence', r'garde.*nuit', r'nuit.*garde', r'consultation.*nuit'],
    'castration-chat':       [r'castration.*chat', r'chat.*mâle.*castr', r'castr.*chat(?!te)'],
    'sterilisation-chatte':  [r'ovariectomie.*chat', r'stéril.*chatte', r'steril.*chatte', r'chat.*femelle.*stéril'],
    'castration-chien':      [r'castration.*chien', r'chien.*mâle.*castr', r'castr.*chien(?!ne)'],
    'sterilisation-chienne': [r'ovariectomie.*chien', r'stéril.*chienne', r'steril.*chienne', r'ovario.*chien'],
    'vaccination-chien':     [r'vaccin.*chien', r'chien.*vaccin', r'vaccination.*chien'],
    'vaccination-chat':      [r'vaccin.*chat', r'chat.*vaccin', r'vaccination.*chat'],
    'detartrage-chien':      [r'détartrage.*chien', r'detartrage.*chien', r'chien.*détartrage'],
    'detartrage-chat':       [r'détartrage.*chat', r'detartrage.*chat', r'chat.*détartrage'],
    'puce-electronique':     [r'puce électronique', r'identification', r'transpondeur', r'tatouage'],
    'radio-veterinaire':     [r'radiograph', r'radio\b'],
    'echographie':           [r'échograph', r'echograph'],
    'bilan-sanguin':         [r'bilan sanguin', r'analyses? sanguine'],
    # Actes nationaux (pas de pages ville) : vaccin contre la rage seul, passeport seul
    'vaccin-rage':           [r'\brage\b', r'antirabique'],
    'passeport':             [r'passeport'],
    # Dépistage du sida (FIV) et de la leucose (FeLV) du chat : national seulement
    'test-fiv-felv':         [r'(?:test|d[ée]pistage|snap)\W.{0,25}(?:fiv|felv|leucose|sida)',
                              r'(?:fiv|felv)\W.{0,12}(?:test|d[ée]pistage)'],
}

# Un libellé qui contient aussi l'un de ces mots est un forfait ou une autre
# prestation : il n'est pas rattaché à l'acte.
EXCLUSIONS_ACTES: dict[str, str] = {
    'vaccin-rage': r'chppi|chpl|\bl4\b|\bl\b|typhus|coryza|leucose|felv|\btc\b|carr[ée]|h[ée]patite|parvo|'
                   r'lepto|chenil|\bkc\b|\+/-|\+ ?/|sans|hors|passeport|titrage|s[ée]rologie|certificat|chiot|chaton|'
                   r'primo|lapin|furet|myxo|rappel|consultation vaccinale\s*\(|\+|avec|en plus|\bctl\b|\bcrp\b',
    # Rage seule (« Consultation vaccinale rage (chien ou chat) ») : vaccin-rage,
    # pas le vaccin annuel (recherche du 20/12/2026).
    'vaccination-chien': r'^(?!.*(?:sans|avec|\+|annuel|inclu|bilan|examen|chppi|chlppi|chpl|dappi|\bl4\b|carr[ée]|parvo|lepto|h[ée]patite|chenil|piro|leish)).*\brage\b',
    'vaccination-chat':  r'^(?!.*(?:sans|avec|\+|annuel|inclu|int[ée]rieur|ext[ée]rieur|bilan|examen|typhus|thyphus|coryza|leucose|felv|ty-co|\btc|\btcl|\bctl|leucofeligen|chlamyd)).*\brage\b',
    'passeport':   r'vaccin|rage|\bcrp\b|leucose|\btc\b|chppi|identif|puce|\+|certificat|titrage|s[ée]rologie|avec',
    'test-fiv-felv': r'vaccin|castration|st[ée]ril|ovari|pack|forfait|\+|bilan|biochim|lapin|furet|chien\b|'
                     r'coronavirus|pif\b|giardia|parvo',
}

# Montant, ou fourchette dont la borne haute est suivie de « € ». Les
# décimales sont lues avec le montant (« 230,00 à 320,00 € » donnait 230 € ferme,
# la virgule coupant la fourchette), puis arrondies dans extraire_prix.
_NB = r'(\d{2,4})(?:[,.]\d{1,2})?'
PATTERN_MONTANT = re.compile(
    _NB + r'\s*(?:€|euros?\b)?\s*(?:ttc\s*)?(?:[àa–\-]\s*' + _NB + r'\s*(?:€|euros?\b))?', re.I
)
_NB_DETAIL = re.compile(r'(\d{2,4})(?:[,.](\d{1,2}))?')
# « Entre 169 et 277 € »
PATTERN_ENTRE = re.compile(
    r'entre\s+' + _NB + r'\s*(?:€|euros?\b)?\s*(?:ttc\s*)?et\s+' + _NB + r'\s*(?:€|euros?\b)', re.I
)
# Prix plancher : « à partir de 250 € », « dès 250 € ». Affiché sur la fiche de
# la clinique, jamais comparé (regles_tarifs.comparable).
PATTERN_A_PARTIR = re.compile(r'(?:à|a)\s+partir\s+de|\bdès\b|\bminimum\b', re.I)

# ── Journalisation ──────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%H:%M:%S',
)
logger = logging.getLogger(__name__)


# ── Fonctions utilitaires ────────────────────────────────────────────────────────

PATTERN_PARENTHESE = re.compile(r'\([^()]*\d[^()]*\)')
PATTERN_PORTEE = re.compile(r'\bport[ée]es?\b|par\s+(?:chiot|chaton)|/\s*(?:chiot|chaton)\b', re.I)


def detecter_acte(libelle: str) -> Optional[str]:
    """
    Associe un libellé brut à un identifiant d'acte normalisé.
    Retourne None si aucun acte ne correspond.
    """
    libelle_norm = libelle.lower()
    # Tarif de portée (« Portée chien + identification : (35 € + 32 €) / chiot ») :
    # prix par petit d'une portée, souvent avec un vaccin, jamais un acte seul
    if PATTERN_PORTEE.search(libelle_norm):
        return None
    for acte_id, patterns in PATTERNS_ACTES.items():
        for pattern in patterns:
            if re.search(pattern, libelle_norm):
                exclusion = EXCLUSIONS_ACTES.get(acte_id)
                if exclusion and re.search(exclusion, libelle_norm):
                    break
                return acte_id
    return None


def nettoyer_libelle(texte: str) -> str:
    """Nettoie un libellé brut : supprime ponctuation parasite, normalise espaces."""
    texte = re.sub(r'^[\s\-–:·•]+', '', texte)
    texte = re.sub(r'[\s\-–:]+$', '', texte)
    texte = re.sub(r'\s+(?:entre|de|dès|à partir de)$', '', texte, flags=re.I)
    texte = re.sub(r'\s+', ' ', texte)
    return texte.strip()[:100]


# Un nombre suivi d'une unité de poids (ou précédé d'un comparateur) est un
# seuil tarifaire, pas un prix : « Ovariectomie chienne < 10 kg : 340 € ».
PATTERN_POIDS = re.compile(r'[<>≤≥]\s*\d{1,3}\s*(kg|kilo)', re.I)
PATTERN_NB_KG = re.compile(r'\d{1,3}\s*(kg|kilo)', re.I)


def _premier_montant(texte: str):
    """
    Premier montant du texte (forme « entre X et Y » comprise), et le texte où
    les seuils de poids sont masqués par des espaces de même longueur, pour que
    la position du montant reste celle du texte d'origine.

    « Castration chat 78 € … Castration chien Entre 160 et 220 € » donnait 160 €
    au chat, la forme « entre » étant cherchée avant les montants simples
    (audit du 13/12/2026).
    """
    blanc = lambda x: ' ' * len(x.group(0))
    texte = PATTERN_NB_KG.sub(blanc, PATTERN_POIDS.sub(blanc, texte))
    # Montant entre parenthèses dans le libellé, suivi du vrai prix :
    # « Bilan sanguin (+ prise de sang : 23 € TTC) 62,4 € » donnait 23 €
    # (recherche du 20/12/2026). La parenthèse n'est ignorée que si un
    # montant reste hors parenthèses.
    sans_parentheses = PATTERN_PARENTHESE.sub(blanc, texte)
    if sans_parentheses != texte and (PATTERN_ENTRE.search(sans_parentheses)
                                      or PATTERN_MONTANT.search(sans_parentheses)):
        texte = sans_parentheses
    trouves = [x for x in (PATTERN_ENTRE.search(texte), PATTERN_MONTANT.search(texte)) if x]
    return (min(trouves, key=lambda x: x.start()) if trouves else None), texte


def debut_prix(texte: str) -> int:
    """Position du premier montant (le libellé est ce qui précède), -1 sans montant."""
    m, _ = _premier_montant(texte)
    return m.start() if m else -1


def extraire_prix(texte: str) -> Optional[tuple[int, Optional[int], bool]]:
    """
    Extrait un prix ou une fourchette depuis un texte.
    Retourne (prix_bas, prix_haut, à_partir_de) ou None si aucun prix valide.
    """
    # Neutraliser les seuils de poids avant de chercher un montant,
    # sans quoi « < 10 kg » serait interprété comme un tarif de 10 €.
    m, texte = _premier_montant(texte)
    if not m:
        return None
    # Centimes arrondis à l'euro le plus proche (69,60 € → 70 €), et non tronqués
    valeurs = [round(int(e) + int((d or '0').ljust(2, '0')) / 100 + 1e-9)
               for e, d in _NB_DETAIL.findall(m.group(0))]
    if not valeurs:
        return None
    prix_bas = valeurs[0]
    prix_haut = valeurs[1] if len(valeurs) > 1 and m.group(2) else None

    # Filtrage : prix hors plage réaliste → rejeté
    if not (10 <= prix_bas <= 3000):
        return None
    if prix_haut is not None and prix_haut <= prix_bas:
        prix_haut = None
    a_partir_de = bool(PATTERN_A_PARTIR.search(texte[max(0, m.start() - 25):m.start()]))
    return prix_bas, prix_haut, a_partir_de


# ── Extraction principale ────────────────────────────────────────────────────────

def extraire_depuis_tableaux(soup: BeautifulSoup) -> list[dict]:
    """Stratégie 1 : extraction depuis les tableaux HTML."""
    tarifs = []
    for table in soup.find_all('table'):
        for row in table.find_all('tr'):
            cellules = row.find_all(['td', 'th'])
            if len(cellules) < 2:
                continue
            libelle_brut = cellules[0].get_text(strip=True)
            prix_texte = ' '.join(c.get_text(strip=True) for c in cellules[1:])

            if '€' not in prix_texte and not re.search(r'\d{2,4}\s*€', prix_texte):
                continue

            prix = extraire_prix(prix_texte)
            if not prix:
                continue

            libelle = nettoyer_libelle(libelle_brut)
            if len(libelle) < 4:
                continue

            tarifs.append({
                'libelle_brut': libelle,
                'acte_id': detecter_acte(libelle),
                'prix_bas': prix[0],
                'prix_haut': prix[1],
                'source_extraction': 'tableau',
                **({'a_partir_de': True} if prix[2] else {}),
            })
    return tarifs


def extraire_depuis_listes(soup: BeautifulSoup) -> list[dict]:
    """Stratégie 2 : extraction depuis les éléments de liste et paragraphes."""
    tarifs = []
    for element in soup.find_all(['li', 'p', 'div']):
        # Ne traiter que les éléments feuilles (sans enfants complexes)
        if element.find(['table', 'ul', 'ol']):
            continue

        texte = element.get_text(separator=' ', strip=True)
        if '€' not in texte:
            continue
        if len(texte) > 250 or len(texte) < 8:
            continue

        prix = extraire_prix(texte)
        if not prix:
            continue

        # Extraire le libellé = tout ce qui précède le montant
        idx_prix = debut_prix(texte)
        libelle_brut = texte[:idx_prix] if idx_prix > 0 else texte
        libelle = nettoyer_libelle(libelle_brut)

        if len(libelle) < 4:
            continue

        tarifs.append({
            'libelle_brut': libelle,
            'acte_id': detecter_acte(libelle),
            'prix_bas': prix[0],
            'prix_haut': prix[1],
            'source_extraction': 'liste',
            **({'a_partir_de': True} if prix[2] else {}),
        })
    return tarifs


def dedoublonner(tarifs: list[dict]) -> list[dict]:
    """
    Dédoublonne les tarifs : pour chaque acte normalisé, garde
    l'entrée issue du tableau (plus fiable) ou la première trouvée.
    Les tarifs sans acte identifié sont conservés (max 5).
    """
    actes_vus: dict[str, dict] = {}
    sans_acte = []

    for t in tarifs:
        acte = t.get('acte_id')
        if acte:
            if acte not in actes_vus:
                actes_vus[acte] = t
            elif t['source_extraction'] == 'tableau' and actes_vus[acte]['source_extraction'] != 'tableau':
                actes_vus[acte] = t
        else:
            sans_acte.append(t)

    return list(actes_vus.values()) + sans_acte[:5]


def collecter_clinique(
    url: str,
    nom: str,
    ville: str,
    code_postal: str = '',
) -> dict:
    """
    Collecte les tarifs d'une clinique vétérinaire depuis son URL tarifaire.
    Retourne un dictionnaire structuré prêt à être intégré dans tarifs.json.
    """
    logger.info(f"Collecte : {nom} ({ville}) → {url}")

    try:
        r = requests.get(url, timeout=20, headers=EN_TETE_HTTP)
        r.raise_for_status()
    except requests.RequestException as e:
        logger.warning(f"  ✗ Erreur HTTP : {e}")
        return {
            'nom': nom,
            'ville': ville,
            'code_postal': code_postal,
            'url_tarifs': url,
            'statut': 'erreur',
            'erreur': str(e),
            'tarifs': [],
            'date_collecte': date.today().isoformat(),
        }

    soup = BeautifulSoup(r.text, 'lxml')

    # Supprimer le bruit de navigation
    for tag in soup(['script', 'style', 'nav', 'footer', 'header', 'aside']):
        tag.decompose()

    # Extraction par priorité
    tarifs = extraire_depuis_tableaux(soup)
    if len(tarifs) < 3:
        tarifs += extraire_depuis_listes(soup)

    tarifs = dedoublonner(tarifs)
    # Grilles par poids du chien (castration, stérilisation, détartrage)
    poids_chien.associer(tarifs, soup)

    logger.info(f"  ✓ {len(tarifs)} tarifs extraits")

    return {
        'nom': nom,
        'ville': ville,
        'code_postal': code_postal,
        'url_tarifs': url,
        'statut': 'ok' if tarifs else 'vide',
        'nb_tarifs': len(tarifs),
        'tarifs': tarifs,
        'date_collecte': date.today().isoformat(),
    }


def charger_sources(chemin: Path) -> list[dict]:
    """Charge la liste des cliniques à collecter depuis un fichier JSON."""
    if not chemin.exists():
        logger.error(f"Fichier sources introuvable : {chemin}")
        return []
    with open(chemin, encoding='utf-8') as f:
        return json.load(f)


def sauvegarder_tarifs(resultats: list[dict], chemin: Path) -> None:
    """Sauvegarde les résultats dans tarifs.json (fusion avec existant)."""
    existants = {}
    if chemin.exists():
        with open(chemin, encoding='utf-8') as f:
            for r in json.load(f):
                existants[r['url_tarifs']] = r

    for r in resultats:
        existants[r['url_tarifs']] = r

    with open(chemin, 'w', encoding='utf-8') as f:
        json.dump(list(existants.values()), f, ensure_ascii=False, indent=2)

    logger.info(f"Sauvegardé : {len(existants)} cliniques dans {chemin}")


# ── Point d'entrée ───────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description='Collecte des tarifs vétérinaires')
    parser.add_argument('--source', type=Path,
                        default=REPERTOIRE_DONNEES / 'sources_cliniques.json',
                        help='Fichier JSON listant les cliniques à collecter')
    parser.add_argument('--url', type=str, help='URL unique à collecter (mode test)')
    parser.add_argument('--nom', type=str, default='Clinique test')
    parser.add_argument('--ville', type=str, default='Inconnue')
    parser.add_argument('--cp', type=str, default='')
    args = parser.parse_args()

    sortie = REPERTOIRE_DONNEES / 'tarifs.json'

    if args.url:
        # Mode test : une seule URL
        resultat = collecter_clinique(args.url, args.nom, args.ville, args.cp)
        sauvegarder_tarifs([resultat], sortie)
        print(json.dumps(resultat, ensure_ascii=False, indent=2))
    else:
        # Mode lot : liste de cliniques
        sources = charger_sources(args.source)
        if not sources:
            logger.error("Aucune source à traiter.")
            return

        resultats = []
        for i, clinique in enumerate(sources, 1):
            logger.info(f"[{i}/{len(sources)}]")
            r = collecter_clinique(
                url=clinique['url_tarifs'],
                nom=clinique['nom'],
                ville=clinique['ville'],
                code_postal=clinique.get('code_postal', ''),
            )
            resultats.append(r)
            time.sleep(DELAI_ENTRE_REQUETES)

        sauvegarder_tarifs(resultats, sortie)
        ok = sum(1 for r in resultats if r['statut'] == 'ok')
        logger.info(f"Terminé : {ok}/{len(resultats)} cliniques collectées avec succès")


if __name__ == '__main__':
    main()
