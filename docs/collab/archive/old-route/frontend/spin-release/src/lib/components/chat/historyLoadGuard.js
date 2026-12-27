// @ts-nocheck
/**
 * Bounded wait for a chat-history request. It never mutates chat state and
 * always resolves to an outcome so callers can show a visible retry state.
 */

export const CHAT_LOAD_TIMEOUT_MS = 15000;
export const CHAT_AUX_TIMEOUT_MS = 5000;

export function loadWithTimeout(
	start,
	{
		timeoutMs = CHAT_LOAD_TIMEOUT_MS,
		signal = null,
		setTimer = (fn, ms) => setTimeout(fn, ms),
		clearTimer = (timer) => clearTimeout(timer),
		AbortControllerImpl = typeof AbortController !== 'undefined' ? AbortController : null
	} = {}
) {
	return new Promise((resolve) => {
		if (signal?.aborted) {
			resolve({ status: 'aborted' });
			return;
		}

		const controller = AbortControllerImpl ? new AbortControllerImpl() : null;
		let settled = false;
		let timer = null;

		const finish = (outcome) => {
			if (settled) return;
			settled = true;
			if (timer !== null) {
				clearTimer(timer);
				timer = null;
			}
			signal?.removeEventListener?.('abort', onAbort);
			resolve(outcome);
		};

		const onAbort = () => {
			try {
				controller?.abort();
			} catch {}
			finish({ status: 'aborted' });
		};

		signal?.addEventListener?.('abort', onAbort, { once: true });
		timer = setTimer(() => {
			try {
				controller?.abort();
			} catch {}
			finish({ status: 'timeout' });
		}, timeoutMs);

		let request;
		try {
			request = Promise.resolve(start(controller?.signal));
		} catch (error) {
			finish({ status: 'error', error });
			return;
		}
		request.then(
			(value) => finish({ status: 'ok', value }),
			(error) => finish({ status: 'error', error })
		);
	});
}