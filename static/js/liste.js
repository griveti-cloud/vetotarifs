// Arrivée depuis la recherche pour une commune sans page dédiée
// (?depuis=Villiers-Saint-Frédéric&km=6) : on le dit avant la liste.
(function () {
  var params = new URLSearchParams(window.location.search);
  var depuis = params.get('depuis');
  var colonne = document.querySelector('[data-ville-page]');
  if (!depuis || !colonne) return;
  var ville = colonne.getAttribute('data-ville-page');
  var km = parseInt(params.get('km'), 10);
  var avis = document.createElement('p');
  avis.className = 'avis-depuis';
  avis.textContent = depuis + ' n\'a pas de page dédiée : voici les cliniques autour de ' +
    ville + (km > 0 ? ', la ville la plus proche (' + km + ' km)' : '') +
    '. Les distances indiquées sont calculées depuis ' + ville + '.';
  colonne.insertBefore(avis, colonne.firstChild);
})();

(function () {
  var racine = document.getElementById('liste');
  var PAR_PAGE = parseInt(racine.dataset.parPage, 10);
  var rayon = parseFloat(racine.dataset.rayon);
  var tri = racine.dataset.tri, filtre = 'tous', page = 0;

  var liste = racine;
  var cartes = liste ? Array.prototype.slice.call(liste.querySelectorAll('.carte')) : [];

  function val(c, attr) { var v = c.getAttribute(attr); return v === '' || v === null ? null : parseFloat(v); }

  // Cliniques retenues : dans le rayon choisi et conformes au filtre courant
  function retenues() {
    return cartes.filter(function (c) {
      if (val(c, 'data-dist') > rayon) return false;
      var sans = c.classList.contains('sans-tarif');
      if (filtre === 'avec') return !sans;
      if (filtre === 'sans') return sans;
      return true;
    });
  }

  function trier(liste_) {
    var copie = liste_.slice();
    copie.sort(function (a, b) {
      if (tri === 'distance') return val(a, 'data-dist') - val(b, 'data-dist');
      // Par prix : les cliniques sans tarif passent après, classées par distance
      var pa = val(a, 'data-prix'), pb = val(b, 'data-prix');
      if (pa === null && pb === null) return val(a, 'data-dist') - val(b, 'data-dist');
      if (pa === null) return 1;
      if (pb === null) return -1;
      return pa - pb;
    });
    return copie;
  }

  function mediane(t) {
    if (!t.length) return 0;
    var s = t.slice().sort(function (a, b) { return a - b; }), n = s.length;
    return n % 2 ? s[(n - 1) / 2] : Math.round((s[n / 2 - 1] + s[n / 2]) / 2);
  }

  function majStats(visibles) {
    var prix = visibles.map(function (c) { return val(c, 'data-prix'); })
                       .filter(function (p) { return p !== null; });
    var bloc = document.getElementById('chiffres');
    if (bloc) bloc.style.display = prix.length ? '' : 'none';
    if (!prix.length) return;
    var mn = Math.min.apply(null, prix), mx = Math.max.apply(null, prix);
    var maj = {'stat-min': mn, 'stat-med': mediane(prix), 'stat-max': mx};
    for (var id in maj) { var e = document.getElementById(id); if (e) e.textContent = maj[id]; }
    // Le bandeau du lien commercial cite la même médiane
    document.querySelectorAll('[data-stat="med"]').forEach(function (e) { e.textContent = maj['stat-med']; });

    // L'encart « moins chère » suit le rayon choisi
    var moins = trier(visibles.filter(function (c) { return val(c, 'data-prix') !== null; }))[0];
    var enc = document.getElementById('encart');
    if (enc && moins) {
      enc.style.display = '';
      var set = function (id, txt) { var e = document.getElementById(id); if (e) e.textContent = txt; };
      set('enc-nom', moins.getAttribute('data-nom'));
      set('enc-montant', moins.getAttribute('data-prix'));
      // Type d'examen quand le libellé le précise (échographie cardiaque, de gestation…)
      var ea = document.getElementById('enc-acte');
      if (ea) ea.textContent = (moins.getAttribute('data-type') || ea.getAttribute('data-defaut') || '').toLowerCase();
      var v = moins.getAttribute('data-ville'), d = moins.getAttribute('data-dist');
      set('enc-loc', '📍 ' + v + ' — ' + d + ' km');
      var lien = document.getElementById('enc-cta');
      if (lien) lien.href = 'https://www.google.com/maps/dir/?api=1&destination='
                          + moins.getAttribute('data-lat') + ',' + moins.getAttribute('data-lon');
    } else if (enc) { enc.style.display = 'none'; }
  }

  function majPastillesRayon() {
    // Un rayon sans aucune clinique est proposé mais désactivé
    var p = document.querySelectorAll('#puces-rayon .puce');
    Array.prototype.forEach.call(p, function (b) {
      var r = parseFloat(b.getAttribute('data-rayon'));
      var n = cartes.filter(function (c) { return val(c, 'data-dist') <= r; }).length;
      b.disabled = n === 0;
      b.classList.toggle('on', r === rayon);
      b.setAttribute('aria-pressed', r === rayon ? 'true' : 'false');
    });
  }

  function majCompteurs(dansRayon) {
    var avec = dansRayon.filter(function (c) { return !c.classList.contains('sans-tarif'); }).length;
    var maj = {'cpt-toutes': dansRayon.length, 'cpt-avec': avec, 'cpt-sans': dansRayon.length - avec};
    for (var id in maj) { var e = document.getElementById(id); if (e) e.textContent = maj[id]; }
    var r = document.getElementById('rayon-texte');
    if (r) r.textContent = rayon;
  }

  function afficher() {
    var sel = trier(retenues());
    var fin = (page + 1) * PAR_PAGE;

    cartes.forEach(function (c) { c.style.display = 'none'; c.classList.remove('carte-top'); });
    sel.slice(0, fin).forEach(function (c) { liste.appendChild(c); c.style.display = ''; });

    // Distinguer la moins chère uniquement quand le tri est le prix
    sel.forEach(function (c) {
      var t = c.querySelector('.trophee'), l = c.querySelector('.libelle-prix');
      var b = c.querySelector('.badge-prix');
      if (t) t.textContent = '';
      if (l) l.textContent = 'Tarif documenté :';
      if (b) b.classList.remove('badge-top');
    });
    if (tri === 'prix' && sel.length && val(sel[0], 'data-prix') !== null) {
      var p = sel[0];
      var t = p.querySelector('.trophee'), l = p.querySelector('.libelle-prix');
      var b = p.querySelector('.badge-prix');
      if (t) t.textContent = '🏆 ';
      if (l) l.textContent = 'Meilleur prix :';
      if (b) b.classList.add('badge-top');
      p.classList.add('carte-top');
    }

    var vues = Math.min(fin, sel.length);
    var cpt = document.getElementById('compteur');
    if (cpt) cpt.textContent = vues + ' / ' + sel.length + ' cliniques';
    var btn = document.getElementById('btn-plus');
    if (btn) {
      btn.hidden = vues >= sel.length;
      btn.textContent = 'Voir les ' + Math.min(PAR_PAGE, sel.length - vues) + ' cliniques suivantes \u2192';
    }

    var dansRayon = cartes.filter(function (c) { return val(c, 'data-dist') <= rayon; });
    majCompteurs(dansRayon);
    majStats(dansRayon);
    majPastillesRayon();
  }

  document.querySelectorAll('#puces-rayon .puce').forEach(function (b) {
    b.addEventListener('click', function () {
      if (b.disabled) return;
      rayon = parseFloat(b.getAttribute('data-rayon')); page = 0; afficher();
    });
  });
  document.querySelectorAll('#puces-tri .puce').forEach(function (b) {
    b.addEventListener('click', function () {
      document.querySelectorAll('#puces-tri .puce').forEach(function (x) { x.classList.remove('on'); });
      b.classList.add('on');
      document.querySelectorAll('#puces-tri .puce').forEach(function (x) {
        x.setAttribute('aria-pressed', x === b ? 'true' : 'false'); });
      tri = b.getAttribute('data-tri'); page = 0; afficher();
    });
  });

  // Écouteurs délégués : aucun gestionnaire en ligne, donc pas besoin
  // d'autoriser 'unsafe-inline' dans la politique de sécurité.
  document.querySelectorAll('.filtre-btn[data-filtre]').forEach(function (b) {
    b.addEventListener('click', function () {
      document.querySelectorAll('.filtre-btn').forEach(function (x) { x.classList.remove('on'); });
      b.classList.add('on');
      b.setAttribute('aria-pressed', 'true');
      filtre = b.getAttribute('data-filtre'); page = 0; afficher();
    });
  });

  var btnPlus = document.querySelector('[data-action="plus"]');
  if (btnPlus) btnPlus.addEventListener('click', function () {
    var suivante = trier(retenues())[(page + 1) * PAR_PAGE];
    page++; afficher();
    if (suivante) setTimeout(function () {
      suivante.scrollIntoView({behavior: 'smooth', block: 'start'});
    }, 60);
  });

  function ouvrirContrib(nom) {
    var titre = document.getElementById('modal-titre');
    var champ = document.getElementById('modal-clinique');
    var boite = document.getElementById('modal');
    if (titre) titre.textContent = 'Prix \u2014 ' + nom;
    if (champ) champ.value = nom;
    if (boite) boite.setAttribute('aria-hidden', 'false');
  }
  function fermerContrib() {
    var boite = document.getElementById('modal');
    if (boite) boite.setAttribute('aria-hidden', 'true');
  }
  document.addEventListener('click', function (e) {
    var c = e.target.closest('[data-action="contrib"]');
    if (c) { ouvrirContrib(c.getAttribute('data-clinique')); return; }
    if (e.target.closest('[data-action="fermer-modal"]')) fermerContrib();
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') fermerContrib();
  });

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', afficher);
  else afficher();
})();
