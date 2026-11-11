/*
 * POST /api/signalement — reçoit le prix qu'un visiteur déclare avoir payé
 * dans une clinique (bouton « + Mon prix » de la fiche).
 *
 * Fonction Cloudflare Pages : le formulaire est envoyé au site lui-même.
 *   1. contrôle minimal (acte, prix, année, clé de la fiche de la clinique) ;
 *   2. piège à robots (champ invisible) et une seule soumission par minute
 *      et par adresse IP, tenue dans le cache du centre Cloudflare qui répond
 *      (Workers KV met jusqu'à une minute à voir ses propres écritures, ce qui
 *      laissait passer les envois rapprochés) ; l'adresse IP n'est jamais
 *      stockée, seule une empreinte sert de clé de cache ;
 *   3. enregistrement dans l'espace de stockage SIGNALEMENTS (Workers KV),
 *      lu chaque nuit par .github/workflows/signalements.yml, qui applique
 *      les règles de publication (scripts/contributions.py) ;
 *   4. copie à Formspree, pour que le propriétaire du site reçoive toujours
 *      un courriel par signalement ;
 *   5. facture facultative (image ou PDF, 5 Mo au plus) : rangée à part dans
 *      SIGNALEMENTS sous « f: », effacée d'elle-même au bout de 90 jours,
 *      jamais publiée ni exportée. Seul le propriétaire du site la lit
 *      (functions/api/facture/[id].js, clé CLE_ADMIN) pour vérifier le montant.
 *   6. plusieurs lignes en un envoi (champ « lignes », 12 au plus) : un
 *      devis ou une facture saisis dans /verifier-mon-devis/ ou
 *      /partager-ma-facture/. Chaque ligne devient une déclaration, avec la
 *      même clinique, la même année et la même nature : « paye » (facture,
 *      bouton « + Mon prix ») ou « devis » (prix proposé, pas encore payé).
 *      Un seul envoi par minute : les lignes doivent donc partir ensemble.
 * Sans espace de stockage configuré, seule la copie par courriel est faite :
 * le formulaire fonctionne comme avant.
 */

const FORMSPREE = 'https://formspree.io/f/xnpabpqe';
const FACTURE_MAX = 5 * 1024 * 1024;                 // 5 Mo
const FACTURE_TYPES = new Set(['image/jpeg', 'image/png', 'image/webp', 'image/heic', 'image/heif', 'application/pdf']);
const FACTURE_TTL = 90 * 24 * 3600;                   // secondes : 90 jours
const LIGNES_MAX = 12;
const NATURES = new Set(['paye', 'devis']);

// Contrôle de forme ; les règles de fond (clinique connue, médiane, prix publié
// par la clinique) viennent à l'import (scripts/contributions.py).
// Clé de fiche : « o » + identifiant OpenStreetMap, ou « g » + identifiant Google.
export function valider(champs, maintenant = new Date()) {
  const annee = maintenant.getUTCFullYear();
  const acte = String(champs.acte || '').trim();
  const prix = parseInt(String(champs.prix || '').replace(/[^\d]/g, ''), 10);
  const anneePaiement = parseInt(champs.annee || annee, 10);
  const ville = String(champs.ville || '').trim().slice(0, 80);
  const page = String(champs.page || '').slice(0, 120);
  const clinique = String(champs.clinique || '').trim();
  if (!/^[a-z][a-z-]{2,39}$/.test(acte)) return { erreur: 'acte' };
  if (!(prix >= 5 && prix <= 5000)) return { erreur: 'prix' };
  if (!(anneePaiement >= annee - 3 && anneePaiement <= annee)) return { erreur: 'annee' };
  if (!/^(o\d{1,15}|g[A-Za-z0-9_-]{10,80})$/.test(clinique)) return { erreur: 'clinique' };
  return {
    signalement: {
      date: maintenant.toISOString().slice(0, 19) + 'Z',
      acte, prix, ville, annee: anneePaiement, page, clinique,
      ...(champs.essai ? { essai: true } : {}),
    },
  };
}

// Un envoi complet : une ligne (« + Mon prix ») ou plusieurs (champ « lignes »,
// tableau JSON [{acte, prix}]). Toutes les lignes doivent être valides.
export function validerLot(champs, maintenant = new Date()) {
  const nature = NATURES.has(String(champs.nature || '')) ? String(champs.nature) : 'paye';
  let lignes = [{ acte: champs.acte, prix: champs.prix }];
  if (champs.lignes) {
    try { lignes = JSON.parse(String(champs.lignes)); } catch { return { erreur: 'lignes' }; }
    if (!Array.isArray(lignes) || !lignes.length || lignes.length > LIGNES_MAX) return { erreur: 'lignes' };
  }
  const lot = lignes.length > 1 ? String(champs.lot || '').replace(/[^a-z0-9]/g, '').slice(0, 12) : '';
  const signalements = [];
  for (const l of lignes) {
    const r = valider({ ...champs, acte: l && l.acte, prix: l && l.prix }, maintenant);
    if (r.erreur) return r;
    signalements.push({ ...r.signalement, ...(nature === 'devis' ? { nature } : {}), ...(lot ? { lot } : {}) });
  }
  return { signalements };
}

// Vrai si cette adresse a déjà envoyé un signalement dans la dernière minute.
async function dejaVu(context, cle) {
  const requete = new Request(new URL('/__limite/' + cle, context.request.url).toString());
  if (await caches.default.match(requete)) return true;
  context.waitUntil(caches.default.put(requete,
    new Response('1', { headers: { 'Cache-Control': 'max-age=60' } })));
  return false;
}

async function empreinte(texte) {
  const octets = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(texte));
  return [...new Uint8Array(octets)].slice(0, 12).map(b => b.toString(16).padStart(2, '0')).join('');
}

export async function onRequestPost(context) {
  const { request, env } = context;
  const merci = new URL('/merci/', request.url).toString();
  let champs, facture = null;
  try {
    const donnees = await request.formData();
    champs = Object.fromEntries(donnees);
    const f = donnees.get('facture');
    if (f && typeof f === 'object' && f.size > 0) facture = f;
    delete champs.facture;
  } catch {
    return new Response('Formulaire illisible', { status: 400 });
  }
  if (facture && (facture.size > FACTURE_MAX || !FACTURE_TYPES.has(facture.type))) {
    return new Response('Facture : image (JPEG, PNG, WebP, HEIC) ou PDF de 5 Mo au plus. Revenez en arrière pour la changer ou la retirer.',
                        { status: 400, headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
  }
  // Page d'origine : seul son chemin est gardé
  try {
    champs.page = new URL(request.headers.get('Referer') || '').pathname;
  } catch {
    champs.page = '';
  }

  // Robot : le champ invisible a été rempli. On répond comme si de rien n'était.
  if (champs.site_web) return Response.redirect(merci, 303);

  const resultat = validerLot({ ...champs, lot: crypto.randomUUID().slice(0, 8) });
  if (resultat.erreur) {
    return new Response(`Signalement incomplet (${resultat.erreur}). Revenez en arrière pour le corriger.`,
                        { status: 400, headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
  }
  const lot = resultat.signalements;
  const s = lot[0];

  const ip = request.headers.get('CF-Connecting-IP') || '';
  if (await dejaVu(context, await empreinte(ip + (env.SEL || 'vetotarifs')))) {
    return Response.redirect(merci, 303);
  }
  let idFacture = '';
  if (env.SIGNALEMENTS) {
    const id = crypto.randomUUID().slice(0, 8);
    if (facture) {
      idFacture = s.date.slice(0, 10) + '-' + id;
      // Métadonnées KV : 1 024 octets au plus, d'où le résumé tronqué des lignes
      const resume = lot.map(l => l.acte + ' ' + l.prix).join(', ').slice(0, 300);
      await env.SIGNALEMENTS.put('f:' + idFacture, await facture.arrayBuffer(),
        { expirationTtl: FACTURE_TTL, metadata: { type: facture.type, taille: facture.size, acte: s.acte,
                                                   prix: s.prix, lignes: resume, nature: s.nature || 'paye',
                                                   clinique: s.clinique, date: s.date } });
      for (const l of lot) l.facture = true;    // seul un drapeau est exporté
    }
    // Une clé par ligne : l'export (signalements.js) lit une déclaration par clé
    for (let i = 0; i < lot.length; i++) {
      await env.SIGNALEMENTS.put('s:' + s.date + ':' + id + (lot.length > 1 ? '-' + i : ''), '1',
                                 { metadata: lot[i] });
    }
  }

  // Copie par courriel, sans retarder la réponse ; l'adresse facultative du
  // visiteur ne va qu'au courriel, jamais au stockage. Le nom de la clinique,
  // lisible, accompagne sa clé dans le courriel.
  // Un essai (champ essai=1) suit tout le circuit, courriel compris, mais
  // l'import le laisse de côté : il n'est jamais publié.
  const copie = { ...s, _subject: (s.essai ? '[ESSAI] ' : '') + 'Signalement de prix VétoTarifs'
                  + (lot.length > 1 ? ` (${lot.length} lignes${s.nature === 'devis' ? ', devis' : ''})` : '') };
  if (lot.length > 1) copie.lignes = lot.map(l => `${l.acte} : ${l.prix} €`).join(' ; ');
  if (champs.email) copie.email = String(champs.email).slice(0, 120);
  if (champs.nom_clinique) copie.nom_clinique = String(champs.nom_clinique).slice(0, 120);
  if (idFacture) copie.facture = new URL('/api/facture/' + idFacture, request.url).toString() + ' (clé CLE_ADMIN, 90 jours)';
  context.waitUntil(fetch(FORMSPREE, {
    method: 'POST',
    // Formspree peut n'accepter que les envois provenant du domaine du site
    headers: { 'Content-Type': 'application/json', 'Accept': 'application/json',
               'Origin': new URL(request.url).origin,
               'Referer': new URL(s.page || '/', request.url).toString() },
    body: JSON.stringify(copie),
  }).catch(() => {}));
  return Response.redirect(merci, 303);
}
