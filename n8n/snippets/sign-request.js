/**
 * HMAC signing for calls into the Technocede agent services.
 *
 * Drop this into a Code node immediately before every HTTP Request node that
 * targets the services. It signs the exact bytes that will be sent, so the
 * body built here is the body that must go out — do not let a later node
 * re-serialise it.
 *
 * Requires two n8n environment variables:
 *   TECHNOCEDE_HMAC_SECRET   shared secret, same value as N8N_HMAC_SECRET
 *   TECHNOCEDE_API_BASE      e.g. http://agent-services:8000
 *
 * The tenant is carried in X-Tenant-Id and may be a UUID or the slug.
 */
const crypto = require('crypto');

const secret = $env.TECHNOCEDE_HMAC_SECRET;
if (!secret) {
  throw new Error('TECHNOCEDE_HMAC_SECRET is not set on this n8n instance');
}

return $input.all().map((item) => {
  // The signature covers the exact bytes that will be sent. A GET carries no
  // body, so it signs the empty string — signing "{}" while sending nothing is
  // the mismatch that makes a correct secret look like an auth failure.
  const method = (item.json.method ?? 'POST').toUpperCase();
  const body = method === 'GET' ? '' : JSON.stringify(item.json.payload ?? {});
  const timestamp = Math.floor(Date.now() / 1000).toString();
  const signature = crypto
    .createHmac('sha256', secret)
    .update(`${timestamp}.${body}`)
    .digest('hex');

  return {
    json: {
      url: `${$env.TECHNOCEDE_API_BASE}${item.json.path}`,
      method,
      body,
      tenantId: item.json.tenantId,
      headers: {
        'Content-Type': 'application/json',
        'X-Tenant-Id': item.json.tenantId,
        'X-Technocede-Timestamp': timestamp,
        'X-Technocede-Signature': `sha256=${signature}`,
      },
    },
  };
});
