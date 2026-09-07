(function () {
  var villes = [], chargé = false;
  var champVille = document.getElementById('ville');
  var boiteSug   = document.getElementById('suggestions');
  var selActe    = document.getElementById('acte');
  var btnComp    = document.getElementById('btn-comparer');
  var btnGeo     = document.getElementById('btn-geo');
  var msgGeo     = document.getElementById('geo-msg');
  var choisie    = null;
  var surligne   = -1;

  function charger(cb) {
    if (chargé) { cb(); return; }
    fetch('/villes-index.json')
      .then(function (r) { return r.json(); })
      .then(function (d) { villes = d.v; chargé = true; cb(); })
      .catch(function () { msgGeo.textContent = 'Impossible de charger la liste des villes.'; });
  }

  function sansAccent(s) {
    return s.toLowerCase()
      .replace(/[àâä]/g, 'a').replace(/[éèêë]/g, 'e').replace(/[îï]/g, 'i')
      .replace(/[ôö]/g, 'o').replace(/[ùûü]/g, 'u').replace(/ç/g, 'c')
      .replace(/[^a-z0-9]/g, '');
  }

  function chercher(q) {
    var n = sansAccent(q);
    if (!n) return [];
    var chiffres = /^\d+$/.test(q.trim());
    var debut = [], milieu = [];
    for (var i = 0; i < villes.length && debut.length + milieu.length < 40; i++) {
      var v = villes[i];
      var cible = chiffres ? v[1] : sansAccent(v[0]);
      var pos = cible.indexOf(chiffres ? q.trim() : n);
      if (pos === 0) debut.push(v);
      else if (pos > 0) milieu.push(v);
    }
    return debut.concat(milieu).slice(0, 8);
  }

  function afficher(liste) {
    if (!liste.length) { boiteSug.style.display = 'none'; return; }
    boiteSug.innerHTML = liste.map(function (v, i) {
      return '<div class="sug" data-i="' + i + '"><strong>' + v[0] +
             '</strong><span>' + v[1] + '</span></div>';
    }).join('');
    boiteSug.style.display = 'block';
    surligne = -1;
    Array.prototype.forEach.call(boiteSug.children, function (el, i) {
      el.addEventListener('mousedown', function (e) { e.preventDefault(); valider(liste[i]); });
    });
    boiteSug._liste = liste;
  }

  function valider(v) {
    choisie = v;
    champVille.value = v[0] + ' (' + v[1] + ')';
    boiteSug.style.display = 'none';
    msgGeo.textContent = '';
  }

  function aller() {
    if (!choisie) {
      var r = chercher(champVille.value);
      if (r.length) { choisie = r[0]; }
      else { msgGeo.textContent = 'Choisissez une ville dans la liste.'; return; }
    }
    window.location.href = '/tarifs/' + selActe.value + '/' + choisie[2] + '/';
  }

  champVille.addEventListener('input', function () {
    choisie = null;
    var q = champVille.value;
    if (q.length < 2) { boiteSug.style.display = 'none'; return; }
    charger(function () { afficher(chercher(q)); });
  });

  champVille.addEventListener('keydown', function (e) {
    var items = boiteSug.children;
    if (!items.length || boiteSug.style.display === 'none') {
      if (e.key === 'Enter') aller();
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

  btnComp.addEventListener('click', aller);

  // Le sélecteur d'acte navigue directement : la page affichée doit toujours
  // correspondre à son URL, sinon un lien partagé mène au mauvais contenu.
  selActe.addEventListener('change', function () {
    var suit = document.querySelector('.recherche').hasAttribute('data-suit-acte');
    if (choisie) {
      window.location.href = '/tarifs/' + selActe.value + '/' + choisie[2] + '/';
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
        valider(best);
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
})();
