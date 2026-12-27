// @ts-nocheck
/**
 * Small, GET-only reconciliation path for a missed live completion event.
 * Never mutates chat history itself: Chat.svelte validates the target, and the
 * controller only reports a server-completed assistant message through
 * onRecovered after re-checking that no live event or navigation happened.
 */

/** 初始逐级降频退避序列；轮询总时长受 COMPLETION_RECOVERY_WINDOW_MS 硬窗口约束。 */
export const COMPLETION_RECOVERY_DELAYS_MS = [2000, 5000, 10000, 20000, 30000, 45000];

/** 对账总窗口，对齐网关上游超时（OWU_REMOTE_UPSTREAM_TIMEOUT 默认 300s）；超过窗口有限停止，不无限轮询。 */
export const COMPLETION_RECOVERY_WINDOW_MS = 300_000;

export function makeRecoveryTarget({
	chatId,
	activeChatId,
	currentId,
	messageId,
	message,
	stream,
	hasStream,
	embedded,
	temporary,
	isTemporaryChat,
	branchIds
}) {
	if (embedded || temporary || !chatId || !messageId) return null;
	if (isTemporaryChat?.(chatId)) return null;
	if (activeChatId !== chatId) return null;
	if (!message || message.role !== 'assistant' || message.done === true || message.error) return null;
	// 多模型并列时兄弟列也是可恢复目标：外部传入当前可见分支集合时按分支过滤；
	// 未传入时回退到旧的 currentId 严格相等判定，保持旧调用方兼容。
	if (branchIds) {
		if (!branchIds.has(messageId)) return null;
	} else if (currentId !== messageId) {
		return null;
	}

	const queueBusy = Boolean(stream?.queue?.length);

	return {
		message,
		queueBusy,
		revision: {
			content: message.content ?? null,
			output: message.output ?? null,
			done: message.done,
			error: message.error ?? null,
			hasStream: Boolean(hasStream),
			sequence: stream?.sequence ?? null,
			queueLength: stream?.queue?.length ?? 0,
			currentId,
			parentId: message.parentId ?? null,
			metaRunId: message.meta?.run_id ?? null
		}
	};
}

export function extractRecoverableServerMessage(chatPayload, messageId) {
	if (!chatPayload || typeof chatPayload !== 'object' || !messageId) return null;
	const messages = chatPayload?.chat?.history?.messages ?? chatPayload?.chat?.messages;
	const message = messages?.[messageId];
	if (!message || typeof message !== 'object') return null;
	if (message.role !== 'assistant') return null;
	if (message.done !== true) return null;
	// 服务端终态允许带 error（chat:message:error 事件丢失时仍能对账收尾）。
	return message;
}

export function buildRecoveredMessage(localMessage, serverMessage) {
	if (!localMessage || !serverMessage) return null;
	if (localMessage.role !== 'assistant' || serverMessage.role !== 'assistant') return null;
	if (localMessage.done === true || localMessage.error) return null;
	if (serverMessage.done !== true) return null;

	const recovered = { ...localMessage, done: true };
	if (typeof serverMessage.content === 'string') recovered.content = serverMessage.content;
	for (const key of [
		'output',
		'sources',
		'usage',
		'contextBreakdown',
		'selectedModelId',
		'strategy'
	]) {
		if (Object.prototype.hasOwnProperty.call(serverMessage, key)) {
			recovered[key] = serverMessage[key];
		}
	}
	// 合并服务端错误终态到本地消息；本地已有 error/done 的情况在上面已拒绝。
	if (serverMessage.error != null) recovered.error = serverMessage.error;
	if (serverMessage.meta && typeof serverMessage.meta === 'object') {
		recovered.meta = serverMessage.meta;
	}
	return recovered;
}

function sameRevision(a, b) {
	return JSON.stringify(a) === JSON.stringify(b);
}

/**
 * Finite backoff controller. One watcher per (chatId, messageId).
 * fetchChat must be a read-only GET; all errors are swallowed here and never
 * touch chat state. onRecovered must synchronously apply the recovered message
 * and return true only if it actually did so; false (or a rejected async
 * result) leaves the target in place and retries within the bounded window.
 */
export function createCompletionRecoveryController({
	fetchChat,
	getTarget,
	onRecovered,
	delays = COMPLETION_RECOVERY_DELAYS_MS,
	windowMs = COMPLETION_RECOVERY_WINDOW_MS,
	now = () => Date.now(),
	setTimer = (fn, ms) => setTimeout(fn, ms),
	clearTimer = (timer) => clearTimeout(timer)
}) {
	const entries = new Map();
	const keyOf = (chatId, messageId) => `${chatId}:${messageId}`;

	const stop = (key, entry) => {
		if (!entry || entry.finished) return;
		entry.finished = true;
		if (entry.timer !== null) {
			clearTimer(entry.timer);
			entry.timer = null;
		}
		if (entry.controller) {
			try {
				entry.controller.abort();
			} catch {
				// AbortController.abort() is best-effort.
			}
			entry.controller = null;
		}
		if (entries.get(key) === entry) entries.delete(key);
	};

	const schedule = (key, entry, bumpSlot = true) => {
		if (entry.finished) return;
		// 超过对账总窗口：有限停止，不再排程。
		if (now() - entry.startedAt >= windowMs) {
			stop(key, entry);
			return;
		}
		if (bumpSlot) entry.round = Math.min(entry.round + 1, delays.length - 1);
		const delay = delays[Math.min(entry.round, delays.length - 1)];
		entry.timer = setTimer(() => {
			entry.timer = null;
			void attempt(key, entry);
		}, delay);
	};

	const attempt = async (key, entry) => {
		if (entry.finished) return;
		entry.effectiveAttempts += 1;

		let before = null;
		try {
			before = getTarget({ chatId: entry.chatId, messageId: entry.messageId });
		} catch {
			before = null;
		}
		// 永久失效（切会话/编辑分支/本地已 done 或 error 等）：停止对账。
		if (!before) {
			stop(key, entry);
			return;
		}

		// 本地队列暂时还有未消费事件：不发起 GET，稍后重试，不消耗有效尝试、不降频。
		if (before.queueBusy) {
			schedule(key, entry, false);
			return;
		}

		const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
		entry.controller = controller;
		let payload = null;
		try {
			payload = await fetchChat(entry.chatId, controller?.signal);
		} catch {
			payload = null;
		} finally {
			if (entry.controller === controller) entry.controller = null;
		}

		if (entry.finished) return;
		if (controller?.signal.aborted) {
			stop(key, entry);
			return;
		}

		let after = null;
		try {
			after = getTarget({ chatId: entry.chatId, messageId: entry.messageId });
		} catch {
			after = null;
		}
		if (!after) {
			stop(key, entry);
			return;
		}

		// 本地队列暂时还有未消费事件：稍后重试，不消耗有效尝试、不降频。
		if (after.queueBusy) {
			schedule(key, entry, false);
			return;
		}

		// GET 期间有 live 进展：绝不覆盖；重新排程但不递增有效尝试计数、不降频。
		if (!sameRevision(before.revision, after.revision)) {
			schedule(key, entry, false);
			return;
		}

		if (!payload) {
			// Network/HTTP error: keep local state untouched and try the next backoff.
			schedule(key, entry, true);
			return;
		}

		const serverMessage = extractRecoverableServerMessage(payload, entry.messageId);
		if (!serverMessage) {
			// Not completed (or not a valid assistant message): never guess.
			schedule(key, entry, true);
			return;
		}

		const recoveredMessage = buildRecoveredMessage(after.message, serverMessage);
		if (!recoveredMessage) {
			// 本地消息已被判定为不可恢复（已 done/error 等）：停止对账。
			stop(key, entry);
			return;
		}

		let applied;
		try {
			applied = onRecovered({
				chatId: entry.chatId,
				messageId: entry.messageId,
				localMessage: after.message,
				serverMessage,
				recoveredMessage,
				payload,
				attempt: entry.effectiveAttempts
			});
			if (applied && typeof applied.then === 'function') applied = await applied;
		} catch {
			// Recovery is best-effort; never let it break the chat surface.
			applied = false;
		}
		// onRecovered 返回 false（或异步被拒）表示未应用，留待下次重试；返回 true 才收尾。
		if (applied === false) {
			schedule(key, entry, true);
			return;
		}
		stop(key, entry);
	};

	const watch = (chatId, messageId) => {
		if (!chatId || !messageId) return;
		const key = keyOf(chatId, messageId);
		const previous = entries.get(key);
		if (previous) stop(key, previous);
		const entry = {
			chatId,
			messageId,
			startedAt: now(),
			round: 0,
			effectiveAttempts: 0,
			timer: null,
			controller: null,
			finished: false
		};
		entries.set(key, entry);
		schedule(key, entry, false);
	};

	const cancelWhere = (predicate) => {
		for (const [key, entry] of [...entries]) {
			if (predicate(entry)) stop(key, entry);
		}
	};

	const cancelMessage = (chatId, messageId) => {
		if (!messageId) return;
		cancelWhere((entry) => entry.messageId === messageId && (!chatId || entry.chatId === chatId));
	};
	const cancelChat = (chatId) => {
		if (!chatId) return;
		cancelWhere((entry) => entry.chatId === chatId);
	};
	const cancelExceptChat = (chatId) => cancelWhere((entry) => entry.chatId !== chatId);
	const cancelAll = () => cancelWhere(() => true);

	return {
		watch,
		cancelMessage,
		cancelChat,
		cancelExceptChat,
		cancelAll,
		activeKeys: () => [...entries.keys()]
	};
}
