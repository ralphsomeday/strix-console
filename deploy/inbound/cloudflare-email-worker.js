// Cloudflare Email Worker: forwards mail for persona addresses on your own domain to the Strix Console.
// Set one secret on the Worker: INBOUND_URL = https://<console-domain>/inbound/<INBOUND_SECRET>
// Then route the persona addresses (or a catch-all for a test subdomain) to this Worker in Email Routing.
export default {
  async email(message, env) {
    if (message.rawSize > 1024 * 1024) return; // the Console drops mail over 1 MB anyway
    const raw = await new Response(message.raw).arrayBuffer();
    const r = await fetch(env.INBOUND_URL, {
      method: "POST",
      headers: { "Content-Type": "message/rfc822", "X-Envelope-To": message.to },
      body: raw,
    });
    if (!r.ok) message.setReject("Strix Console did not accept the message");
  },
};
