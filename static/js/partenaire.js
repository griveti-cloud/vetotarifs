// Barre « Lien commercial » en bas d'écran, sur téléphone seulement.
// Elle apparaît une fois le bandeau de tête dépassé, et reste fermée pour la
// visite si le visiteur la ferme.
(function () {
  var barre = document.getElementById('partenaire-barre');
  if (!barre || !window.matchMedia('(max-width: 760px)').matches) return;
  var CLE = 'vt-barre-fermee';
  try { if (sessionStorage.getItem(CLE)) return; } catch (e) { /* stockage indisponible */ }

  var heros = document.querySelector('.heros');
  var seuil = heros ? heros.offsetTop + heros.offsetHeight : 400;
  var ouverte = false;

  function afficher() {
    var dessous = window.scrollY > seuil;
    if (dessous === ouverte) return;
    ouverte = dessous;
    barre.hidden = !dessous;
    document.body.classList.toggle('avec-barre', dessous);
  }

  barre.querySelector('.partenaire-barre-fermer').addEventListener('click', function () {
    barre.hidden = true;
    document.body.classList.remove('avec-barre');
    window.removeEventListener('scroll', afficher);
    try { sessionStorage.setItem(CLE, '1'); } catch (e) { /* stockage indisponible */ }
  });
  window.addEventListener('scroll', afficher, { passive: true });
  afficher();
})();
