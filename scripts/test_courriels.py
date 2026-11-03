"""Contrôles hors ligne du tri des adresses de contact (collecter_courriels.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from collecter_courriels import (choisir, classer, extraire, liens_a_suivre, masquer,  # noqa: E402
                                 mots_de_la_clinique, nature_domaine, nom_de_personne,
                                 prefixe_clinique, valide)

LILAS = {'nom': 'Clinique Vétérinaire des Lilas', 'ville': 'Chatou', 'code_postal': '78400'}
SITE = 'https://www.clinique-lilas.fr/'


def test_extraction():
    html = """<html><head><title>x contact@titre.fr</title></head><body>
      <a href="mailto:Contact@Clinique-Lilas.fr?subject=RDV">Écrivez-nous</a>
      <p>Accueil : accueil@clinique-lilas.fr</p>
      <img src="logo@2x.png">
      <script>var a = "cache@clinique-lilas.fr";</script>
      <!-- ancien@clinique-lilas.fr -->
      <a href="/cdn-cgi/l/email-protection#1a2b3c">[email protected]</a>
      <p>dr [at] exemple.fr</p></body></html>"""
    liens, texte, proteges = extraire(html)
    assert liens == {'contact@clinique-lilas.fr'}, liens
    assert texte == {'accueil@clinique-lilas.fr'}, texte        # ni script, ni commentaire, ni titre
    assert proteges == 2, proteges                                # comptées, jamais décodées
    assert not valide('logo@2x.png') and not valide('a@example.com')


def test_classes():
    m = mots_de_la_clinique(LILAS, SITE)
    attendu = {
        'contact': 'generique', 'accueil': 'generique', 'cliniquedeslilas': 'generique',
        'veto.chatou': 'generique', 'cv.lilas': 'generique', 'contact78': 'generique',
        'lilas': 'nom_clinique',
        'dr.martin': 'nominative', 'drmartin': 'nominative', 'jean.dupont': 'nominative',
        'sophie': 'indeterminee',
        'no-reply': 'exclue', 'recrutement': 'exclue', 'votre.email': 'exclue', 'rgpd': 'exclue',
    }
    for local, classe in attendu.items():
        assert classer(local, m) == classe, (local, classer(local, m), classe)
    # La marque du site, reprise telle quelle, désigne la clinique.
    assert classer('vetocolomby', set(), 'vetocolomby') == 'generique'


def test_nom_de_personne():
    assert nom_de_personne('Coudert Laurence')
    assert nom_de_personne('Dr Bath, AB Vet - Cabinet Vétérinaire')
    assert not nom_de_personne('Clinique Vétérinaire du Fier')
    # Le nom d'un vétérinaire ne rend pas générique l'adresse qui le porte.
    m = mots_de_la_clinique({'nom': 'Coudert Laurence', 'ville': 'Annecy'}, 'https://vetissimo.fr/')
    assert classer('laurence.coudert', m) == 'nominative'


def test_domaines():
    m = mots_de_la_clinique(LILAS, SITE)
    assert nature_domaine('clinique-lilas.fr', SITE, m) == 'site'
    assert nature_domaine('orange.fr', SITE, m) == 'messagerie'
    assert nature_domaine('agence-web.fr', SITE, m) == 'tiers'
    assert masquer('jean.dupont@orange.fr') == 'j***.d*****@orange.fr'


def test_choix():
    vues = [{'adresse': 'contact@clinique-lilas.fr', 'classe': 'generique', 'domaine': 'site'},
            {'adresse': 'contact@agence-web.fr', 'classe': 'generique', 'domaine': 'tiers'},
            {'adresse': 'j***@orange.fr', 'classe': 'nominative', 'domaine': 'messagerie'}]
    m = mots_de_la_clinique(LILAS, SITE)
    assert choisir(vues, m)['adresse'] == 'contact@clinique-lilas.fr'
    # Page de réseau : l'adresse générale du réseau n'est pas celle de la clinique.
    reseau = [{'adresse': 'contact@monreseau.fr', 'classe': 'generique', 'domaine': 'site'}]
    assert choisir(reseau, m, reseau=True)['adresse'] is None
    reseau.append({'adresse': 'chatou@monreseau.fr', 'classe': 'generique', 'domaine': 'site'})
    assert choisir(reseau, m, reseau=True)['adresse'] == 'chatou@monreseau.fr'
    # Page qui liste les adresses de dix cliniques : aucune n'est sûre.
    liste = [{'adresse': f'contact{i}@monreseau.fr', 'classe': 'generique', 'domaine': 'site'}
             for i in range(10)]
    assert choisir(liste, m)['adresse'] is None


def test_liens():
    assert prefixe_clinique('https://www.clinique-lilas.fr/') == ''
    assert prefixe_clinique('http://www.clinique.fr/index.html') == ''
    assert prefixe_clinique('https://www.reseau.com/cliniques/lilas/?utm_source=gmb') == '/cliniques/lilas'
    html = """<a href="/contact">Contact</a><a href="/mentions-legales">Mentions</a>
              <a href="/blog">Blog</a><a href="https://autre.fr/contact">x</a>"""
    assert liens_a_suivre(html, SITE, SITE) == ['https://www.clinique-lilas.fr/contact',
                                               'https://www.clinique-lilas.fr/mentions-legales']
    page = 'https://www.reseau.com/cliniques/lilas/'
    html = """<a href="/contact">Contact du réseau</a><a href="/cliniques/lilas/contact">Contact</a>"""
    assert liens_a_suivre(html, page, page) == ['https://www.reseau.com/cliniques/lilas/contact']


if __name__ == '__main__':
    for nom, f in list(globals().items()):
        if nom.startswith('test_'):
            f()
            print('ok', nom)
