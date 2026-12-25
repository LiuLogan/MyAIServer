// Exercise the exact client code in a stubbed browser VM. No device access,
// no live requests. Input (stdin JSON): [targetUrl, [enrollScript, loginScript, accountScript]].
const assert = require('node:assert/strict');
const vm = require('node:vm');
const [target, scripts] = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));

async function exercise(script, fn, path, opts = {}) {
  const id = '-_8';
  const raw = Uint8Array.from([251, 255]).buffer;
  const requests = [];
  const msg = { textContent: '' };
  let secondCall = false;
  const context = {
    atob, btoa, URLSearchParams, prompt: () => 'phone',
    document: { getElementById: (el) => el === 'msg' ? msg : { value: 'phone' } },
    location: { hash: '#token=dummy', pathname: '/__owu_remote/enroll', reload() {} },
    history: { replaceState() {} },
    navigator: { credentials: { create: credential, get: credential } },
    fetch: async (url, req) => {
      const body = JSON.parse(req.body);
      requests.push({ url, body, headers: req.headers, credentials: req.credentials });
      const status = (!secondCall && opts.failStatus) ? 200 : (opts.failStatus || 200);
      secondCall = true;
      return { status, json: async () => ({
        flow: 'flow', next: target, options: {
          challenge: id, user: { id }, allowCredentials: [{ id }], excludeCredentials: [{ id }]
        }
      }) };
    }
  };
  async function credential({ publicKey }) {
    assert.deepEqual([...new Uint8Array(publicKey.challenge)], [251, 255]);
    return { id, rawId: raw, type: 'public-key', response: {
      clientDataJSON: raw, authenticatorData: raw, signature: raw, attestationObject: raw
    }};
  }
  vm.runInNewContext(script, context);

  // Base64URL helper round-trip against a known vector (fb ff -> -_8).
  const enc = context.bufToB64url(raw);
  assert.equal(enc, id);
  const back = context.b64urlToBuf(enc);
  assert.deepEqual([...new Uint8Array(back)], [251, 255]);

  await context[fn]();

  const expectedUrls = ['options', 'verify'].map(s => '/__owu_remote/' + path + '/' + s);
  assert.deepEqual(requests.map(r => r.url), expectedUrls);

  // Fetch contract: same-origin, JSON body, expected body shape.
  for (const req of requests) {
    assert.equal(req.headers['Content-Type'], 'application/json');
    assert.equal(req.credentials, 'same-origin');
  }
  const verify = requests[1].body;
  assert.equal(verify.credential.rawId, id);
  assert.ok(verify.flow, 'verify body must carry flow');
  assert.ok(verify.credential.id, 'verify body must carry credential id');
  if (fn === 'doEnroll') assert.equal(verify.token, 'dummy');

  if (opts.failStatus) {
    // Error submit path: a failure message is shown and no redirect happens.
    assert.notEqual(msg.textContent, '', 'failure message must be rendered');
    assert.equal(context.location.href, undefined);
  } else {
    if (fn === 'doLogin') assert.equal(context.location.href, target);
  }
}

(async () => {
  await exercise(scripts[0], 'doEnroll', 'enroll');
  await exercise(scripts[1], 'doLogin', 'auth');
  await exercise(scripts[2], 'doAdd', 'account/passkey');
  // Error paths: non-200 verify must surface a message without redirecting.
  await exercise(scripts[0], 'doEnroll', 'enroll', { failStatus: 401 });
  await exercise(scripts[1], 'doLogin', 'auth', { failStatus: 429 });
})().catch(error => { console.error(error); process.exitCode = 1; });
