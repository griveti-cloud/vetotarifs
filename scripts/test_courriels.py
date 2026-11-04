"""Contrôles hors ligne du tri des adresses de contact (collecter_courriels.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from collecter_courriels import (choisir, classer, extraire, liens_a_suivre, masquer,  # noqa: E402
                                 mots_de_la_clinique, nature_domaine, nom_de_personne,
                                 personne_morale, prefixe_clinique, valide, appliquer_reseaux,
                                 retenue, porte_un_signe)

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


def test_essai_du_3_novembre():
    """Erreurs relevées à la relecture du premier essai."""
    # Photographe de Villeneuve-lès-Avignon dans les mentions légales d'une clinique.
    such = {'nom': 'Veterinaires Such Et Associés', 'ville': 'Villeneuve-lès-Avignon'}
    m = mots_de_la_clinique(such, 'https://cmcveto.com/')
    assert nature_domaine('photographe-avignon-vaucluse.fr', 'https://cmcveto.com/', m,
                          such['ville']) == 'tiers'
    assert nature_domaine('veto-avignon.fr', 'https://cmcveto.com/', m, such['ville']) == 'nom'
    # Réseau Mon Véto : l'adresse du groupe n'est pas celle de la clinique ; celle
    # de la clinique, faite de son nom, est la bonne.
    site = 'https://www.veterinaire-monveto.com/cliniques/clinique-veterinaire-la-foret/'
    foret = {'nom': 'Clinique Vétérinaire Evreux La Forêt', 'ville': 'Le Vieil-Évreux'}
    m = mots_de_la_clinique(foret, site)
    vues = []
    for a in ('contact@groupemonveto.com', 'laforet@veterinaire-monveto.com'):
        local, _, dom = a.partition('@')
        vues.append({'adresse': a, 'classe': classer(local, m),
                     'domaine': nature_domaine(dom, site, m, foret['ville'])})
    assert vues[0]['domaine'] == 'nom' and vues[1]['classe'] == 'nom_clinique', vues
    assert choisir(vues, m, reseau=True)['adresse'] == 'laforet@veterinaire-monveto.com'
    assert choisir(vues[:1], m, reseau=True)['motif'] == "seulement l'adresse du réseau"
    # « clinique » ne suffit pas à désigner une clinique précise d'un réseau.
    soisy = {'nom': 'Clinique Véterinaire', 'ville': 'Soisy-sous-Montmorency'}
    m = mots_de_la_clinique(soisy, 'https://univet.fr/clinique/soisy/')
    v = [{'adresse': 'cliniqueveterinaire2@univet.fr', 'classe': 'generique', 'domaine': 'site'}]
    assert choisir(v, m, reseau=True)['adresse'] is None
    # Noms des vétérinaires dans le nom de la clinique.
    assert nom_de_personne('Clinique Vétérinaire du Parc Drs Bétizeau Blanchard Bobet')
    # Nom d'un dirigeant, même accolé à un mot générique.
    m = mots_de_la_clinique(LILAS, SITE)
    assert classer('cliniquemartin', m | {'martin'}, personnes={'martin', 'paul'}) == 'nominative'
    assert classer('martin', set(), 'martin', personnes={'martin'}) == 'nominative'
    # Entrepreneur individuel et indivision : pas des personnes morales.
    assert not personne_morale('1000') and not personne_morale('2210')
    assert personne_morale('5485') and personne_morale('6585') and personne_morale('9220')


def test_reseaux():
    """Une clinique de réseau non rapprochée prend la société du réseau si deux
    autres cliniques du même site y sont rattachées ; sinon elle reste inconnue."""
    def r(site, statut, siren=None):
        f = {'statut': statut}
        if siren:
            f['entreprises'] = [{'nom': 'MON VETO', 'siren': siren, 'nature_juridique': '5710'}]
        return {'site': site, 'reseau': True, 'etat': 'lu', 'forme': f,
                'choix': {'adresse': 'x@veterinaire-monveto.com'}}
    base = 'https://www.veterinaire-monveto.com/cliniques/'
    res = [r(base + 'a/', 'societe', '1'), r(base + 'b/', 'societe', '1'), r(base + 'c/', 'inconnue')]
    assert appliquer_reseaux(res) == 1 and retenue(res[2])
    seul = [r(base + 'a/', 'societe', '1'), r(base + 'c/', 'inconnue')]
    assert appliquer_reseaux(seul) == 0 and not retenue(seul[1])


def test_collecte_du_3_novembre():
    """Cas relevés à la relecture de la collecte complète."""
    # Site d'une auto-école attribué par erreur à la clinique « Lancier ».
    assert not porte_un_signe('autoecolerichard13@hotmail.com', 'Lancier', 'Marseille')
    assert not porte_un_signe('contact@autoecolerichard.fr', 'Lancier', 'Marseille')
    vues = [{'adresse': 'contact@autoecolerichard.fr', 'classe': 'generique', 'domaine': 'site'}]
    assert choisir(vues, set(), nom='Lancier', ville='Marseille')['motif'] == \
        'adresse sans rapport visible avec la clinique'
    # Sigles et noms accolés : bien la clinique.
    for a, nom, ville in (('contact@cvdl.fr', 'Clinique Vétérinaire Du Lycée', 'Pibrac'),
                          ('contact@ricetrac.fr', 'Clinique Vétérinaire Ric et Rac', 'Le Cannet'),
                          ('contact@aunys.fr', 'Clinique vétérinaire Aunys', 'Caen'),
                          ('contact@oscaretcompagnie.fr', 'Clinique Oscar & Compagnie', 'Niort'),
                          ('chatou@monreseau.fr', 'Clinique des Lilas', 'Chatou')):
        assert porte_un_signe(a, nom, ville), a
    # Adresse mal écrite par le site : ni corrigée ni retenue.
    vues = [{'adresse': 'contact@www.mysweetvet.com', 'classe': 'generique', 'domaine': 'site'}]
    assert choisir(vues, set())['adresse'] is None


def test_domaines():
    m = mots_de_la_clinique(LILAS, SITE)
    assert nature_domaine('clinique-lilas.fr', SITE, m) == 'site'
    assert nature_domaine('orange.fr', SITE, m) == 'messagerie'
    assert nature_domaine('agence-web.fr', SITE, m, 'Chatou') == 'tiers'
    assert nature_domaine('veto-chatou.fr', SITE, m, 'Chatou') == 'nom'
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
