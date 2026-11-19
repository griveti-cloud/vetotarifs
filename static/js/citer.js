/*
 * Bouton « Copier la citation » du bloc _citer.html. Sans presse-papiers
 * accessible (navigateur ancien, page hors HTTPS), le bouton reste caché :
 * le texte de la citation se sélectionne à la main.
 */
(function () {
  'use strict';
  if (!navigator.clipboard || !navigator.clipboard.writeText) return;
  document.querySelectorAll('[data-copier]').forEach(function (b) {
    var cible = document.getElementById(b.getAttribute('data-copier'));
    if (!cible) return;
    var libelle = b.textContent;
    b.hidden = false;
    b.addEventListener('click', function () {
      var texte = cible.textContent.replace(/\s+/g, ' ').trim();
      navigator.clipboard.writeText(texte).then(function () {
        b.textContent = 'Citation copiée';
        setTimeout(function () { b.textContent = libelle; }, 2500);
      }, function () {});
    });
  });
})();
