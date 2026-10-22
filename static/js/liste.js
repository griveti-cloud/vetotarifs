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
  if (!racine) return;
  var PAR_PAGE = parseInt(racine.dataset.parPage, 10);
  var rayon = parseFloat(racine.dataset.rayon);
  var tri = racine.dataset.tri, filtre = 'tous', page = 0;
  // La synthèse n'est réécrite qu'après un changement de rayon : au chargement,
  // elle est déjà juste, et la réécrire repeindrait l'élément principal (LCP).
  var modifie = false;

  // Nombres exacts par rayon, calculés à la génération : la page ne contient
  // que les cliniques sans tarif les plus proches. Clé : rayon ; valeur :
  // [avec tarif, sans tarif].
  var COMPTES = {};
  try { COMPTES = JSON.parse(racine.dataset.comptes || '{}'); } catch (e) { COMPTES = {}; }
  // Cran « Toute la France » : chiffres nationaux et clinique la moins chère de
  // France. La liste, elle, s'arrête au plus grand rayon écrit dans la page.
  var FRANCE = null, france = false;
  try { FRANCE = racine.dataset.france ? JSON.parse(racine.dataset.france) : null; } catch (e) { FRANCE = null; }

  var liste = racine;
  var cartes = Array.prototype.slice.call(liste.querySelectorAll('.carte'));

  function val(c, attr) { var v = c.getAttribute(attr); return v === '' || v === null ? null : parseFloat(v); }
  function pl(n) { return n > 1 ? 's' : ''; }
  // « 18,2 km » : même écriture que la page générée
  function km(d) { return Number(d).toFixed(1).replace('.', ','); }
  function ecrire(selecteur, texte) {
    document.querySelectorAll(selecteur).forEach(function (e) { e.textContent = texte; });
  }

  function dansLeRayon() {
    if (france) return cartes.slice();
    return cartes.filter(function (c) { return val(c, 'data-dist') <= rayon; });
  }

  function comptes(dans) {
    var c = COMPTES[String(france ? PALIERS[PALIERS.length - 1] : rayon)];
    if (c) return {avec: c[0], sans: c[1]};
    var avec = dans.filter(function (x) { return !x.classList.contains('sans-tarif'); }).length;
    return {avec: avec, sans: dans.length - avec};
  }

  // Cliniques retenues : dans le rayon choisi et conformes au filtre courant
  function retenues() {
    return dansLeRayon().filter(function (c) {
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
    // Même arrondi que la génération : division entière
    return n % 2 ? s[(n - 1) / 2] : Math.floor((s[n / 2 - 1] + s[n / 2]) / 2);
  }

  function majEncart(nom, prix, type, ville_, dist, tel, lat, lon) {
    ecrire('#enc-nom', nom);
    ecrire('#enc-montant', prix);
    // Type d'examen quand le libellé le précise (échographie cardiaque, de gestation…)
    var ea = document.getElementById('enc-acte');
    if (ea) ea.textContent = (type || ea.getAttribute('data-defaut') || '').toLowerCase();
    ecrire('#enc-loc', '📍 ' + (ville_ ? ville_ + ', ' : '') + km(dist) + ' km');
    var lienTel = document.getElementById('enc-tel');
    if (lienTel) {
      lienTel.hidden = !tel;
      lienTel.href = 'tel:' + (tel || '').replace(/ /g, '');
      lienTel.textContent = '📞 ' + (tel || '');
    }
    var lien = document.getElementById('enc-cta');
    if (lien) lien.href = 'https://www.google.com/maps/dir/?api=1&destination=' + lat + ',' + lon;
  }

  function majStats(dans) {
    var tarifees = dans.filter(function (c) { return val(c, 'data-prix') !== null; });
    var prix = tarifees.map(function (c) { return val(c, 'data-prix'); });
    var bloc = document.getElementById('chiffres');
    var enc = document.getElementById('encart');
    var aPrix = france || prix.length > 0;
    if (bloc) bloc.hidden = !aPrix;
    if (enc) enc.hidden = !aPrix;
    // Éléments propres au rayon local (récapitulatif latéral, bandeau, ligne
    // nationale) : masqués plutôt que faux quand il n'y a pas de prix local ou
    // que la synthèse montre la France entière
    var local = !france && prix.length > 0;
    document.querySelectorAll('[data-si-prix]').forEach(function (e) { e.hidden = !local; });
    document.querySelectorAll('[data-sans-prix]').forEach(function (e) { e.hidden = local; });
    // La ligne « En France » ferait doublon avec la synthèse nationale
    document.querySelectorAll('[data-hors-france]').forEach(function (e) { e.hidden = france; });
    var etiquette = document.getElementById('enc-label');
    if (etiquette) etiquette.textContent = france ? '🏆 Clinique la moins chère documentée en France'
                                                  : etiquette.getAttribute('data-local');
    if (france) {
      ecrire('[data-stat="min"]', FRANCE.min);
      ecrire('[data-stat="med"]', FRANCE.med);
      ecrire('[data-stat="max"]', FRANCE.max);
      if (enc) majEncart(FRANCE.nom, FRANCE.prix, FRANCE.type, FRANCE.ville, FRANCE.dist,
                         FRANCE.tel, FRANCE.lat, FRANCE.lon);
      return;
    }
    if (!prix.length) return;
    // Chiffres de la synthèse, de la colonne latérale et du bandeau commercial
    ecrire('[data-stat="min"]', Math.min.apply(null, prix));
    ecrire('[data-stat="med"]', mediane(prix));
    ecrire('[data-stat="max"]', Math.max.apply(null, prix));

    // L'encart « moins chère » suit le rayon choisi : nom, prix, ville,
    // distance, téléphone et itinéraire de la même clinique
    var moins = tarifees.slice().sort(function (a, b) {
      return val(a, 'data-prix') - val(b, 'data-prix') || val(a, 'data-dist') - val(b, 'data-dist');
    })[0];
    if (!enc || !moins) return;
    majEncart(moins.getAttribute('data-nom'), moins.getAttribute('data-prix'), moins.getAttribute('data-type'),
              moins.getAttribute('data-ville'), moins.getAttribute('data-dist'), moins.getAttribute('data-tel'),
              moins.getAttribute('data-lat'), moins.getAttribute('data-lon'));
  }

  function majCompteurs(dans) {
    var n = comptes(dans), total = n.avec + n.sans;
    ecrire('#cpt-toutes', total);
    ecrire('#cpt-avec', n.avec);
    ecrire('#cpt-sans', n.sans);
    ecrire('[data-stat="avec"]', n.avec);
    ecrire('[data-stat="total"]', total);
    ecrire('[data-stat="rayon"]', rayon);
    var bAvec = document.querySelector('.filtre-btn[data-filtre="avec"]');
    var bSans = document.querySelector('.filtre-btn[data-filtre="sans"]');
    if (bAvec) bAvec.hidden = !n.avec;
    if (bSans) bSans.hidden = !n.sans;

    // Cliniques sans tarif non écrites dans la page : on le dit
    var listees = dans.filter(function (c) { return c.classList.contains('sans-tarif'); }).length;
    var note = document.getElementById('note-sans');
    if (note) {
      note.hidden = listees >= n.sans || filtre === 'avec';
      ecrire('#note-listees', listees);
      ecrire('#note-total', n.sans);
    }
    var noteFrance = document.getElementById('note-france');
    if (noteFrance) noteFrance.hidden = !france;

    if (!modifie) return;
    var phrase = document.getElementById('phrase-rayon');
    if (phrase) {
      var txt;
      if (france) txt = FRANCE.n + ' cliniques vétérinaires avec un tarif documenté en France.';
      else {
        txt = total + ' clinique' + pl(total) + ' vétérinaire' + pl(total) + ' dans un rayon de ' + rayon + ' km';
        if (phrase.getAttribute('data-annuaire')) txt += ', avec leur numéro de téléphone.';
        else txt += (n.avec ? ', dont ' + n.avec + ' avec un tarif documenté'
                            : total ? ', aucune avec un tarif documenté' : '') + '.';
      }
      phrase.textContent = txt;
    }
    ecrire('#nb-titre', total + ' clinique' + pl(total));
  }

  // Un filtre devenu vide (aucun prix dans le nouveau rayon) revient à « Toutes »
  function majFiltres() {
    var actif = document.querySelector('.filtre-btn[data-filtre="' + filtre + '"]');
    if (actif && actif.hidden) filtre = 'tous';
    document.querySelectorAll('.filtre-btn[data-filtre]').forEach(function (b) {
      var on = b.getAttribute('data-filtre') === filtre;
      b.classList.toggle('on', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }

  var curseur = document.getElementById('curseur-rayon');
  var PALIERS = curseur ? curseur.getAttribute('data-paliers').split(',').map(Number) : [];
  function majCurseur() {
    if (!curseur) return;
    var i = france ? PALIERS.length : PALIERS.indexOf(rayon);
    if (i >= 0 && parseInt(curseur.value, 10) !== i) curseur.value = i;
    var libelle = france ? 'Toute la France' : rayon + ' km';
    curseur.setAttribute('aria-valuetext', libelle);
    ecrire('#curseur-valeur', libelle);
  }

  function afficher() {
    var dans = dansLeRayon();
    majCompteurs(dans);
    majFiltres();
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
      btn.textContent = 'Voir les ' + Math.min(PAR_PAGE, sel.length - vues) + ' cliniques suivantes →';
    }

    majStats(dans);
    majCurseur();
  }

  if (curseur) curseur.addEventListener('input', function () {
    var i = parseInt(curseur.value, 10);
    var versFrance = i === PALIERS.length && FRANCE !== null;
    var r = versFrance ? PALIERS[PALIERS.length - 1] : PALIERS[i];
    if (!r || (r === rayon && versFrance === france)) return;
    rayon = r; france = versFrance; page = 0; modifie = true; afficher();
  });
  document.querySelectorAll('#puces-tri .puce').forEach(function (b) {
    b.addEventListener('click', function () {
      document.querySelectorAll('#puces-tri .puce').forEach(function (x) {
        x.classList.toggle('on', x === b);
        x.setAttribute('aria-pressed', x === b ? 'true' : 'false');
      });
      tri = b.getAttribute('data-tri'); page = 0; afficher();
    });
  });

  // Écouteurs délégués : aucun gestionnaire en ligne, donc pas besoin
  // d'autoriser 'unsafe-inline' dans la politique de sécurité.
  document.querySelectorAll('.filtre-btn[data-filtre]').forEach(function (b) {
    b.addEventListener('click', function () {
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
    if (titre) titre.textContent = 'Prix — ' + nom;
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
