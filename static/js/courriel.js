// Lien « Écrire » des fiches de cliniques. L'adresse est encodée dans la page
// (scripts/courriels.py) pour ne pas être ramassée par les robots ; un clic
// la révèle sous forme de lien d'écriture, que le visiteur peut aussi copier.
// Écoute déléguée : vaut aussi pour les fiches ajoutées par liste.js.
(function () {
  'use strict';
  document.addEventListener('click', function (e) {
    var b = e.target.closest ? e.target.closest('button.carte-ecrire') : null;
    if (!b) return;
    var adresse;
    try {
      adresse = atob(b.getAttribute('data-c')).split('').reverse().join('');
    } catch (err) {
      return;
    }
    var a = document.createElement('a');
    a.className = 'carte-ecrire';
    a.href = 'mailto:' + adresse;
    a.textContent = '✉ ' + adresse;
    b.parentNode.replaceChild(a, b);
    a.focus();
  });
})();
