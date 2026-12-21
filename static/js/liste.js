// Révision du 21/12/2026 : encart « la moins chère » selon le rayon choisi.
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
  var DISTANCE_ENCART_MAX = 30;
  // La synthèse n'est réécrite qu'après un changement de rayon : au chargement,
  // elle est déjà juste, et la réécrire repeindrait l'élément principal (LCP).
  var modifie = false;
  var rayonInitial = rayon;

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
  // Au cran « Toute la France », la liste devient celle de toutes les cliniques
  // tarifées de France, chargée à la demande (/donnees/france-<acte>.json)
  var cartesLocales = cartes, cartesFrance = null, demandeFrance = false;
  var URL_FRANCE = racine.dataset.franceUrl || '';
  var LAT = parseFloat(racine.dataset.lat), LON = parseFloat(racine.dataset.lon);
  var DE_LIEU = racine.dataset.deLieu || '';

  function val(c, attr) { var v = c.getAttribute(attr); return v === '' || v === null ? null : parseFloat(v); }
  function pl(n) { return n > 1 ? 's' : ''; }
  // « 18,2 km » : même écriture que la page générée
  function km(d) { return Number(d).toFixed(1).replace('.', ','); }
  function ecrire(selecteur, texte) {
    document.querySelectorAll(selecteur).forEach(function (e) { e.textContent = texte; });
  }

  // Distance à vol d'oiseau, comme à la génération (formule de Haversine)
  function distance(lat, lon) {
    var r = Math.PI / 180, dLat = (lat - LAT) * r, dLon = (lon - LON) * r;
    var a = Math.pow(Math.sin(dLat / 2), 2) +
            Math.cos(LAT * r) * Math.cos(lat * r) * Math.pow(Math.sin(dLon / 2), 2);
    return Math.round(6371 * 2 * Math.asin(Math.sqrt(a)) * 10) / 10;
  }

  function el(tag, cls, texte) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (texte !== undefined) e.textContent = texte;
    return e;
  }
  function lien(cls, href, texte, externe) {
    var a = el('a', cls, texte);
    a.href = href;
    if (externe) { a.target = '_blank'; a.rel = 'noopener'; }
    return a;
  }

  // Même structure que les fiches tarifées de la page (gabarit page_tarif.html)
  function carteFrance(c) {
    var d = distance(c.la, c.lo), tel = c.t || '';
    var carte = el('div', 'carte');
    var attrs = {'data-dist': d, 'data-prix': c.p, 'data-nom': c.n, 'data-ville': c.v || '',
                 'data-lat': c.la, 'data-lon': c.lo, 'data-tel': tel, 'data-type': c.ty || '',
                 'data-site': /^https?:\/\//.test(c.s || '') ? c.s : ''};
    for (var k in attrs) carte.setAttribute(k, attrs[k]);
    var g = el('div', 'carte-gauche'), nom = el('div', 'carte-nom');
    nom.appendChild(el('span', 'trophee'));
    nom.appendChild(document.createTextNode(c.n));
    g.appendChild(nom);
    var adresse = [c.a, [c.v, c.cp].filter(Boolean).join(' ')].filter(Boolean).join(', ');
    if (adresse) g.appendChild(el('div', 'carte-adresse', adresse));
    if (tel) g.appendChild(lien('carte-tel', 'tel:' + tel.replace(/ /g, ''), '📞 ' + tel));
    if (c.e) {                                   // adresse encodée, révélée par courriel.js
      var ecrire = el('button', 'carte-ecrire', '✉ Écrire');
      ecrire.type = 'button';
      ecrire.setAttribute('data-c', c.e);
      g.appendChild(ecrire);
    }
    g.appendChild(el('div', 'carte-dist', '📍 ' + km(d) + ' km ' + DE_LIEU));
    var badge = el('div', 'badge-prix');
    badge.appendChild(el('span', 'libelle-prix', 'Tarif documenté :'));
    badge.appendChild(document.createTextNode(' '));
    badge.appendChild(el('span', 'montant', c.p + '€'));
    if (c.ph) {
      badge.appendChild(document.createTextNode(' '));
      badge.appendChild(el('span', 'fourchette', '– ' + c.ph + '€'));
    }
    g.appendChild(badge);
    if (c.g) g.appendChild(el('div', 'carte-poids', 'Selon le poids : ' + c.g));
    if (c.ty) g.appendChild(el('div', 'carte-type', c.ty));
    // Détartrage : même mention que le gabarit _anesthesie.html
    if (c.an === 'comprise') g.appendChild(el('div', 'carte-anesthesie', 'Anesthésie comprise, selon la clinique'));
    else if (c.an === 'non_precisee')
      g.appendChild(el('div', 'carte-anesthesie', 'Anesthésie : la clinique ne précise pas si elle est comprise'));
    if (c.r) {
      var releve = el('div', 'carte-releve', 'Prix relevé le ' + c.r);
      if (/^https?:\/\//.test(c.u || '')) {          // preuve : la page de la clinique
        releve.appendChild(document.createTextNode(' sur '));
        var src = lien('', c.u, 'la page tarifs de la clinique', true);
        src.rel = 'noopener nofollow';
        releve.appendChild(src);
      }
      if (c.ac) {                                    // même mention que page_tarif.html
        releve.className += ' a-confirmer';
        releve.appendChild(document.createTextNode(', '));
        releve.appendChild(el('strong', '', 'à confirmer'));
        releve.appendChild(document.createTextNode(' : non revu récemment sur le site de la clinique'));
      }
      releve.appendChild(document.createTextNode(' '));
      var erreur = el('button', 'lien-erreur', 'Prix erroné ?');
      erreur.type = 'button';
      erreur.setAttribute('data-action', 'erreur');
      erreur.setAttribute('data-cle', c.k || '');
      erreur.setAttribute('data-clinique', c.n);
      erreur.setAttribute('data-ville', c.v || '');
      erreur.setAttribute('data-prix', c.p);
      releve.appendChild(erreur);
      g.appendChild(releve);
    }
    var actions = el('div', 'carte-actions');
    if (tel) actions.appendChild(lien('btn-appeler', 'tel:' + tel.replace(/ /g, ''), '📞 Appeler'));
    if (/^https?:\/\//.test(c.s || '')) actions.appendChild(lien('btn-site', c.s, '🌐 Site web', true));
    actions.appendChild(lien('btn-itineraire',
      'https://www.google.com/maps/dir/?api=1&destination=' + c.la + ',' + c.lo, 'Itinéraire', true));
    carte.appendChild(g);
    carte.appendChild(actions);
    carte.style.display = 'none';
    return carte;
  }

  function chargerFrance() {
    if (demandeFrance || !URL_FRANCE || !window.fetch) return;
    demandeFrance = true;
    fetch(URL_FRANCE)
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (donnees) {
        cartesFrance = (donnees.v || donnees).map(carteFrance);
        cartesFrance.forEach(function (c) { liste.appendChild(c); });
        if (france) afficher();
      })
      // Échec (hors ligne) : la liste reste celle de la page, la note le dit
      .catch(function () { demandeFrance = false; });
  }

  function dansLeRayon() {
    if (france) return cartes.slice();
    return cartes.filter(function (c) { return val(c, 'data-dist') <= rayon; });
  }

  function comptes(dans) {
    if (france && cartesFrance) return {avec: cartesFrance.length, sans: 0};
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
      // À prix égal, la plus proche d'abord : la première fiche est celle de l'encart
      return pa - pb || val(a, 'data-dist') - val(b, 'data-dist');
    });
    return copie;
  }

  // Même seuil que la génération (regles_tarifs.SEUIL_MEDIANE)
  var SEUIL_MEDIANE = 5;

  function mediane(t) {
    if (!t.length) return 0;
    var s = t.slice().sort(function (a, b) { return a - b; }), n = s.length;
    // Même arrondi que la génération : division entière
    return n % 2 ? s[(n - 1) / 2] : Math.floor((s[n / 2 - 1] + s[n / 2]) / 2);
  }

  function majEncart(nom, prix, type, ville_, dist, tel, lat, lon, site) {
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
    var lienSite = document.getElementById('enc-site');
    if (lienSite) {
      var ok = /^https?:\/\//.test(site || '');
      lienSite.hidden = !ok;
      lienSite.href = ok ? site : '#';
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
    // Médiane : à partir de SEUIL_MEDIANE prix dans le rayon (ou la France entière)
    var medOk = france || prix.length >= SEUIL_MEDIANE;
    document.querySelectorAll('[data-bloc-med]').forEach(function (e) { e.hidden = !medOk; });
    // Bandeau : médiane locale seulement (« à Chatou » serait faux sur la France entière)
    var medLocale = local && prix.length >= SEUIL_MEDIANE;
    document.querySelectorAll('[data-si-med]').forEach(function (e) { e.hidden = !medLocale; });
    document.querySelectorAll('[data-sans-med]').forEach(function (e) { e.hidden = medLocale; });
    // La ligne « En France » ferait doublon avec la synthèse nationale
    document.querySelectorAll('[data-hors-france]').forEach(function (e) { e.hidden = france; });
    // Rayon d'origine : « près de X ». Rayon choisi par le visiteur : on dit lequel.
    var rayonChoisi = !france && rayon !== rayonInitial;
    var etiquette = document.getElementById('enc-label');
    if (etiquette) etiquette.textContent = france ? '🏆 Clinique la moins chère documentée en France'
                                         : rayonChoisi ? '🏆 Clinique la moins chère documentée dans un rayon de ' + rayon + ' km'
                                                       : etiquette.getAttribute('data-local');
    var alerteLoin = document.getElementById('alerte-loin');
    // Vue d'origine : l'explication écrite par page_tarif.html reste telle quelle
    if (alerteLoin) alerteLoin.hidden = france || rayonChoisi;
    if (france) {
      ecrire('[data-stat="min"]', FRANCE.min);
      ecrire('[data-stat="med"]', FRANCE.med);
      ecrire('[data-stat="max"]', FRANCE.max);
      if (enc) majEncart(FRANCE.nom, FRANCE.prix, FRANCE.type, FRANCE.ville, FRANCE.dist,
                         FRANCE.tel, FRANCE.lat, FRANCE.lon, FRANCE.site);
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
    // Au-delà de 30 km, pas d'encart « la moins chère » dans la vue d'origine
    // (même borne que page_tarif.html). Si le visiteur a élargi ou réduit le
    // rayon, il demande ces cliniques : l'encart s'affiche (21/12/2026, Chenôve
    // à 80 km : l'encart disparaissait sans explication).
    if (!france && !rayonChoisi && val(moins, 'data-dist') > DISTANCE_ENCART_MAX) {
      enc.hidden = true;
      return;
    }
    majEncart(moins.getAttribute('data-nom'), moins.getAttribute('data-prix'), moins.getAttribute('data-type'),
              moins.getAttribute('data-ville'), moins.getAttribute('data-dist'), moins.getAttribute('data-tel'),
              moins.getAttribute('data-lat'), moins.getAttribute('data-lon'), moins.getAttribute('data-site'));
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
    if (noteFrance) noteFrance.hidden = !(france && !cartesFrance);

    if (!modifie) return;
    ecrire('#liste-portee', (france ? (cartesFrance ? 'Dans toute la France' : 'Dans un rayon de ' + rayon + ' km')
                                    : 'Dans un rayon de ' + rayon + ' km')
                            + ', classées par ' + (tri === 'distance' ? 'distance' : 'prix') + '.');
    var lieu = document.getElementById('titre-lieu');
    if (lieu) lieu.textContent = france && cartesFrance ? ' tarifées en France' : lieu.getAttribute('data-local');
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
    cartes = france && cartesFrance ? cartesFrance : cartesLocales;
    var dans = dansLeRayon();
    majCompteurs(dans);
    majFiltres();
    var sel = trier(retenues());
    var fin = (page + 1) * PAR_PAGE;

    cartesLocales.concat(cartesFrance || []).forEach(function (c) {
      c.style.display = 'none'; c.classList.remove('carte-top');
    });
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
    rayon = r; france = versFrance; page = 0; modifie = true;
    if (france) chargerFrance();
    afficher();
  });
  document.querySelectorAll('#puces-tri .puce').forEach(function (b) {
    b.addEventListener('click', function () {
      document.querySelectorAll('#puces-tri .puce').forEach(function (x) {
        x.classList.toggle('on', x === b);
        x.setAttribute('aria-pressed', x === b ? 'true' : 'false');
      });
      tri = b.getAttribute('data-tri'); page = 0; modifie = true; afficher();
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

  // La déclaration est rattachée à la fiche par sa clé (contributions.cle_clinique)
  function ouvrirContrib(nom, cle) {
    var titre = document.getElementById('modal-titre');
    var champCle = document.getElementById('modal-clinique');
    var champNom = document.getElementById('modal-nom');
    var boite = document.getElementById('modal');
    if (titre) titre.textContent = 'Votre prix chez ' + nom;
    if (champCle) champCle.value = cle || '';
    if (champNom) champNom.value = nom;
    if (boite) boite.setAttribute('aria-hidden', 'false');
    var prix = document.getElementById('m-prix');
    if (prix) setTimeout(function () { prix.focus(); }, 30);
  }
  // Signalement d'un prix erroné : la fiche concernée part avec le formulaire
  function ouvrirErreur(b) {
    var boite = document.getElementById('modal-erreur');
    if (!boite) return;
    var nom = b.getAttribute('data-clinique') || '', ville = b.getAttribute('data-ville') || '';
    var prix = b.getAttribute('data-prix') || '';
    var champs = {'erreur-cle': b.getAttribute('data-cle') || '', 'erreur-clinique': nom,
                  'erreur-ville': ville, 'erreur-prix': prix};
    for (var id in champs) {
      var champ = document.getElementById(id);
      if (champ) champ.value = champs[id];
    }
    var rappel = document.getElementById('erreur-rappel');
    if (rappel) rappel.textContent = nom + (ville ? ' (' + ville + ')' : '') + ' : ' + prix + ' € affiché';
    boite.setAttribute('aria-hidden', 'false');
    var motif = document.getElementById('e-motif');
    if (motif) setTimeout(function () { motif.focus(); }, 30);
  }
  function fermerContrib() {
    document.querySelectorAll('.modal-fond').forEach(function (boite) {
      boite.setAttribute('aria-hidden', 'true');
    });
  }
  document.addEventListener('click', function (e) {
    var c = e.target.closest('[data-action="contrib"]');
    if (c) { ouvrirContrib(c.getAttribute('data-clinique'), c.getAttribute('data-cle')); return; }
    var err = e.target.closest('[data-action="erreur"]');
    if (err) { ouvrirErreur(err); return; }
    if (e.target.closest('[data-action="fermer-modal"]')) fermerContrib();
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') fermerContrib();
  });

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', afficher);
  else afficher();
})();
