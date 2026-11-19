/*
 * POST /api/erreur — reçoit le signalement d'un prix erroné (lien « Prix
 * erroné ? » sous chaque fiche tarifée).
 *
 * Même circuit que /api/signalement :
 *   1. contrôle de forme (acte, clé de la fiche, prix affiché, motif) ;
 *   2. piège à robots (champ invisible) et un seul envoi par minute et par
 *      adresse IP (empreinte seulement, jamais l'adresse) ;
 *   3. enregistrement dans SIGNALEMENTS (Workers KV) sous « e: », lu chaque
 *      jour par .github/workflows/signalements.yml : le prix visé est masqué,
 *      puis la page de tarifs de la clinique est relue (scripts/erreurs.py) ;
 *   4. copie à Formspree, avec le nom de la clinique, la précision et le
 *      courriel facultatifs, qui ne vont jamais au stockage.
 */

const FORMSPREE = 'https://formspree.io/f/xnpabpqe';
export const MOTIFS = new Set(['prix-change', 'autre-soin', 'fermee', 'autre']);

// Contrôle de forme ; les règles de fond (clinique connue, prix encore
// affiché) viennent à l'import (scripts/erreurs.py).
export function validerErreur(champs, maintenant = new Date()) {
  const acte = String(champs.acte || '').trim();
  const clinique = String(champs.clinique || '').trim();
  const prix = parseInt(String(champs.prix || '').replace(/[^\d]/g, ''), 10);
  const motif = String(champs.motif || '').trim();
  const correct = parseInt(String(champs.prix_correct || '').replace(/[^\d]/g, ''), 10);
  if (!/^[a-z][a-z-]{2,39}$/.test(acte)) return { erreur: 'acte' };
  if (!/^(o\d{1,15}|g[A-Za-z0-9_-]{10,80})$/.test(clinique)) return { erreur: 'clinique' };
  if (!(prix >= 1 && prix <= 5000)) return { erreur: 'prix' };
  if (!MOTIFS.has(motif)) return { erreur: 'motif' };
  return {
    erreur_prix: {
      date: maintenant.toISOString().slice(0, 19) + 'Z',
      acte, clinique, prix, motif,
      ...(correct >= 1 && correct <= 5000 ? { prix_correct: correct } : {}),
      page: String(champs.page || '').slice(0, 120),
      ...(champs.essai ? { essai: true } : {}),
    },
  };
}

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
  const merci = new URL('/merci-signalement/', request.url).toString();
  let champs;
  try {
    champs = Object.fromEntries(await request.formData());
  } catch {
    return new Response('Formulaire illisible', { status: 400 });
  }
  try {
    champs.page = new URL(request.headers.get('Referer') || '').pathname;
  } catch {
    champs.page = '';
  }
  if (champs.site_web) return Response.redirect(merci, 303);     // robot

  const resultat = validerErreur(champs);
  if (resultat.erreur) {
    return new Response(`Signalement incomplet (${resultat.erreur}). Revenez en arrière pour le corriger.`,
                        { status: 400, headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
  }
  const e = resultat.erreur_prix;
  const ip = request.headers.get('CF-Connecting-IP') || '';
  // Clé distincte de /api/signalement : signaler une erreur n'empêche pas de déclarer son prix
  if (await dejaVu(context, await empreinte('erreur' + ip + (env.SEL || 'vetotarifs')))) {
    return Response.redirect(merci, 303);
  }
  e.id = e.date.slice(0, 10) + '-' + crypto.randomUUID().slice(0, 8);
  if (env.SIGNALEMENTS) {
    await env.SIGNALEMENTS.put('e:' + e.id, '1', { metadata: e });
  }
  const copie = { ...e, _subject: (e.essai ? '[ESSAI] ' : '') + 'Prix erroné signalé sur VétoTarifs' };
  for (const champ of ['nom_clinique', 'ville_clinique', 'precision', 'email']) {
    if (champs[champ]) copie[champ] = String(champs[champ]).slice(0, champ === 'precision' ? 300 : 120);
  }
  context.waitUntil(fetch(FORMSPREE, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Accept': 'application/json',
               'Origin': new URL(request.url).origin,
               'Referer': new URL(e.page || '/', request.url).toString() },
    body: JSON.stringify(copie),
  }).catch(() => {}));
  return Response.redirect(merci, 303);
}
