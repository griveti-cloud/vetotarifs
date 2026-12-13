/*
 * Vérificateur de devis et partage de facture (/verifier-mon-devis/,
 * /partager-ma-facture/). Tout le calcul se fait ici, dans le navigateur :
 * les montants saisis ne quittent l'appareil que si le visiteur clique sur
 * « Partager mes prix » (formulaire classique vers /api/signalement).
 *
 * Données : bloc JSON #donnees-outil (chiffres par acte, scripts/outil_devis.py),
 * /donnees/cliniques.json (liste des cliniques, chargée à la première recherche)
 * et /donnees/france-<acte>.json (prix publiés, pour la clinique choisie et ses
 * voisines). Même seuil de médiane que le site : 5 prix.
 */
(function () {
  'use strict';
  var SEUIL_MEDIANE = 5;
  var RAYON_KM = 20;
  var LIGNES_MAX = 12;

  var bloc = document.getElementById('donnees-outil');
  var form = document.getElementById('outil');
  if (!bloc || !form) return;
  var donnees = JSON.parse(bloc.textContent);
  var actes = {};
  donnees.actes.forEach(function (a) { actes[a.id] = a; });

  var mode = form.getAttribute('data-mode');
  var zoneLignes = document.getElementById('lignes');
  var champPoids = document.getElementById('poids');
  var blocPoids = document.getElementById('bloc-poids');
  var recherche = document.getElementById('recherche-clinique');
  var suggestions = document.getElementById('suggestions-clinique');
  var choisie = document.getElementById('clinique-choisie');
  var resultats = document.getElementById('resultats');
  var partage = document.getElementById('partage');
  var clinique = null;              // {k, nom, commune, cp, la, lo}
  var listeCliniques = null;        // promesse
  var listesFrance = {};            // acte → promesse
  var lignesComparees = [];

  // ── Outils ────────────────────────────────────────────────────────────────
  function el(tag, cls, texte) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (texte !== undefined) e.textContent = texte;
    return e;
  }
  function euros(n) { return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ' ') + ' €'; }
  function sansAccents(s) {
    return String(s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/[^a-z0-9 ]/g, ' ');
  }
  function distance(a1, o1, a2, o2) {
    var r = Math.PI / 180, dA = (a2 - a1) * r, dO = (o2 - o1) * r;
    var h = Math.sin(dA / 2) * Math.sin(dA / 2) + Math.cos(a1 * r) * Math.cos(a2 * r) * Math.sin(dO / 2) * Math.sin(dO / 2);
    return 12742 * Math.asin(Math.sqrt(h));
  }
  function mediane(t) {
    var s = t.slice().sort(function (a, b) { return a - b; }), n = s.length;
    return n % 2 ? s[(n - 1) / 2] : Math.floor((s[n / 2 - 1] + s[n / 2]) / 2);
  }
  function espece() {
    var r = form.querySelector('input[name="espece"]:checked');
    return r ? r.value : 'chien';
  }
  function chargerJSON(url) {
    return fetch(url, { credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.json();
    });
  }

  // ── Lignes ────────────────────────────────────────────────────────────────
  function options(select, garder) {
    var esp = espece();
    select.textContent = '';
    select.appendChild(new Option('Choisir le soin…', ''));
    donnees.actes.forEach(function (a) {
      if (a.especes.indexOf(esp) >= 0) select.appendChild(new Option(a.libelle, a.id));
    });
    select.appendChild(new Option('Autre ligne (médicament, hospitalisation…)', 'autre'));
    if (garder && select.querySelector('option[value="' + garder + '"]')) select.value = garder;
  }
  function ajouterLigne(acte, montant) {
    if (zoneLignes.children.length >= LIGNES_MAX) return;
    var i = zoneLignes.children.length + 1;
    var ligne = el('div', 'outil-ligne');
    var sel = el('select');
    sel.setAttribute('aria-label', 'Soin, ligne ' + i);
    options(sel, acte);
    var prix = el('input');
    prix.type = 'number'; prix.min = '1'; prix.max = '5000'; prix.step = '0.01';
    prix.inputMode = 'decimal'; prix.placeholder = 'Montant €';
    prix.setAttribute('aria-label', 'Montant en euros, ligne ' + i);
    if (montant) prix.value = montant;
    var retirer = el('button', 'outil-retirer', '✕');
    retirer.type = 'button';
    retirer.setAttribute('aria-label', 'Retirer la ligne ' + i);
    retirer.addEventListener('click', function () {
      ligne.remove();
      if (!zoneLignes.children.length) ajouterLigne();
    });
    ligne.appendChild(sel); ligne.appendChild(prix); ligne.appendChild(retirer);
    zoneLignes.appendChild(ligne);
    document.getElementById('ajouter-ligne').hidden = zoneLignes.children.length >= LIGNES_MAX;
  }
  function majEspece() {
    blocPoids.hidden = espece() !== 'chien';
    Array.prototype.forEach.call(zoneLignes.querySelectorAll('select'), function (s) { options(s, s.value); });
  }

  // ── Clinique ──────────────────────────────────────────────────────────────
  function cliniques() {
    if (!listeCliniques) {
      listeCliniques = chargerJSON('/donnees/cliniques.json').then(function (d) {
        return d.v.map(function (c) {
          return { k: c[0], nom: c[1], commune: c[2], cp: c[3], la: c[4], lo: c[5],
                   cle: sansAccents(c[1] + ' ' + c[2] + ' ' + c[3]) };
        });
      });
    }
    return listeCliniques;
  }
  var actif = -1;
  function fermerSuggestions() {
    suggestions.hidden = true; suggestions.textContent = ''; actif = -1;
    recherche.setAttribute('aria-expanded', 'false');
  }
  function choisir(c) {
    clinique = c;
    fermerSuggestions();
    recherche.value = '';
    choisie.textContent = '';
    choisie.appendChild(el('strong', '', c.nom));
    choisie.appendChild(document.createTextNode(' · ' + c.commune + (c.cp ? ' (' + c.cp + ')' : '') + ' '));
    var changer = el('button', 'outil-changer', 'changer');
    changer.type = 'button';
    changer.addEventListener('click', function () { clinique = null; choisie.hidden = true; recherche.hidden = false; recherche.focus(); majPartage(); });
    choisie.appendChild(changer);
    choisie.hidden = false;
    recherche.hidden = true;
    majPartage();
  }
  function chercher() {
    var mots = sansAccents(recherche.value).split(/\s+/).filter(function (m) { return m.length > 1; });
    if (!mots.length) { fermerSuggestions(); return; }
    cliniques().then(function (liste) {
      var trouves = [];
      for (var i = 0; i < liste.length && trouves.length < 8; i++) {
        var c = liste[i];
        if (mots.every(function (m) { return c.cle.indexOf(m) >= 0; })) trouves.push(c);
      }
      suggestions.textContent = '';
      actif = -1;
      if (!trouves.length) {
        suggestions.appendChild(el('li', 'outil-aucune', 'Aucune clinique trouvée : essayez la commune ou le code postal.'));
      }
      trouves.forEach(function (c, i) {
        var li = el('li');
        li.id = 'sugg-' + i;
        li.setAttribute('role', 'option');
        li.appendChild(el('strong', '', c.nom));
        li.appendChild(el('span', '', ' ' + c.commune + (c.cp ? ' (' + c.cp + ')' : '')));
        li.addEventListener('mousedown', function (e) { e.preventDefault(); choisir(c); });
        li._clinique = c;
        suggestions.appendChild(li);
      });
      suggestions.hidden = false;
      recherche.setAttribute('aria-expanded', 'true');
    }).catch(function () {
      suggestions.textContent = '';
      suggestions.appendChild(el('li', 'outil-aucune', 'Liste des cliniques indisponible pour le moment.'));
      suggestions.hidden = false;
    });
  }
  recherche.addEventListener('input', chercher);
  recherche.addEventListener('blur', function () { setTimeout(fermerSuggestions, 150); });
  recherche.addEventListener('keydown', function (e) {
    var items = suggestions.querySelectorAll('li[role="option"]');
    if (!items.length) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      actif = (actif + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length;
      Array.prototype.forEach.call(items, function (li, i) { li.setAttribute('aria-selected', i === actif ? 'true' : 'false'); });
      recherche.setAttribute('aria-activedescendant', items[actif].id);
    } else if (e.key === 'Enter' && actif >= 0) {
      e.preventDefault();
      choisir(items[actif]._clinique);
    } else if (e.key === 'Escape') {
      fermerSuggestions();
    }
  });

  // ── Comparaison ───────────────────────────────────────────────────────────
  function reference(a) {
    // Chien : petit (jusqu'à 12 kg) ou très grand (35 kg et plus) ; entre les deux,
    // les deux repères sont donnés, sans médiane inventée pour le poids moyen.
    var kg = parseFloat(champPoids.value);
    if (!a.poids || espece() !== 'chien' || !(kg > 0)) return { r: a, note: '' };
    var petit = a.poids[0], grand = a.poids[a.poids.length - 1];
    if (kg <= 12) return { r: petit, note: 'Repère du petit chien (' + petit.kg + ' kg), sur ' + a.n + ' cliniques au plus.' };
    if (kg >= 35) return { r: grand, note: 'Repère du très grand chien (' + grand.kg + ' kg), sur ' + a.n + ' cliniques au plus.' };
    return { r: null, intermediaire: [petit, grand] };
  }
  function verdict(p, r) {
    if (!r.medOk && r.medOk !== undefined) {
      return { cls: 'neutre', texte: 'Trop peu de prix publiés (' + r.n + ') pour situer ce montant : de ' + euros(r.min) + ' à ' + euros(r.max) + '.' };
    }
    var ecart = p - r.med;
    var detail = ' Médiane ' + euros(r.med) + ' (' + (ecart >= 0 ? '+' : '−') + euros(Math.abs(ecart)) + '), la moitié des cliniques entre ' + euros(r.q1) + ' et ' + euros(r.q3) + '.';
    if (r.min !== undefined && p < r.min) return { cls: 'bas', texte: 'Moins cher que tous les prix relevés.' + detail };
    if (p < r.q1) return { cls: 'bas', texte: 'Parmi les moins chers : moins que trois cliniques sur quatre.' + detail };
    if (p <= r.q3) return { cls: 'moyen', texte: 'Dans les prix habituels.' + detail };
    if (r.max !== undefined && p > r.max) return { cls: 'tres-haut', texte: 'Plus cher que tous les prix relevés (jusqu\'à ' + euros(r.max) + ') : demandez le détail de cette ligne.' + detail };
    return { cls: 'haut', texte: 'Parmi les plus chers : plus que trois cliniques sur quatre.' + detail };
  }
  var SEUIL_LOCAL = 8;
  function verdictLocal(p, prix) {
    var t = prix.slice().sort(function (a, b) { return a - b; }), n = t.length;
    var q1 = t[Math.max(0, Math.floor((n + 1) / 4) - 1)], q3 = t[Math.min(n - 1, Math.floor(3 * (n + 1) / 4) - 1)];
    var debut = 'Autour de votre clinique (' + n + ' cliniques à moins de ' + RAYON_KM + ' km, la moitié entre ' + euros(q1) + ' et ' + euros(q3) + ') : ';
    if (p < q1) return { cls: 'bas', texte: debut + 'parmi les moins chers.' };
    if (p <= q3) return { cls: 'moyen', texte: debut + 'dans les prix habituels.' };
    return { cls: 'haut', texte: debut + 'parmi les plus chers ; demandez le détail.' };
  }
  function listeFrance(id) {
    if (!listesFrance[id]) {
      listesFrance[id] = chargerJSON('/donnees/france-' + id + '.json').then(function (d) { return d.v; })
        .catch(function () { return []; });
    }
    return listesFrance[id];
  }
  function voisinage(id, p) {
    if (!clinique) return Promise.resolve(null);
    return listeFrance(id).then(function (liste) {
      var propre = null, prix = [];
      liste.forEach(function (c) {
        if (c.k === clinique.k) { propre = c; return; }
        if (c.la && distance(clinique.la, clinique.lo, c.la, c.lo) <= RAYON_KM) prix.push(c.p);
      });
      return { propre: propre, prix: prix };
    });
  }
  function carteLigne(l) {
    var a = actes[l.acte];
    var carte = el('div', 'outil-carte');
    var tete = el('div', 'outil-carte-tete');
    tete.appendChild(el('span', 'outil-soin', a ? a.libelle : 'Autre ligne'));
    tete.appendChild(el('strong', 'outil-montant', euros(l.prix)));
    carte.appendChild(tete);
    if (!a) {
      carte.appendChild(el('p', 'outil-verdict neutre', 'Pas de prix publiés comparables : demandez à quoi correspond cette ligne.'));
      return Promise.resolve(carte);
    }
    var ref = reference(a);
    var v;
    if (ref.intermediaire) {
      var pe = ref.intermediaire[0], gr = ref.intermediaire[1];
      v = { cls: l.prix > gr.q3 ? 'haut' : (l.prix < pe.q1 ? 'bas' : 'moyen'),
            texte: 'Pour un chien de ' + champPoids.value + ' kg, entre les repères du petit chien (médiane ' + euros(pe.med) +
                   ') et du très grand chien (médiane ' + euros(gr.med) + ').' +
                   (l.prix > gr.q3 ? ' Votre montant dépasse même les prix habituels du très grand chien.'
                    : l.prix > gr.med ? ' Votre montant est au-dessus de la médiane du très grand chien.'
                    : l.prix < pe.med ? ' Votre montant est sous la médiane du petit chien.' : '') };
    } else {
      v = verdict(l.prix, ref.r);
    }
    // Urgence : nuit, dimanche et jours fériés coûtent plus que la plupart des
    // prix publiés ; on ne dit pas « plus cher que tous » (audit du 13/12/2026)
    if (l.acte === 'consultation-urgence' && v.cls === 'tres-haut') {
      v = { cls: 'haut', texte: 'Au-dessus des prix d\'urgence publiés (jusqu\'à ' + euros(ref.r.max) + '). Les tarifs de nuit, de dimanche et de jour férié sont souvent plus élevés : demandez la plage horaire facturée.' };
    }
    var ligneComp = { acte: l.acte, prix: Math.round(l.prix), cls: v.cls };
    lignesComparees.push(ligneComp);
    var pVerdict = el('p', 'outil-verdict ' + v.cls, v.texte);
    carte.appendChild(pVerdict);
    if (ref.note) carte.appendChild(el('p', 'note', ref.note));
    else if (!ref.intermediaire) carte.appendChild(el('p', 'note', 'Repère national : sur ' + a.n + ' cliniques qui publient ce prix en France.' +
                                                       (clinique ? '' : ' Choisissez votre clinique pour comparer aux cliniques proches.')));
    if (a.types && a.types.length) {
      carte.appendChild(el('p', 'note', 'Repères par type : ' + a.types.map(function (t) { return t.nom.toLowerCase() + ' ' + euros(t.med); }).join(', ') +
                                        ' (médianes). Vérifiez le type indiqué sur le devis.'));
    }
    return voisinage(l.acte, l.prix).then(function (vois) {
      // Verdict local quand assez de cliniques proches publient ce prix
      // (audit du 13/12/2026 : à Paris, 16 consultations sur 21 étaient
      // « parmi les plus chères » face aux prix de toute la France)
      if (vois && vois.prix.length >= SEUIL_LOCAL && !ref.intermediaire && !ref.note) {
        var vl = verdictLocal(l.prix, vois.prix);
        pVerdict.className = 'outil-verdict ' + vl.cls;
        pVerdict.textContent = vl.texte + ' En France, ' + v.texte.charAt(0).toLowerCase() + v.texte.slice(1);
        ligneComp.cls = vl.cls;
      }
      if (vois && vois.propre) {
        var pr = vois.propre;
        var t = 'Cette clinique publie elle-même ' + euros(pr.p) + (pr.ph ? ' à ' + euros(pr.ph) : '') +
                ' pour ce soin' + (pr.r ? ' (relevé le ' + pr.r + ')' : '') + '.';
        if (l.prix > (pr.ph || pr.p) * 1.1) t += ' Votre montant est plus élevé : demandez ce qui s\'ajoute.';
        var p = el('p', 'outil-propre', t);
        if (pr.u) {
          p.appendChild(document.createTextNode(' '));
          var lien = el('a', '', 'Voir sa grille');
          lien.href = pr.u; lien.target = '_blank'; lien.rel = 'noopener nofollow';
          p.appendChild(lien);
        }
        carte.appendChild(p);
      }
      if (vois && vois.prix.length) {
        var n = vois.prix.length, txt;
        if (n >= SEUIL_MEDIANE) {
          var moins = vois.prix.filter(function (x) { return x < l.prix; }).length;
          txt = 'À moins de ' + RAYON_KM + ' km : ' + n + ' cliniques publient ce prix, médiane ' + euros(mediane(vois.prix)) +
                ' ; ' + moins + ' sur ' + n + ' sont moins chères que votre montant.';
        } else {
          var mi = Math.min.apply(null, vois.prix), ma = Math.max.apply(null, vois.prix);
          txt = 'À moins de ' + RAYON_KM + ' km : ' + n + ' clinique' + (n > 1 ? 's publient' : ' publie') + ' ce prix' +
                (mi === ma ? ' : ' + euros(mi) + '.' : ', de ' + euros(mi) + ' à ' + euros(ma) + '.');
        }
        // Prix des voisines : le premier de leur grille, souvent celui du plus petit chien
        if (a.poids) txt += ' Ces prix publiés valent souvent pour le plus petit chien.';
        carte.appendChild(el('p', 'outil-voisins', txt));
      } else if (vois) {
        carte.appendChild(el('p', 'outil-voisins', 'Aucune autre clinique à moins de ' + RAYON_KM + ' km ne publie ce prix.'));
      }
      if (a.exclut.length || a.conseil) {
        var d = el('details', 'outil-verifier');
        d.appendChild(el('summary', '', 'À vérifier avec votre vétérinaire'));
        var ul = el('ul');
        a.exclut.slice(0, 2).forEach(function (x) { ul.appendChild(el('li', '', 'Souvent en plus : ' + x.charAt(0).toLowerCase() + x.slice(1))); });
        if (a.conseil) ul.appendChild(el('li', '', a.conseil));
        d.appendChild(ul);
        carte.appendChild(d);
      }
      return carte;
    });
  }

  form.addEventListener('submit', function (e) {
    e.preventDefault();
    var lignes = [];
    Array.prototype.forEach.call(zoneLignes.children, function (ligne) {
      var acte = ligne.querySelector('select').value;
      var prix = parseFloat(String(ligne.querySelector('input').value).replace(',', '.'));
      if (acte && prix > 0) lignes.push({ acte: acte, prix: prix });
    });
    var zone = document.getElementById('resultats-lignes');
    zone.textContent = '';
    lignesComparees = [];
    resultats.hidden = false;
    if (!lignes.length) {
      zone.appendChild(el('p', 'bloc-vide', 'Indiquez au moins une ligne : le soin et son montant.'));
      document.getElementById('resultats-total').textContent = '';
      partage.hidden = true;
      return;
    }
    Promise.all(lignes.map(carteLigne)).then(function (cartes) {
      cartes.forEach(function (c) { zone.appendChild(c); });
      var total = lignes.reduce(function (s, l) { return s + l.prix; }, 0);
      var hauts = lignesComparees.filter(function (l) { return l.cls === 'haut' || l.cls === 'tres-haut'; }).length;
      document.getElementById('resultats-total').textContent = 'Total : ' + euros(total) + ' pour ' + lignes.length +
        ' ligne' + (lignes.length > 1 ? 's' : '') + (lignesComparees.length ? ' ; ' + hauts + ' sur ' + lignesComparees.length +
        ' ligne' + (lignesComparees.length > 1 ? 's' : '') + ' comparée' + (lignesComparees.length > 1 ? 's' : '') +
        ' au-dessus des prix habituels.' : '.');
      partage.hidden = false;
      majPartage();
      resultats.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  });

  // ── Partage ───────────────────────────────────────────────────────────────
  var accord = document.getElementById('p-accord');
  var envoyer = document.getElementById('p-envoyer');
  function majPartage() {
    var manque = [];
    if (!clinique) manque.push('choisir la clinique (étape 2)');
    if (!lignesComparees.length) manque.push('au moins une ligne comparée');
    if (!accord.checked) manque.push('cocher l\'accord');
    envoyer.disabled = manque.length > 0;
    document.getElementById('partage-manque').textContent = manque.length ? 'Pour partager : ' + manque.join(', ') + '.' : '';
    if (clinique) {
      document.getElementById('p-clinique').value = clinique.k;
      document.getElementById('p-nom').value = clinique.nom + ', ' + clinique.commune;
      document.getElementById('p-ville').value = clinique.commune;
    }
    document.getElementById('p-lignes').value = JSON.stringify(lignesComparees.map(function (l) {
      return { acte: l.acte, prix: l.prix };
    }));
  }
  accord.addEventListener('change', majPartage);
  document.getElementById('form-partage').addEventListener('submit', function (e) {
    majPartage();
    if (envoyer.disabled) e.preventDefault();
  });

  // ── Démarrage ─────────────────────────────────────────────────────────────
  Array.prototype.forEach.call(form.querySelectorAll('input[name="espece"]'), function (r) {
    r.addEventListener('change', majEspece);
  });
  document.getElementById('ajouter-ligne').addEventListener('click', function () { ajouterLigne(); });
  var params = new URLSearchParams(location.search);
  var acteInitial = params.get('acte');
  if (acteInitial && actes[acteInitial] && actes[acteInitial].especes.indexOf('chien') < 0) {
    form.querySelector('input[name="espece"][value="chat"]').checked = true;
  }
  majEspece();
  ajouterLigne(acteInitial && actes[acteInitial] ? acteInitial : '');
  ajouterLigne();
  var cleInitiale = params.get('clinique');
  if (cleInitiale) {
    cliniques().then(function (liste) {
      for (var i = 0; i < liste.length; i++) if (liste[i].k === cleInitiale) { choisir(liste[i]); break; }
    }).catch(function () {});
  }
  if (mode === 'facture') document.querySelector('.outil-comparer').textContent = 'Comparer ce que j\'ai payé';
})();
