/*
 * GET /donnees/<fichier>.json — listes nationales de prix, chargées par
 * static/js/liste.js quand le visiteur choisit « Toute la France ».
 *
 * Ces fichiers contiennent toute la base d'un acte (clinique, adresse, prix,
 * date). Ils ne sont servis qu'aux pages du site : un navigateur qui exécute
 * liste.js envoie « Sec-Fetch-Site: same-origin » (ou, à défaut, un Referer du
 * site). Un téléchargement direct ou un robot reçoit 403 et le renvoi aux
 * mentions légales. Cela n'arrête pas un copieur décidé (il suffit d'imiter
 * l'en-tête) ; cela empêche la copie en un clic et rend la mauvaise foi
 * évidente. Le droit du producteur de base de données fait le reste.
 */
const DOMAINES = new Set(['vetotarifs.fr', 'www.vetotarifs.fr']);

function duSite(request) {
  const sfs = request.headers.get('Sec-Fetch-Site');
  if (sfs) return sfs === 'same-origin';
  // Navigateur sans Sec-Fetch-* (anciens Safari) : on se rabat sur le Referer
  const ref = request.headers.get('Referer');
  if (!ref) return false;
  try {
    const h = new URL(ref).hostname;
    return DOMAINES.has(h) || h.endsWith('.vetotarifs.pages.dev');
  } catch (e) { return false; }
}

export async function onRequestGet({ request, env }) {
  if (!duSite(request)) {
    return new Response(
      "Ces fichiers alimentent les pages de vetotarifs.fr. La base des prix n'est pas " +
      "téléchargeable : voir https://vetotarifs.fr/mentions-legales/#base-de-donnees\n",
      { status: 403, headers: { 'Content-Type': 'text/plain; charset=utf-8',
                                'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex' } });
  }
  return env.ASSETS.fetch(request);
}
