"""
collecter_courriels.py — Adresses électroniques génériques des cliniques
========================================================================
Relève, sur le site de chaque clinique, l'adresse électronique que la clinique
affiche elle-même, pour proposer un lien « Écrire » sur sa carte.

Règles (option B retenue le 3 novembre 2026) :
  - seules les adresses visibles sont lues (lien d'écriture ou texte de la
    page) ; une adresse masquée ou protégée par le site n'est ni décodée ni
    devinée, car la clinique a choisi de ne pas l'exposer aux robots ;
  - robots.txt est respecté ;
  - seules les adresses génériques sont gardées (contact@, accueil@,
    clinique…@) ; une adresse qui nomme une personne n'est pas conservée,
    seul son nombre est compté, sous une forme masquée ;
  - la clinique doit être une société (personne morale) d'après l'annuaire
    des entreprises : l'adresse d'un vétérinaire qui exerce en nom propre est
    une donnée personnelle.

Une clinique ou une adresse inscrite dans data/courriels_retires.json (retrait
demandé) n'est jamais relevée.

Usage :
    python3 scripts/collecter_courriels.py --essai 100 --graine 2026 --sortie essai-courriels
    python3 scripts/collecter_courriels.py --complet --sortie essai-courriels   # écrit data/courriels.json
"""
from __future__ import annotations

import argparse
import json
import logging
import random
import re
import sys
import threading
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup, Comment

sys.path.insert(0, str(Path(__file__).parent))
import collecte_tarifs                               # noqa: E402
from actualiser_tarifs import autorise, cle          # noqa: E402

REP = Path(__file__).parent.parent / 'data'
CLINIQUES = REP / 'cliniques_france.json'
COURRIELS = REP / 'courriels.json'
RETRAITS = REP / 'courriels_retires.json'

FILS = 12           # cliniques traitées en parallèle
MAX_PAGES = 4       # page d'accueil comprise
DELAI_PAGE = 1.0    # secondes au moins entre deux pages d'un même hôte, tous fils confondus
API_ENTREPRISES = 'https://recherche-entreprises.api.gouv.fr/search'
INTERVALLE_API = 0.2  # 5 appels par seconde au plus (limite annoncée : 7)

log = logging.getLogger('courriels')

# Sites qui ne sont pas ceux de la clinique : on ne les lit pas.
HOTES_EXCLUS = ('facebook.com', 'instagram.com', 'google.com', 'g.page', 'goo.gl',
                'pagesjaunes.fr', 'linkedin.com', 'youtube.com', 'tiktok.com', 'doctolib.fr')

MESSAGERIES = {
    'orange.fr', 'wanadoo.fr', 'free.fr', 'gmail.com', 'hotmail.fr', 'hotmail.com',
    'outlook.fr', 'outlook.com', 'live.fr', 'live.com', 'yahoo.fr', 'yahoo.com',
    'laposte.net', 'sfr.fr', 'neuf.fr', 'icloud.com', 'me.com', 'aol.com', 'bbox.fr',
    'numericable.fr', 'club-internet.fr', 'aliceadsl.fr', 'nordnet.fr', 'cegetel.net',
}

# Mots qui désignent la clinique ou un service, jamais une personne.
GENERIQUES = {
    'contact', 'contacts', 'accueil', 'info', 'infos', 'information', 'informations',
    'secretariat', 'standard', 'bonjour', 'hello', 'mail', 'email', 'courrier',
    'courriel', 'rdv', 'rendezvous', 'reception', 'direction', 'administration',
    'equipe', 'asv', 'planning', 'urgence', 'urgences', 'clientele', 'cabinet',
    'clinique', 'cliniques', 'veterinaire', 'veterinaires', 'vet', 'vets', 'veto',
    'vetos', 'hopital', 'centre', 'chv', 'soins', 'animaux', 'animal', 'dispensaire',
    'refuge', 'spa', 'office', 'general', 'groupe', 'site',
}
MOTS_LIAISON = {'de', 'des', 'du', 'la', 'le', 'les', 'et', 'l', 'd', 'en', 'sur', 'sous',
                'aux', 'au', 'st', 'ste', 'saint', 'sainte', 'a'}
SIGLES = {'cv', 'hv'}   # clinique vétérinaire, hôpital vétérinaire
GENERIQUES |= SIGLES
# Adresses génériques sans intérêt pour un propriétaire d'animal, ou exemples
# de formulaire (« votre.email@… »).
LOCAUX_EXCLUS = {
    'noreply', 'nepasrepondre', 'webmaster', 'postmaster', 'abuse', 'dpo', 'rgpd',
    'privacy', 'cnil', 'recrutement', 'recrutements', 'rh', 'jobs', 'job', 'emploi',
    'candidature', 'candidatures', 'compta', 'comptabilite', 'facturation', 'factures',
    'presse', 'partenariat', 'partenariats', 'marketing', 'communication', 'support',
    'wordpress', 'test', 'example', 'exemple', 'votre', 'vous', 'nom', 'prenom',
    'adresse', 'xxx', 'monadresse', 'john', 'doe', 'user', 'utilisateur',
}
MARQUES_PERSONNE = {'dr', 'drs', 'dres', 'docteur', 'docteurs', 'doct', 'drv', 'pr', 'professeur'}
DOMAINES_FACTICES = {'example.com', 'exemple.fr', 'exemple.com', 'domain.com', 'domaine.fr',
                     'email.com', 'sentry.io', 'wixpress.com', 'mysite.com', 'votresite.fr',
                     'votresite.com', 'test.com', 'monsite.fr', 'site.com'}
EXTENSIONS_FICHIER = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'svg', 'css', 'js', 'avif'}

RE_COURRIEL = re.compile(
    r'(?<![\w.%+-])([a-z0-9][a-z0-9._%+-]{0,63})@([a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,24})(?![\w-])',
    re.I)
# Signes d'une adresse que le site protège : on les compte, on ne les décode pas.
RE_PROTEGEE = re.compile(r'email-protection|data-cfemail|\[\s*(?:at|arobase)\s*\]'
                         r'|\(\s*(?:at|arobase)\s*\)|\{\s*at\s*\}', re.I)
RE_LIEN_UTILE = re.compile(r'contact|coordonn|nous-?trouver|nous-?joindre|infos?-?pratiques'
                           r'|informations-?pratiques|acces|mentions|a-?propos|qui-?sommes'
                           r'|equipe|horaires', re.I)
VOIES = {'rue', 'avenue', 'av', 'boulevard', 'bd', 'route', 'chemin', 'place', 'allee',
         'impasse', 'quai', 'cours', 'voie', 'lieu', 'dit', 'rond', 'point', 'zac', 'za',
         'zi', 'centre', 'commercial', 'bis', 'ter'}


# ── Outils de texte ───────────────────────────────────────────────────────────

def sans_accents(texte: str) -> str:
    t = unicodedata.normalize('NFKD', texte or '')
    return ''.join(ch for ch in t if not unicodedata.combining(ch)).lower()


def mots(texte: str, longueur_min: int = 3) -> set[str]:
    return {m for m in re.split(r'[^a-z0-9]+', sans_accents(texte)) if len(m) >= longueur_min}


def hote(url: str) -> str:
    u = url if '://' in url else 'http://' + url
    return urlparse(u).netloc.lower().split(':')[0].removeprefix('www.')


def domaine_principal(h: str) -> str:
    return '.'.join(h.lower().removeprefix('www.').split('.')[-2:])


def nom_de_personne(nom: str) -> bool:
    """Le nom de la clinique est celui d'un vétérinaire (« Dr Martin », « Coudert Laurence »)."""
    m = mots(nom, 2)
    if m & MARQUES_PERSONNE:
        return True
    # Aucun mot de métier ni de lieu : le nom est très probablement celui d'une personne.
    return not (m & (GENERIQUES | {'veterinaire', 'veterinaires', 'clinic', 'vetcare'}))


def mots_de_la_clinique(c: dict, site: str) -> set[str]:
    """Mots qui désignent la clinique : son nom (s'il n'est pas celui d'une
    personne), sa ville et le nom de domaine de son site."""
    m = mots(c.get('ville', '')) | mots(domaine_principal(hote(site)).split('.')[0])
    if not nom_de_personne(c.get('nom', '')):
        m |= mots(c.get('nom', '').split('—')[0])
    return m - VOIES


def segmenter(chaine: str, vocab: set[str]) -> list[str] | None:
    """Découpe « cliniquedeslilas » en mots connus ; None si impossible."""
    n = len(chaine)
    meilleur: list[list[str] | None] = [None] * (n + 1)
    meilleur[0] = []
    for i in range(n):
        if meilleur[i] is None:
            continue
        for j in range(i + 1, n + 1):
            m = chaine[i:j]
            if (m in vocab and (len(m) >= 3 or m in MOTS_LIAISON or m in SIGLES)) or m.isdigit():
                if meilleur[j] is None or len(meilleur[i]) + 1 < len(meilleur[j]):
                    meilleur[j] = meilleur[i] + [m]
    return meilleur[n]


def classer(local: str, mots_clinique: set[str], marque: str = '',
            personnes: set[str] = frozenset()) -> str:
    """generique | nom_clinique | nominative | indeterminee | exclue

    `marque` : nom de domaine du site de la clinique (« vetocolomby » pour
    vetocolomby.fr) ; une adresse qui le reprend tel quel est celle de la clinique."""
    l = sans_accents(local)
    morceaux = [m for m in re.split(r'[._+\-]+', l) if m]
    if not morceaux:
        return 'exclue'
    if l.replace('.', '').replace('-', '') in LOCAUX_EXCLUS or any(m in LOCAUX_EXCLUS for m in morceaux):
        return 'exclue'
    if any(m in MARQUES_PERSONNE for m in morceaux) or re.match(r'(?:dr|docteur)[a-z]', l):
        return 'nominative'
    # Nom ou prénom d'un dirigeant de la clinique (annuaire des entreprises),
    # même accolé à un mot générique : « cliniquemartin », « martin.veto ».
    if any(p in l for p in personnes if len(p) >= 4) or set(morceaux) & personnes:
        return 'nominative'
    if marque and re.sub(r'[^a-z0-9]', '', l) == re.sub(r'[^a-z0-9]', '', sans_accents(marque)) \
            and len(l) >= 5:
        return 'generique'
    vocab = GENERIQUES | MOTS_LIAISON | mots_clinique
    decoupes = [segmenter(m, vocab) for m in morceaux]
    if all(d is not None for d in decoupes):
        tous = [w for d in decoupes for w in d]
        return 'generique' if any(w in GENERIQUES for w in tous) else 'nom_clinique'
    if len(morceaux) >= 2:
        return 'nominative'      # forme prénom.nom
    return 'indeterminee'        # un seul mot inconnu : prénom, marque, sigle…


def masquer(adresse: str) -> str:
    local, _, dom = adresse.partition('@')
    masque = re.sub(r'[a-z0-9]+', lambda m: m.group()[0] + '*' * (len(m.group()) - 1), local)
    return f"{masque}@{dom}"


METIER = ('veto', 'vet', 'clinique', 'cabinet', 'animal', 'animaux')


def nature_domaine(dom: str, site: str, mots_clinique: set[str], ville: str = '') -> str:
    """site | messagerie | nom | tiers

    « nom » : le domaine porte un mot propre à la clinique, ou un mot du métier
    et sa ville. La ville seule ne suffit pas : photographe-avignon.fr est le
    domaine d'un photographe, pas celui d'une clinique d'Avignon."""
    d = sans_accents(dom)
    if domaine_principal(d) == domaine_principal(hote(site)):
        return 'site'
    if d in MESSAGERIES:
        return 'messagerie'
    villes = mots(ville)
    propres = mots_clinique - villes - GENERIQUES
    if any(m in d for m in propres if len(m) >= 5):
        return 'nom'
    if any(m in d for m in METIER) and any(v in d for v in villes if len(v) >= 4):
        return 'nom'
    return 'tiers'          # agence web, photographe, hébergeur…


# ── Lecture des pages ─────────────────────────────────────────────────────────

def extraire(html: str | bytes) -> tuple[set[str], set[str], int]:
    """Adresses des liens d'écriture, adresses du texte visible, signes de protection."""
    brut = html.decode('utf-8', 'replace') if isinstance(html, bytes) else html
    proteges = len(RE_PROTEGEE.findall(brut))
    soup = BeautifulSoup(html, 'lxml')
    liens = set()
    for a in soup.find_all('a', href=True):
        h = a['href'].strip()
        if h.lower().startswith('mailto:'):
            for partie in unquote(h[7:]).split('?')[0].split(','):
                m = RE_COURRIEL.search(partie.strip())
                if m:
                    liens.add(m.group(0).lower())
    for t in soup(['script', 'style', 'noscript', 'template', 'svg', 'head']):
        t.decompose()
    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
    texte = {m.group(0).lower() for m in RE_COURRIEL.finditer(soup.get_text(' '))}
    return liens, texte, proteges


def valide(adresse: str) -> bool:
    _, _, dom = adresse.partition('@')
    return (dom.rsplit('.', 1)[-1] not in EXTENSIONS_FICHIER
            and domaine_principal(dom) not in DOMAINES_FACTICES)


def prefixe_clinique(site: str) -> str:
    """Chemin de la page de la clinique quand son site est une page d'un site
    plus large (réseau, hébergeur de sites) ; vide pour un site à elle."""
    chemin = urlparse(site if '://' in site else 'http://' + site).path
    segments = [s for s in chemin.split('/') if s]
    if segments and '.' in segments[-1]:          # index.html, accueil.php…
        segments = segments[:-1]
    return '/' + '/'.join(segments) if segments else ''


def liens_a_suivre(html: str | bytes, url: str, site: str) -> list[str]:
    """Pages contact, accès, mentions… du même site. Sur une page de réseau
    (adresse profonde), seulement les pages placées sous celle de la clinique :
    la page contact générale du réseau donnerait l'adresse du réseau."""
    base = urlparse(url)
    prefixe = prefixe_clinique(site)
    soup = BeautifulSoup(html, 'lxml')
    trouves: list[tuple[int, str]] = []
    vus = set()
    for a in soup.find_all('a', href=True):
        cible = urljoin(url, a['href'].strip()).split('#')[0]
        p = urlparse(cible)
        if p.scheme not in ('http', 'https') or domaine_principal(p.netloc) != domaine_principal(base.netloc):
            continue
        if prefixe and not p.path.startswith(prefixe):
            continue
        if cible in vus or cible.rstrip('/') == url.rstrip('/'):
            continue
        texte = sans_accents(p.path + ' ' + a.get_text(' '))
        if RE_LIEN_UTILE.search(texte):
            vus.add(cible)
            rang = 0 if 'contact' in texte else 1 if ('mention' in texte or 'coordonn' in texte) else 2
            trouves.append((rang, cible))
    return [u for _, u in sorted(trouves)][:MAX_PAGES - 1]


_verrous_hotes: dict[str, threading.Lock] = {}
_dernier_hote: dict[str, float] = {}
_verrou_general = threading.Lock()


def politesse(url: str) -> None:
    """Espace les requêtes vers un même hôte, même quand plusieurs cliniques
    d'un réseau sont traitées en même temps."""
    h = hote(url)
    with _verrou_general:
        verrou = _verrous_hotes.setdefault(h, threading.Lock())
    with verrou:
        attente = DELAI_PAGE - (time.monotonic() - _dernier_hote.get(h, 0.0))
        if attente > 0:
            time.sleep(attente)
        _dernier_hote[h] = time.monotonic()


def lire(session: requests.Session, url: str) -> tuple[bytes | None, str, str]:
    """(contenu, url finale, motif d'échec)"""
    if not autorise(url):
        return None, url, 'robots.txt'
    politesse(url)
    try:
        r = session.get(url, timeout=12, headers=collecte_tarifs.EN_TETE_HTTP, allow_redirects=True)
    except requests.RequestException as e:
        return None, url, f"réseau : {type(e).__name__}"
    if r.status_code != 200:
        return None, r.url, f"http {r.status_code}"
    if 'html' not in r.headers.get('content-type', 'text/html'):
        return None, r.url, 'pas une page'
    return r.content[:3_000_000], r.url, ''


# ── Forme juridique (annuaire des entreprises) ────────────────────────────────

_verrou_api = threading.Lock()
_dernier_appel = [0.0]
_cache_cp: dict[str, list] = {}
_exemple_api: list = []


def appel_api(params: dict) -> dict | None:
    for tentative in range(3):
        with _verrou_api:
            attente = INTERVALLE_API - (time.monotonic() - _dernier_appel[0])
            if attente > 0:
                time.sleep(attente)
            _dernier_appel[0] = time.monotonic()
        try:
            r = requests.get(API_ENTREPRISES, params=params, timeout=15)
        except requests.RequestException:
            time.sleep(2)
            continue
        if r.status_code == 429:
            time.sleep(2 + 2 * tentative)
            continue
        if r.status_code != 200:
            log.warning("annuaire des entreprises : http %s pour %s", r.status_code, params)
            return None
        d = r.json()
        if not _exemple_api:
            _exemple_api.append({'params': params, 'reponse': d})
        return d
    return None


def entreprises_veterinaires(cp: str) -> list:
    if cp in _cache_cp:
        return _cache_cp[cp]
    resultats = []
    for page in range(1, 5):
        d = appel_api({'code_postal': cp, 'activite_principale': '75.00Z',
                       'per_page': 25, 'page': page})
        if d is None:
            break
        resultats += d.get('results') or []
        if page >= (d.get('total_pages') or 1):
            break
    _cache_cp[cp] = resultats
    return resultats


def numero(adresse: str) -> str:
    m = re.match(r'\s*(\d+)', adresse or '')
    return m.group(1) if m else ''


def personne_morale(code: str) -> bool:
    """Catégories juridiques de l'INSEE : 1xxx entrepreneur individuel,
    2xxx groupement sans personnalité morale (indivision, société de fait…)."""
    return bool(code) and code[0] not in '12'


def forme_juridique(c: dict) -> tuple[dict, set[str]]:
    """(societe | nom_propre | inconnue avec l'entreprise retenue,
    noms et prénoms de ses dirigeants, gardés en mémoire seulement)."""
    cp = c.get('code_postal') or ''
    if not cp:
        return {'statut': 'inconnue', 'motif': 'pas de code postal'}, set()
    nos_voies = mots(c.get('adresse', '')) - VOIES
    num = numero(c.get('adresse', ''))
    nos_noms = mots(c.get('nom', '').split('—')[0]) - GENERIQUES - MOTS_LIAISON
    candidats = []
    for r in entreprises_veterinaires(cp):
        etabs = r.get('matching_etablissements') or [r.get('siege') or {}]
        for e in etabs:
            if (e.get('code_postal') or '') != cp or e.get('etat_administratif', 'A') != 'A':
                continue
            leur_adresse = sans_accents(e.get('adresse') or '')
            leurs_mots = mots(leur_adresse) - VOIES
            voie = len(nos_voies & leurs_mots) / len(nos_voies) if nos_voies else 0
            num_ok = bool(num) and re.search(rf'(?<!\d){num}(?!\d)', leur_adresse) is not None
            enseignes = ' '.join([r.get('nom_complet') or '', r.get('nom_raison_sociale') or '']
                                 + list(e.get('liste_enseignes') or []))
            nom_ok = bool(nos_noms & mots(enseignes))
            score = (2 if (num_ok and voie >= 0.5) else 1 if voie >= 0.5 else 0) + (2 if nom_ok else 0)
            if score >= 2:
                candidats.append((score, str(r.get('nature_juridique') or ''), r.get('nom_complet') or '',
                                  r.get('siren') or '', r))
    if not candidats:
        return {'statut': 'inconnue', 'motif': 'aucune entreprise vétérinaire à cette adresse'}, set()
    haut = max(x[0] for x in candidats)
    meilleurs = [x for x in candidats if x[0] == haut]
    statut = 'societe' if any(personne_morale(x[1]) for x in meilleurs) else 'nom_propre'
    personnes = set()
    for *_, r in meilleurs:
        for d in r.get('dirigeants') or []:
            if d.get('type_dirigeant', 'personne physique') == 'personne physique':
                personnes |= mots(f"{d.get('nom') or ''} {d.get('prenoms') or ''}")
        if not personne_morale(str(r.get('nature_juridique') or '')):
            personnes |= mots(r.get('nom_complet') or '')       # « BENJAMIN DABOVAL »
    return {'statut': statut, 'score': haut,
            'entreprises': [{'nom': n, 'siren': s, 'nature_juridique': code}
                            for _, code, n, s, _ in meilleurs[:4]]}, personnes - GENERIQUES


# ── Une clinique ──────────────────────────────────────────────────────────────

def traiter(c: dict) -> dict:
    site = c.get('site') or ''
    res = {'cle': cle(c), 'nom': c.get('nom'), 'ville': c.get('ville'),
           'code_postal': c.get('code_postal'), 'site': site}
    res['forme'], personnes = forme_juridique(c)
    if any(h == hote(site) or hote(site).endswith('.' + h) for h in HOTES_EXCLUS):
        res['etat'] = 'site non exploitable'
        return res
    session = requests.Session()
    contenu, url, motif = lire(session, site)
    if contenu is None:
        res.update(etat='site illisible', motif=motif)
        return res
    pages = [(url, contenu)]
    for suivante in liens_a_suivre(contenu, url, site):
        page, url_finale, _ = lire(session, suivante)
        if page is not None:
            pages.append((url_finale, page))
    mots_clinique = mots_de_la_clinique(c, url)
    reseau = bool(prefixe_clinique(site))       # page d'un site plus large
    marque = '' if reseau else domaine_principal(hote(url)).split('.')[0]
    adresses: dict[str, dict] = {}
    proteges = 0
    for u, page in pages:
        liens, texte, p = extraire(page)
        proteges += p
        for a in liens | texte:
            if not valide(a):
                continue
            info = adresses.setdefault(a, {'pages': [], 'lien': False})
            if u not in info['pages']:
                info['pages'].append(u)
            info['lien'] |= a in liens
    vues = []
    for a, info in adresses.items():
        local, _, dom = a.partition('@')
        classe = classer(local, mots_clinique, marque, personnes)
        domaine = nature_domaine(dom, url, mots_clinique, c.get('ville', ''))
        visible = a if classe in ('generique', 'nom_clinique') else masquer(a)
        vues.append({'adresse': visible, 'classe': classe, 'domaine': domaine,
                     'pages': info['pages'][:2], 'lien': info['lien']})
    res.update(etat='lu', reseau=reseau, pages_lues=[u for u, _ in pages], proteges=proteges,
               adresses=vues)
    res['choix'] = choisir(vues, mots_clinique, reseau, c.get('nom', ''), c.get('ville', ''))
    return res


SIGNES_METIER = ('vet', 'clini', 'cabinet', 'animal', 'animaux', 'chien', 'chat', 'cheva',
                 'equin', 'felin', 'canin', 'patte', 'patoune')


def porte_un_signe(adresse: str, nom: str, ville: str) -> bool:
    """L'adresse se rattache à la clinique : un mot du métier, un mot de son nom
    ou de sa ville, le sigle « cv » (clinique vétérinaire) ou son nom accolé
    (ricetrac.fr pour « Ric et Rac »). Écarte l'adresse d'un site sans rapport,
    attribué par erreur à la clinique dans la base (une auto-école, relevé du
    3 novembre 2026)."""
    a = sans_accents(adresse)
    local, _, dom = a.partition('@')
    etiquette = domaine_principal(dom).split('.')[0]
    if any(m in a for m in SIGNES_METIER) or local.startswith('cv') or etiquette.startswith('cv'):
        return True
    propres = {m for m in (mots((nom or '').split('—')[0]) | mots(ville or ''))
               - GENERIQUES - MOTS_LIAISON if len(m) >= 4}
    if any(m in a for m in propres):
        return True
    compact = re.sub(r'[^a-z0-9]', '', sans_accents(nom or ''))
    return any(len(x) >= 5 and x in compact
               for x in (re.sub(r'[^a-z0-9]', '', local), re.sub(r'[^a-z0-9]', '', etiquette)))


def choisir(vues: list[dict], mots_clinique: set[str], reseau: bool = False,
            nom: str = '', ville: str = '') -> dict:
    """Une adresse générique au domaine cohérent. Si la page en affiche
    beaucoup, seulement celle qui porte le nom de la clinique. Sur la page
    d'un réseau, une adresse générale du réseau (contact@reseau.fr) n'est pas
    celle de la clinique. Avec le nom et la ville de la clinique, l'adresse
    doit en outre s'y rattacher (porte_un_signe)."""
    propres = mots_clinique - GENERIQUES - MOTS_LIAISON     # nom, ville : pas « clinique »

    def score(v):
        local = sans_accents(v['adresse'].split('@')[0])
        return (4 * any(m in local for m in propres if len(m) >= 4)
                + 2 * (v['domaine'] == 'site') + 1 * local.startswith(('contact', 'accueil')))

    def du_reseau(v):
        return reseau and v['domaine'] in ('site', 'nom') and score(v) < 4
    candidates = [v for v in vues if v['classe'] in ('generique', 'nom_clinique')
                  and v['domaine'] != 'tiers' and not du_reseau(v)
                  and '@www.' not in v['adresse']]          # adresse mal écrite par le site
    bonnes = [v for v in candidates if not (nom or ville) or porte_un_signe(v['adresse'], nom, ville)]
    if not bonnes:
        motif = 'aucune adresse générique'
        if any(v['classe'] in ('generique', 'nom_clinique') and du_reseau(v) for v in vues):
            motif = 'seulement l\'adresse du réseau'
        elif candidates:
            motif = 'adresse sans rapport visible avec la clinique'
        return {'adresse': None, 'motif': motif}
    bonnes.sort(key=lambda v: (-score(v), v['adresse']))
    if len(bonnes) >= 4 and score(bonnes[0]) < 4:
        return {'adresse': None, 'motif': f"ambiguë : {len(bonnes)} adresses génériques sur la page"}
    return {'adresse': bonnes[0]['adresse'], 'score': score(bonnes[0])}


def appliquer_reseaux(resultats: list[dict]) -> int:
    """Une clinique de réseau que l'annuaire n'a pas rapprochée est rattachée
    à la société du réseau quand au moins deux autres cliniques du même site
    l'ont été à la même société (Mon Véto, Univet…). Renvoie le nombre de
    rattachements."""
    par_domaine: dict[str, Counter] = {}
    noms: dict[str, dict] = {}
    for r in resultats:
        if not r.get('reseau') or r['forme']['statut'] != 'societe':
            continue
        d = domaine_principal(hote(r['site']))
        for e in r['forme'].get('entreprises', [])[:1]:
            if personne_morale(e.get('nature_juridique', '')):
                par_domaine.setdefault(d, Counter())[e['siren']] += 1
                noms[e['siren']] = e
    n = 0
    for r in resultats:
        if r.get('reseau') and r['forme']['statut'] == 'inconnue':
            compte = par_domaine.get(domaine_principal(hote(r['site'])))
            if compte:
                siren, k = compte.most_common(1)[0]
                if k >= 2:
                    r['forme'] = {'statut': 'societe', 'motif': f'réseau ({k} cliniques rapprochées)',
                                  'entreprises': [noms[siren]]}
                    n += 1
    return n


def retenue(r: dict) -> bool:
    return r['etat'] == 'lu' and bool(r['choix'].get('adresse')) and r['forme']['statut'] == 'societe'


def charger_retraits() -> tuple[set[str], set[str]]:
    """(clés de cliniques, adresses) dont le retrait a été demandé."""
    if not RETRAITS.exists():
        return set(), set()
    d = json.loads(RETRAITS.read_text(encoding='utf-8'))
    cles = {str(x['cle']) for x in d.get('retraits', []) if x.get('cle')}
    adresses = {x['courriel'].lower() for x in d.get('retraits', []) if x.get('courriel')}
    return cles, adresses


# ── Rapport ───────────────────────────────────────────────────────────────────

def rapport(resultats: list[dict]) -> str:
    n = len(resultats)
    etats = Counter(r['etat'] for r in resultats)
    lus = [r for r in resultats if r['etat'] == 'lu']
    avec_adresse = [r for r in lus if r.get('adresses')]
    classes = Counter(v['classe'] for r in lus for v in r.get('adresses', []))
    domaines = Counter(v['domaine'] for r in lus for v in r.get('adresses', [])
                       if v['classe'] == 'generique')
    proteges = sum(1 for r in lus if r.get('proteges'))
    proteges_seules = sum(1 for r in lus if r.get('proteges') and not r.get('adresses'))
    formes = Counter(r['forme']['statut'] for r in resultats)
    choisies = [r for r in lus if r['choix'].get('adresse')]
    retenues = [r for r in choisies if retenue(r)]
    par_reseau = sum(1 for r in retenues if r['forme'].get('motif', '').startswith('réseau'))
    si_inconnue = [r for r in choisies if r['forme']['statut'] in ('societe', 'inconnue')]
    pc = lambda k: f"{k} ({100 * k / n:.0f} %)" if n else str(k)   # noqa: E731
    l = [f"# Adresses de contact : {n} cliniques", '',
         '## Entonnoir', '', '| Étape | Cliniques |', '|---|---|',
         f"| Échantillon (cliniques avec un site) | {n} |",
         f"| Site non exploitable (réseau social, annuaire) | {pc(etats['site non exploitable'])} |",
         f"| Site illisible (erreur, robots.txt) | {pc(etats['site illisible'])} |",
         f"| Site lu | {pc(len(lus))} |",
         f"| Au moins une adresse visible | {pc(len(avec_adresse))} |",
         f"| Adresse protégée par le site (non décodée) | {pc(proteges)}, dont {proteges_seules} sans autre adresse |",
         f"| Adresse générique choisie | {pc(len(choisies))} |",
         f"| **Retenue : générique et clinique en société** | **{pc(len(retenues))}**, "
         f"dont {par_reseau} rattachées à la société de leur réseau |",
         f"| Retenue si l'on acceptait une forme juridique inconnue | {pc(len(si_inconnue))} |",
         '', '## Adresses vues, par classe', '', '| Classe | Adresses |', '|---|---|']
    l += [f"| {k} | {v} |" for k, v in classes.most_common()]
    l += ['', '## Domaine des adresses génériques', '', '| Domaine | Adresses |', '|---|---|']
    l += [f"| {k} | {v} |" for k, v in domaines.most_common()]
    l += ['', '## Forme juridique (annuaire des entreprises)', '', '| Statut | Cliniques |', '|---|---|']
    l += [f"| {k} | {v} |" for k, v in formes.most_common()]
    l += ['', '## Motifs d\'échec de lecture', '', '| Motif | Cliniques |', '|---|---|']
    l += [f"| {k} | {v} |" for k, v in Counter(r.get('motif', '') for r in resultats
                                               if r['etat'] == 'site illisible').most_common()]
    l += ['', '## Adresses choisies (à relire une par une)', '',
          '| Clinique | Ville | Adresse | Forme | Entreprise |', '|---|---|---|---|---|']
    for r in choisies:
        ent = (r['forme'].get('entreprises') or [{}])[0]
        l.append(f"| {r['nom']} | {r['ville']} | {r['choix']['adresse']} | {r['forme']['statut']} "
                 f"| {ent.get('nom', '')} ({ent.get('nature_juridique', '')}) |")
    l += ['', '## Autres adresses (masquées si elles peuvent nommer une personne)', '',
          '| Clinique | Adresse | Classe | Domaine |', '|---|---|---|---|']
    for r in lus:
        for v in r.get('adresses', []):
            if r['choix'].get('adresse') != v['adresse']:
                l.append(f"| {r['nom']} | {v['adresse']} | {v['classe']} | {v['domaine']} |")
    return '\n'.join(l) + '\n'


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[1])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--essai', type=int, help="taille de l'échantillon tiré au hasard")
    mode.add_argument('--complet', action='store_true', help="toutes les cliniques ; écrit data/courriels.json")
    mode.add_argument('--refiltrer', type=Path, metavar='RESULTATS',
                      help="réapplique le choix à un relevé complet déjà fait, sans rien télécharger ; "
                           "écrit data/courriels.json")
    ap.add_argument('--graine', type=int, default=2026)
    ap.add_argument('--sortie', type=Path, required=True)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s', datefmt='%H:%M:%S')

    cles_retirees, adresses_retirees = charger_retraits()
    cliniques = [c for c in json.loads(CLINIQUES.read_text(encoding='utf-8'))
                 if c.get('site') and cle(c) not in cles_retirees]
    if args.refiltrer:
        resultats = refiltrer(json.loads(args.refiltrer.read_text(encoding='utf-8')), cliniques)
        ecrire_sorties(resultats, args.sortie, adresses_retirees, complet=True)
        return
    if args.complet:
        echantillon = cliniques[:]
        random.Random(args.graine).shuffle(echantillon)   # répartit les réseaux entre les fils
    else:
        echantillon = random.Random(args.graine).sample(cliniques, min(args.essai, len(cliniques)))
    log.info("%d cliniques à traiter parmi %d ayant un site", len(echantillon), len(cliniques))

    def sur(c):
        try:
            return traiter(c)
        except Exception as e:          # un site atypique ne doit pas arrêter l'essai
            return {'cle': cle(c), 'nom': c.get('nom'), 'ville': c.get('ville'), 'site': c.get('site'),
                    'reseau': False, 'etat': 'site illisible', 'motif': f"erreur : {type(e).__name__}",
                    'forme': {'statut': 'inconnue', 'motif': 'non cherchée'}}

    with ThreadPoolExecutor(FILS) as pool:
        resultats = list(pool.map(sur, echantillon))
    ecrire_sorties(resultats, args.sortie, adresses_retirees, complet=args.complet)


def refiltrer(anciens: list[dict], cliniques: list[dict]) -> list[dict]:
    """Recalcule le choix de chaque clinique lue à partir des adresses déjà
    classées (les nominatives, masquées, ne sont jamais choisies) ; les
    cliniques retirées depuis le relevé disparaissent."""
    par_cle = {cle(c): c for c in cliniques}
    resultats = []
    for r in anciens:
        c = par_cle.get(r['cle'])
        if not c:
            continue
        if r['etat'] == 'lu':
            url = (r.get('pages_lues') or [r['site']])[0]
            r['choix'] = choisir(r['adresses'], mots_de_la_clinique(c, url), r.get('reseau', False),
                                 c.get('nom', ''), c.get('ville', ''))
        resultats.append(r)
    return resultats


def ecrire_sorties(resultats: list[dict], dossier: Path, adresses_retirees: set[str],
                   complet: bool) -> None:
    for r in resultats:                       # retrait demandé pour une adresse précise
        if r.get('choix', {}).get('adresse') in adresses_retirees:
            r['choix'] = {'adresse': None, 'motif': 'retrait demandé'}
    log.info("%d cliniques rattachées à la société de leur réseau", appliquer_reseaux(resultats))

    if complet:
        jour = date.today().isoformat()
        sortie = {r['cle']: {'courriel': r['choix']['adresse'], 'releve': jour,
                             'page': next((v['pages'][0] for v in r['adresses']
                                           if v['adresse'] == r['choix']['adresse']), r['site'])}
                  for r in sorted(resultats, key=lambda r: r['cle']) if retenue(r)}
        COURRIELS.write_text(json.dumps(sortie, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        log.info("%d adresses écrites dans %s", len(sortie), COURRIELS)

    dossier.mkdir(parents=True, exist_ok=True)
    suffixe = '-complet' if complet else ''
    (dossier / f'resultats{suffixe}.json').write_text(
        json.dumps(resultats, ensure_ascii=False, indent=1), encoding='utf-8')
    (dossier / f'rapport{suffixe}.md').write_text(rapport(resultats), encoding='utf-8')
    if _exemple_api:
        (dossier / 'annuaire-exemple.json').write_text(
            json.dumps(_exemple_api[:1], ensure_ascii=False, indent=1)[:20000], encoding='utf-8')
    log.info("rapport écrit dans %s", dossier)


if __name__ == '__main__':
    main()
