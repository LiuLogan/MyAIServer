// Exercise the exact client code. The API-only tests build their own JSON.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const [target, scripts] = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
async function exercise(script, fn, path) {
  const id = '-_8';
  const raw = Uint8Array.from([251, 255]).buffer;
  const context = {
    atob, btoa, URLSearchParams, prompt: () => 'phone',
    document: { getElementById: () => ({ value: 'phone' }) },
    location: { hash: '#token=dummy', pathname: '/__owu_remote/enroll', reload() {} },
    history: { replaceState() {} },
    navigator: { credentials: { create: credential, get: credential } },
    fetch: async (url, req) => {
      const data = JSON.parse(req.body);
      requests.push([url, data]);
      return { status: 200, json: async () => ({
        flow: 'flow', next: data.next, options: {
          challenge: id, user: { id }, allowCredentials: [{ id }], excludeCredentials: [{ id }]
        }
      }) };
    }
  };
  const requests = [];
  async function credential({ publicKey }) {
    assert.deepEqual([...new Uint8Array(publicKey.challenge)], [251, 255]);
    return { id, rawId: raw, type: 'public-key', response: {
      clientDataJSON: raw, authenticatorData: raw, signature: raw, attestationObject: raw
    }};
  }
  vm.runInNewContext(script, context);
  await context[fn]();
  assert.deepEqual(requests.map(r => r[0]), ['options', 'verify'].map(s => '/__owu_remote/' + path + '/' + s));
  assert.equal(requests[1][1].credential.rawId, id);
  if (fn === 'doEnroll') assert.equal(requests[1][1].token, 'dummy');
  if (fn === 'doLogin') assert.equal(context.location.href, target);
}
(async () => {
  await exercise(scripts[0], 'doEnroll', 'enroll');
  await exercise(scripts[1], 'doLogin', 'auth');
  await exercise(scripts[2], 'doAdd', 'account/passkey');
})().catch(error => { console.error(error); process.exitCode = 1; });
