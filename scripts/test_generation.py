"""
test_generation.py — Contrôles de non-régression
=================================================
Chaque test correspond à un incident réellement survenu en production.
Aucune dépendance externe : exécution avec `python3 scripts/test_generation.py`.

Usage :
    python3 scripts/test_generation.py
    → code de sortie 0 si tout passe, 1 sinon
"""
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REP = Path(__file__).parent.parent
echecs: list[str] = []


def verifier(condition: bool, libelle: str, detail: str = ''):
    if condition:
        print(f"  ✓ {libelle}")
    else:
        print(f"  ✗ {libelle}" + (f" — {detail}" if detail else ''))
        echecs.append(libelle)


def generer(sortie: Path, acte: str, ville: str) -> str:
    """Génère une page et retourne son HTML."""
    import os
    env = dict(os.environ, VETO_SORTIE=str(sortie))
    subprocess.run([sys.executable, str(REP / 'scripts' / 'generation.py'),
                    '--acte', acte, '--ville', ville],
                   check=True, capture_output=True, env=env)
    return (sortie / 'tarifs' / acte / ville / 'index.html').read_text(encoding='utf-8')


def test_structure_html(html: str):
    """Le script s'était retrouvé dans <title> : le bloc Jinja était mal fermé."""
    titre = re.search(r'<title>(.*?)</title>', html, re.S)
    verifier(titre is not None, "Balise <title> présente")
    if titre:
        verifier('<script' not in titre.group(1),
                 "Aucun script dans le titre",
                 "un bloc Jinja mal fermé absorbe le contenu suivant")
        verifier(len(titre.group(1)) <= 75,
                 f"Titre de longueur raisonnable ({len(titre.group(1))} car.)")
    verifier(html.count('<h1') == 1, f"Un seul H1 ({html.count('<h1')})")
    verifier(html.count('<html') == 1 and html.count('</html>') == 1,
             "Document HTML unique et fermé")


def test_donnees_visibles(html: str):
    """Les tarifs aberrants et les virgules orphelines étaient visibles."""
    prix = [int(x) for x in re.findall(r'class="montant">(\d+)€', html)]
    if prix:
        verifier(min(prix) >= 15, f"Aucun tarif invraisemblable (min {min(prix)} €)")
        verifier(max(prix) <= 3000, f"Aucun tarif hors échelle (max {max(prix)} €)")
    adresses = re.findall(r'class="carte-adresse">(.*?)</div>', html)
    orphelines = [a for a in adresses if a.strip().endswith(',')]
    verifier(not orphelines, "Aucune virgule orpheline dans les adresses",
             f"{len(orphelines)} cas")


def test_coherence_rayon(html: str):
    """Le rayon annoncé ne correspondait pas aux cliniques listées."""
    m = re.search(r'rayon de <span id="rayon-texte">(\d+)</span>', html)
    if not m:
        return
    rayon = int(m.group(1))
    distances = [float(x) for x in re.findall(r'data-dist="([\d.]+)"', html)]
    hors = [d for d in distances if d > 80]
    verifier(not hors, "Aucune clinique au-delà du plus grand palier",
             f"{len(hors)} cas, max {max(hors) if hors else 0} km")
    verifier(rayon in (10, 20, 30, 50, 80), f"Rayon annoncé valide ({rayon} km)")


def test_css_applique(html: str):
    """Une collision de classes avait cassé l'affichage des puces."""
    css = (REP / 'static' / 'css' / 'style.css').read_text(encoding='utf-8')
    for classe in re.findall(r'class="(puce|carte|filtre-btn)[ "]', html):
        verifier(f'.{classe}' in css, f"Classe .{classe} définie dans le CSS")
        break
    # Une classe ne doit pas être définie deux fois avec des dimensions incompatibles
    doublons = [c for c in ('puce', 'pastille')
                if len(re.findall(rf'^\.{c} \{{', css, re.M)) > 1]
    verifier(not doublons, "Aucune classe définie deux fois", str(doublons))


def test_formulaires(html: str):
    """Un identifiant Formspree vide envoie les contributions dans le vide."""
    ids = re.findall(r'formspree\.io/f/([a-z]*)', html)
    verifier(ids, "Au moins un formulaire présent")
    verifier(all(len(i) >= 6 for i in ids),
             "Tous les identifiants Formspree sont renseignés", str(ids))


def test_indexation(sortie: Path):
    """Une page sans tarif ne doit pas être proposée à l'indexation."""
    html_sans = generer(sortie, 'detartrage-chat', 'marseille')
    a_des_prix = 'class="montant">' in html_sans
    en_noindex = 'noindex' in html_sans
    verifier(a_des_prix or en_noindex,
             "Page sans tarif marquée noindex",
             "une page sans prix ne doit pas solliciter l'indexation")


def _texte_visible(html: str) -> str:
    """Texte réellement lu par un visiteur : scripts et balises retirés."""
    import html as _h
    h = re.sub(r'<script.*?</script>', '', html, flags=re.S)
    h = re.sub(r'<style.*?</style>', '', h, flags=re.S)
    return _h.unescape(re.sub(r'<[^>]+>', ' ', h))


def _json_ld(html: str):
    m = re.search(r'application/ld\+json[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


def test_donnees_structurees(html: str):
    """
    Le JSON-LD était écrit à la main dans le gabarit : Jinja y échappait les
    apostrophes en « &#39; », qui partaient telles quelles vers Google. Et le
    balisage FAQPage annonçait des questions absentes de la page, ce que les
    consignes Google interdisent.
    """
    brut = re.search(r'application/ld\+json[^>]*>(.*?)</script>', html, re.S)
    verifier(brut is not None, "Données structurées présentes")
    if not brut:
        return
    entites = sorted(set(re.findall(r'&#?\w+;', brut.group(1))))
    verifier(not entites, "JSON-LD sans entité HTML échappée",
             f"entités trouvées : {entites}")

    donnees = _json_ld(html)
    types = {b.get('@type') for b in donnees.get('@graph', [])}
    verifier('BreadcrumbList' in types, "Fil d'Ariane balisé")

    visible = _texte_visible(html)
    faq = next((b for b in donnees.get('@graph', [])
                if b.get('@type') == 'FAQPage'), None)
    if faq:
        absents = [q['name'] for q in faq['mainEntity']
                   if q['name'] not in visible
                   or q['acceptedAnswer']['text'] not in visible]
        verifier(not absents,
                 "Chaque question balisée figure dans la page visible",
                 f"{len(absents)} absente(s) : {absents[:2]}")


def test_liens_internes(sortie: Path):
    """
    Le pied de page renvoyait vers /contact/, page jamais générée : une 404
    liée depuis les 14 760 pages du site.
    """
    gabarits = (REP / 'gabarits').glob('*.html')
    cibles = set()
    for g in gabarits:
        cibles |= set(re.findall(r'href="(/[a-z0-9/-]*)"',
                                 g.read_text(encoding='utf-8')))
    morts = []
    for c in sorted(cibles):
        chemin = sortie / c.strip('/') / 'index.html' if c != '/' else sortie / 'index.html'
        if not chemin.exists():
            morts.append(c)
    verifier(not morts, "Aucun lien interne vers une page absente",
             f"introuvable(s) : {morts}")


def test_titres_seo(sortie: Path):
    """
    Les pages nationales portaient un titre sans prix, tronqué à 76 caractères :
    0,66 % de clics contre 2,83 % pour les pages locales, qui affichent le leur.
    """
    pages = sorted((sortie / 'tarifs').glob('*/index.html'))
    verifier(len(pages) >= 10, f"Pages nationales générées ({len(pages)})")
    trop_longs, sans_prix = [], []
    import html as _h
    for p in pages:
        t = re.search(r'<title>(.*?)</title>', p.read_text(encoding='utf-8'), re.S)
        if not t:
            continue
        titre = _h.unescape(t.group(1))
        if len(titre) > 60:
            trop_longs.append((p.parent.name, len(titre)))
        if '€' not in titre and p.parent.name != 'garde-veterinaire':
            sans_prix.append(p.parent.name)
    verifier(not trop_longs, "Titres nationaux sous 60 caractères", str(trop_longs))
    verifier(not sans_prix, "Titres nationaux portant un prix", str(sans_prix))


def test_donnees_sources():
    """Les fichiers de données doivent rester cohérents entre eux."""
    cl = json.loads((REP / 'data' / 'cliniques_france.json').read_text(encoding='utf-8'))
    actes = json.loads((REP / 'data' / 'actes.json').read_text(encoding='utf-8'))
    ids_actes = {a['id'] for a in actes}

    # Le titre des pages nationales est construit à partir de libelle_national :
    # un acte sans ce champ retomberait sur un titre dégradé, sans espèce.
    sans_libelle = [a['id'] for a in actes if not a.get('libelle_national')]
    verifier(not sans_libelle, "Chaque acte a un libellé national",
             str(sans_libelle))

    verifier(len(cl) > 3000, f"Base de cliniques peuplée ({len(cl)})")
    verifier(all(c.get('lat') and c.get('lon') for c in cl),
             "Toutes les cliniques ont des coordonnées")
    verifier(all(c.get('ville') for c in cl), "Toutes les cliniques ont une ville")

    inconnus = {t.get('acte_id') for c in cl for t in c.get('tarifs', [])
                if t.get('acte_id') and t['acte_id'] not in ids_actes}
    verifier(not inconnus, "Aucun tarif rattaché à un acte inexistant", str(inconnus))

    sans_seo = [a['id'] for a in actes if not a.get('libelle_seo')]
    verifier(not sans_seo, "Tous les actes ont un libellé de référencement", str(sans_seo))



def test_securite(html: str):
    """La politique de sécurité interdit tout code en ligne."""
    verifier('<script>' not in html, "Aucun script en ligne",
             "bloqué par la politique de sécurité du contenu")
    verifier('style="' not in html, "Aucun attribut style en ligne")
    verifier('onclick=' not in html, "Aucun gestionnaire d'événement en ligne")
    verifier('fonts.googleapis' not in html and 'fonts.gstatic' not in html,
             "Aucune police servie par un tiers")
    entetes = (REP / 'static' / '_headers').read_text(encoding='utf-8')
    for e in ('Strict-Transport-Security', 'Content-Security-Policy',
              'X-Frame-Options', 'Permissions-Policy'):
        verifier(e in entetes, f"En-tête {e} déclaré")
    verifier("'unsafe-inline'" not in entetes.split('script-src')[1].split(';')[0],
             "Politique sans 'unsafe-inline' pour les scripts")


def test_accessibilite(html: str):
    """Repères, états et annonces attendus par les technologies d'assistance."""
    verifier('lien-evitement' in html, "Lien d'évitement présent")
    verifier('<main id="contenu"' in html, "Balise <main> identifiée")
    verifier('aria-pressed' in html, "État des boutons bascule annoncé")
    verifier('aria-live' in html, "Compteur de résultats annoncé")
    verifier('lang="fr"' in html, "Langue du document déclarée")


def test_scalabilite():
    """Cloudflare Pages plafonne à 20 000 fichiers par déploiement."""
    villes = json.loads((REP / 'data' / 'villes.json').read_text(encoding='utf-8'))
    actes = json.loads((REP / 'data' / 'actes.json').read_text(encoding='utf-8'))
    n = len([v for v in villes if v.get('lat')]) * len(actes) + 60
    verifier(n < 18500, f"Marge suffisante sous le plafond Cloudflare ({n} fichiers)",
             "au-delà de 18 500, prévoir un découpage ou un plan payant")


def main():
    print("Contrôles de non-régression VétoTarifs\n")
    with tempfile.TemporaryDirectory() as tmp:
        sortie = Path(tmp)
        html = generer(sortie, 'consultation', 'viroflay')

        print("Structure HTML")
        test_structure_html(html)
        print("\nDonnées affichées")
        test_donnees_visibles(html)
        print("\nCohérence du rayon")
        test_coherence_rayon(html)
        print("\nFeuille de style")
        test_css_applique(html)
        print("\nFormulaires")
        test_formulaires(html)
        print("\nIndexation")
        test_indexation(sortie)
        print("\nDonnées structurées")
        test_donnees_structurees(html)

        # Les contrôles suivants portent sur les pages d'index : il faut les
        # produire. Quelques secondes, sans les 14 760 pages locales.
        import os
        subprocess.run([sys.executable, str(REP / 'scripts' / 'pages_annexes.py')],
                       check=True, capture_output=True,
                       env=dict(os.environ, VETO_SORTIE=str(sortie)))
        print("\nTitres des pages nationales")
        test_titres_seo(sortie)
        print("\nMaillage interne")
        test_liens_internes(sortie)
        print("\nDonnées structurées des pages d'index")
        test_donnees_structurees(
            (sortie / 'tarifs' / 'index.html').read_text(encoding='utf-8'))
        print("\nSécurité")
        test_securite(html)
        print("\nAccessibilité")
        test_accessibilite(html)
        print("\nFichiers de données")
        test_donnees_sources()
        print("\nScalabilité")
        test_scalabilite()

    print()
    if echecs:
        print(f"❌ {len(echecs)} contrôle(s) en échec :")
        for e in echecs:
            print(f"   - {e}")
        sys.exit(1)
    print("✅ Tous les contrôles passent.")


if __name__ == '__main__':
    main()
