/*
 * GET /api/signalements — liste des prix signalés en attente de publication.
 *
 * Lu chaque nuit par .github/workflows/signalements.yml. Ne contient que des
 * champs destinés à être publiés (acte, prix, année, clé de la fiche de la
 * clinique, page d'origine, date) : ni adresse électronique, ni adresse IP.
 * Chaque signalement est rangé dans les métadonnées de sa clé : une seule
 * requête de liste par tranche de 1 000, sans lecture individuelle.
 */
export async function onRequestGet({ env }) {
  const entetes = { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' };
  if (!env.SIGNALEMENTS) {
    return new Response(JSON.stringify({ etat: 'stockage non configuré', signalements: [] }),
                        { headers: entetes });
  }
  const signalements = [];
  let curseur;
  do {
    const page = await env.SIGNALEMENTS.list({ prefix: 's:', cursor: curseur });
    for (const k of page.keys) if (k.metadata) signalements.push(k.metadata);
    curseur = page.list_complete ? undefined : page.cursor;
  } while (curseur);
  return new Response(JSON.stringify({ etat: 'ok', signalements }), { headers: entetes });
}
