/*
 * GET /api/facture/<id> — lecture d'une facture jointe à un signalement, par
 * le propriétaire du site seulement.
 *
 * La requête doit porter la clé secrète CLE_ADMIN (variable d'environnement
 * du projet Cloudflare Pages), en en-tête « X-Cle » ou en paramètre « cle ».
 * Sans clé configurée, ou avec une clé fausse : 404, sans distinction, pour
 * ne pas révéler l'existence du fichier. Les factures s'effacent d'elles-mêmes
 * 90 jours après l'envoi (functions/api/signalement.js).
 */
export async function onRequestGet({ request, env, params }) {
  const absent = new Response('Introuvable', { status: 404, headers: { 'Cache-Control': 'no-store' } });
  const url = new URL(request.url);
  const cle = request.headers.get('X-Cle') || url.searchParams.get('cle') || '';
  if (!env.CLE_ADMIN || !env.SIGNALEMENTS || cle.length < 16 || cle !== env.CLE_ADMIN) return absent;
  const id = String(params.id || '');
  if (!/^\d{4}-\d{2}-\d{2}-[0-9a-f]{8}$/.test(id)) return absent;
  const { value, metadata } = await env.SIGNALEMENTS.getWithMetadata('f:' + id, { type: 'arrayBuffer' });
  if (!value) return absent;
  return new Response(value, {
    headers: { 'Content-Type': (metadata && metadata.type) || 'application/octet-stream',
               'Content-Disposition': 'inline; filename="facture-' + id + '"',
               'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex',
               'X-Signalement': JSON.stringify({ acte: metadata && metadata.acte, prix: metadata && metadata.prix,
                                                 clinique: metadata && metadata.clinique, date: metadata && metadata.date }) } });
}
