/*
 * Recherche de commune.
 *
 * L'index (/villes-index.json) contient :
 *   v : les villes dotées d'une page [nom, code postal, slug, lat, lon] ;
 *   c : toutes les autres communes et les autres codes postaux des villes
 *       [nom, code postal, rang de la ville la plus proche dans v, km],
 *       classées par population décroissante.
 * Une commune sans page mène à la page de la ville la plus proche, qui
 * l'annonce (paramètre ?depuis=, lu par liste.js).
 *
 * La partie « recherche » est indépendante de la page : elle est testée sous
 * Node par scripts/test_generation.py.
 */
(function (global) {
  'use strict';

  // ── Recherche ───────────────────────────────────────────────────────────
  function normaliser(s) {
    return s.toLowerCase().replace(/œ/g, 'oe').replace(/æ/g, 'ae')
      .normalize('NFD').replace(/[̀-ͯ]/g, '');
  }

  // « St-Germain », « Saint Germain », « saint-germain » : mêmes jetons
  function jetons(s) {
    return normaliser(s).split(/[^a-z0-9]+/).filter(Boolean).map(function (t) {
      return t === 'st' ? 'saint' : (t === 'ste' ? 'sainte' : t);
    });
  }

  // Distance d'édition avec inversion de deux lettres voisines ; abandon dès
  // que le plafond est dépassé, pour rester rapide sur 39 000 communes.
  function distanceEdition(a, b, plafond) {
    if (Math.abs(a.length - b.length) > plafond) return plafond + 1;
    var p2 = [], p1 = [], c = [], i, j;
    for (j = 0; j <= b.length; j++) p1[j] = j;
    for (i = 1; i <= a.length; i++) {
      c = [i];
      var mini = i;
      for (j = 1; j <= b.length; j++) {
        var cout = a[i - 1] === b[j - 1] ? 0 : 1;
        var d = Math.min(p1[j] + 1, c[j - 1] + 1, p1[j - 1] + cout);
        if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) {
          d = Math.min(d, p2[j - 2] + 1);
        }
        c[j] = d;
        if (d < mini) mini = d;
      }
      if (mini > plafond) return plafond + 1;
      p2 = p1; p1 = c;
    }
    return p1[b.length];
  }

  function preparer(index) {
    var v = index.v || [], c = index.c || [], e = [];
    v.forEach(function (x) {
      e.push({ nom: x[0], cp: x[1], slug: x[2], page: x[0], km: 0 });
    });
    c.forEach(function (x) {
      var p = v[x[2]];
      if (p) e.push({ nom: x[0], cp: x[1], slug: p[2], page: p[0], km: x[3] });
    });
    e.forEach(function (x) { x.j = jetons(x.nom); x.k = x.j.join(''); });
    return e;
  }

  function tousPrefixes(qj, nj) {
    return qj.every(function (t) {
      return nj.some(function (u) { return u.indexOf(t) === 0; });
    });
  }

  // Chaque mot saisi ressemble à un mot du nom : une faute de frappe par mot
  // de 4 lettres ou plus, deux à partir de 8 lettres.
  function tousApproches(qj, nj) {
    return qj.every(function (t) {
      var plafond = t.length >= 8 ? 2 : (t.length >= 4 ? 1 : 0);
      return nj.some(function (u) {
        if (u.indexOf(t) === 0) return true;
        if (!plafond) return false;
        return distanceEdition(t, u, plafond) <= plafond ||
               (u.length > t.length && distanceEdition(t, u.slice(0, t.length), plafond) <= plafond);
      });
    });
  }

  function chercher(entrees, q, max) {
    max = max || 8;
    var brut = (q || '').trim();
    var vus = {}, res = [];
    function ajouter(x) {
      var cle = x.nom + '|' + x.cp;
      if (!vus[cle]) { vus[cle] = true; res.push(x); }
    }
    if (/^\d{2,5}$/.test(brut)) {
      for (var i = 0; i < entrees.length && res.length < max; i++) {
        if (entrees[i].cp.indexOf(brut) === 0) ajouter(entrees[i]);
      }
      return res;
    }
    var qj = jetons(brut);
    if (!qj.length) return [];
    var qk = qj.join('');
    var classes = [[], [], [], []];
    entrees.forEach(function (x) {
      if (x.k === qk) classes[0].push(x);
      else if (x.k.indexOf(qk) === 0) classes[1].push(x);
      else if (tousPrefixes(qj, x.j)) classes[2].push(x);
      else if (x.k.indexOf(qk) > 0) classes[3].push(x);
    });
    classes.forEach(function (cl) { cl.forEach(ajouter); });
    // Tolérance aux fautes seulement si rien ne correspond à la lettre :
    // sinon « chatou » proposerait aussi « Chamousset ».
    if (!res.length && qk.length >= 4) {
      for (var k = 0; k < entrees.length && res.length < max; k++) {
        if (tousApproches(qj, entrees[k].j)) ajouter(entrees[k]);
      }
    }
    return res.slice(0, max);
  }

  function adresse(acte, x) {
    var url = '/tarifs/' + acte + '/' + x.slug + '/';
    if (x.page !== x.nom) {
      url += '?depuis=' + encodeURIComponent(x.nom) + '&km=' + x.km;
    }
    return url;
  }

  var Recherche = { normaliser: normaliser, jetons: jetons, preparer: preparer,
                    chercher: chercher, adresse: adresse, distanceEdition: distanceEdition };
  if (typeof module !== 'undefined' && module.exports) module.exports = Recherche;
  if (typeof document === 'undefined') return;

  // ── Interface ───────────────────────────────────────────────────────────
  var villes = [], entrees = [], chargé = false;
  var champVille = document.getElementById('ville');
  if (!champVille) return;
  var boiteSug   = document.getElementById('suggestions');
  var selActe    = document.getElementById('acte');
  var btnComp    = document.getElementById('btn-comparer');
  var btnGeo     = document.getElementById('btn-geo');
  var msgGeo     = document.getElementById('geo-msg');
  var choisie    = null;
  var surligne   = -1;
  var minuterie  = null;

  function charger(cb) {
    if (chargé) { cb(); return; }
    // Adresse versionnée par le générateur : un index mis à jour n'est
    // jamais masqué par la copie que le navigateur garde en cache.
    var bloc = document.querySelector('.recherche');
    fetch((bloc && bloc.getAttribute('data-index')) || '/villes-index.json')
      .then(function (r) { return r.json(); })
      .then(function (d) {
        villes = d.v; entrees = preparer(d); chargé = true; cb();
      })
      .catch(function () { msgGeo.textContent = 'Impossible de charger la liste des communes.'; });
  }

  function afficher(liste) {
    boiteSug.textContent = '';
    if (!liste.length) {
      boiteSug.style.display = 'none';
      msgGeo.textContent = champVille.value.trim().length >= 3
        ? 'Aucune commune trouvée. Vérifiez l\'orthographe ou saisissez le code postal.' : '';
      return;
    }
    msgGeo.textContent = '';
    liste.forEach(function (x, i) {
      var ligne = document.createElement('div');
      ligne.className = 'sug';
      var nom = document.createElement('strong');
      nom.textContent = x.nom;
      var cp = document.createElement('span');
      cp.textContent = x.cp;
      ligne.appendChild(nom);
      ligne.appendChild(cp);
      ligne.addEventListener('mousedown', function (e) { e.preventDefault(); valider(liste[i]); });
      boiteSug.appendChild(ligne);
    });
    boiteSug.style.display = 'block';
    surligne = -1;
    boiteSug._liste = liste;
  }

  function valider(x) {
    choisie = x;
    champVille.value = x.nom + ' (' + x.cp + ')';
    boiteSug.style.display = 'none';
    msgGeo.textContent = '';
  }

  function aller() {
    if (!choisie) {
      var r = chercher(entrees, champVille.value);
      if (r.length) { choisie = r[0]; }
      else { msgGeo.textContent = 'Choisissez une commune dans la liste.'; return; }
    }
    window.location.href = adresse(selActe.value, choisie);
  }

  champVille.addEventListener('input', function () {
    choisie = null;
    var q = champVille.value;
    if (q.trim().length < 2) { boiteSug.style.display = 'none'; msgGeo.textContent = ''; return; }
    // Une recherche par pause de frappe, pas une par lettre
    clearTimeout(minuterie);
    minuterie = setTimeout(function () {
      charger(function () { afficher(chercher(entrees, champVille.value)); });
    }, 90);
  });

  champVille.addEventListener('keydown', function (e) {
    var items = boiteSug.children;
    if (!items.length || boiteSug.style.display === 'none') {
      if (e.key === 'Enter') charger(aller);
      return;
    }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      surligne += (e.key === 'ArrowDown' ? 1 : -1);
      if (surligne < 0) surligne = items.length - 1;
      if (surligne >= items.length) surligne = 0;
      Array.prototype.forEach.call(items, function (el, i) {
        el.className = 'sug' + (i === surligne ? ' actif' : '');
      });
    } else if (e.key === 'Enter') {
      e.preventDefault();
      valider(boiteSug._liste[surligne >= 0 ? surligne : 0]);
      aller();
    } else if (e.key === 'Escape') {
      boiteSug.style.display = 'none';
    }
  });

  champVille.addEventListener('blur', function () {
    setTimeout(function () { boiteSug.style.display = 'none'; }, 150);
  });

  btnComp.addEventListener('click', function () { charger(aller); });

  // Le sélecteur d'acte navigue directement : la page affichée doit toujours
  // correspondre à son URL, sinon un lien partagé mène au mauvais contenu.
  selActe.addEventListener('change', function () {
    var suit = document.querySelector('.recherche').hasAttribute('data-suit-acte');
    if (choisie) {
      window.location.href = adresse(selActe.value, choisie);
    } else if (suit) {
      window.location.href = '/tarifs/' + selActe.value + '/';
    }
  });

  btnGeo.addEventListener('click', function () {
    if (!navigator.geolocation) {
      msgGeo.textContent = 'Votre navigateur ne permet pas la géolocalisation.';
      return;
    }
    msgGeo.textContent = 'Recherche de votre position…';
    btnGeo.disabled = true;
    navigator.geolocation.getCurrentPosition(function (pos) {
      charger(function () {
        var la = pos.coords.latitude, lo = pos.coords.longitude;
        var best = null, dmin = Infinity;
        for (var i = 0; i < villes.length; i++) {
          var dLa = (villes[i][3] - la) * 111;
          var dLo = (villes[i][4] - lo) * 111 * Math.cos(la * Math.PI / 180);
          var d = dLa * dLa + dLo * dLo;
          if (d < dmin) { dmin = d; best = villes[i]; }
        }
        btnGeo.disabled = false;
        if (!best) { msgGeo.textContent = 'Aucune ville trouvée à proximité.'; return; }
        valider({ nom: best[0], cp: best[1], slug: best[2], page: best[0], km: 0 });
        msgGeo.textContent = 'Ville la plus proche : ' + best[0] +
                             ' (' + Math.round(Math.sqrt(dmin)) + ' km)';
      });
    }, function (err) {
      btnGeo.disabled = false;
      msgGeo.textContent = err.code === 1
        ? 'Vous avez refusé la géolocalisation. Saisissez votre ville.'
        : 'Position introuvable. Saisissez votre ville.';
    }, { timeout: 10000, maximumAge: 300000 });
  });
})(this);
