import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import {
	COMPLETION_RECOVERY_DELAYS_MS,
	COMPLETION_RECOVERY_WINDOW_MS,
	buildRecoveredMessage,
	createCompletionRecoveryController,
	extractRecoverableServerMessage,
	makeRecoveryTarget
} from '../source/Local-GPT-UI/src/lib/components/chat/completionRecovery.js';

const here = path.dirname(new URL(import.meta.url).pathname.replace(/^\//, ''));
const forkRoot = path.resolve(here, '..');
const chatDirs = {
	'spin-release': path.join(forkRoot, 'source', 'spin-release', 'src', 'lib', 'components', 'chat'),
	'Local-GPT-UI': path.join(forkRoot, 'source', 'Local-GPT-UI', 'src', 'lib', 'components', 'chat')
};

async function flush() {
	for (let i = 0; i < 30; i++) await Promise.resolve();
}

function makeFakeTimers() {
	let now = 0;
	let nextId = 1;
	const timers = new Map();
	const clock = {
		get now() {
			return now;
		}
	};
	return {
		clock,
		setTimer(fn, ms) {
			const id = nextId++;
			timers.set(id, { fn, at: now + ms });
			return id;
		},
		clearTimer(id) {
			timers.delete(id);
		},
		get pending() {
			return timers.size;
		},
		async advance(ms) {
			const target = now + ms;
			while (true) {
				let next = null;
				for (const [id, timer] of timers) {
					if (timer.at <= target && (!next || timer.at < next.timer.at)) next = { id, timer };
				}
				if (!next) break;
				timers.delete(next.id);
				now = next.timer.at;
				next.timer.fn();
				await flush();
			}
			now = target;
		}
	};
}

function makeState(overrides = {}) {
	const message =
		overrides.message ??
		{
			id: 'm1',
			parentId: 'u1',
			role: 'assistant',
			content: '',
			done: false,
			childrenIds: ['m1', 'm-other'],
			model: 'gpt-5.6-luna',
			modelName: 'gpt-5.6-luna',
			modelIdx: 0,
			meta: undefined
		};
	return {
		chatId: 'c1',
		activeChatId: 'c1',
		currentId: message.id,
		messageId: message.id,
		message,
		stream: { sequence: undefined, queue: [] },
		hasStream: true,
		embedded: false,
		temporary: false,
		branchIds: null,
		isTemporaryChat: (id) => id.startsWith('temp-'),
		...overrides
	};
}

function targetGetter(state) {
	return ({ chatId, messageId }) =>
		makeRecoveryTarget({
			chatId,
			activeChatId: state.activeChatId,
			currentId: state.currentId,
			messageId,
			message: state.message,
			stream: state.stream,
			hasStream: state.hasStream,
			embedded: state.embedded,
			temporary: state.temporary,
			isTemporaryChat: state.isTemporaryChat,
			branchIds: state.branchIds
		});
}

function completedPayload(messageId = 'm1', extra = {}) {
	return {
		chat: {
			history: {
				messages: {
					[messageId]: {
						id: messageId,
						role: 'assistant',
						done: true,
						content: 'server final answer',
						output: [{ type: 'message', content: [{ type: 'output_text', text: 'server final answer' }] }],
						usage: { input_tokens: 10, output_tokens: 20 },
						meta: { response_ended_at: 1234 },
						...extra
					}
				}
			}
		}
	};
}

function incompletePayload(messageId = 'm1') {
	return {
		chat: {
			history: {
				messages: {
					[messageId]: { ...completedPayload(messageId).chat.history.messages[messageId], done: false }
				}
			}
		}
	};
}

test('spin-release 与 Local-GPT-UI 三份同名源码逐字节一致（SHA256）', () => {
	const files = ['completionRecovery.js', 'Chat.svelte', 'historyLoadGuard.js'];
	for (const file of files) {
		const a = crypto
			.createHash('sha256')
			.update(fs.readFileSync(path.join(chatDirs['spin-release'], file)))
			.digest('hex');
		const b = crypto
			.createHash('sha256')
			.update(fs.readFileSync(path.join(chatDirs['Local-GPT-UI'], file)))
			.digest('hex');
		assert.equal(a, b, `${file} 两份源码哈希不一致`);
	}
});

test('makeRecoveryTarget rejects temporary, embedded, switched, edited, stopped and errored states', () => {
	const valid = makeState();
	assert.ok(targetGetter(valid)({ chatId: 'c1', messageId: 'm1' }));

	const rejected = [
		makeState({ temporary: true }),
		makeState({ chatId: 'temp-1' }),
		makeState({ embedded: true }),
		makeState({ activeChatId: 'c2' }),
		makeState({ currentId: 'other' }),
		makeState({ message: { ...valid.message, done: true } }),
		makeState({ message: { ...valid.message, error: { content: 'failed' } } }),
		makeState({ stream: undefined, hasStream: false })
	];
	for (const state of rejected.slice(0, -1)) {
		assert.equal(targetGetter(state)({ chatId: state.chatId, messageId: 'm1' }), null);
	}
	// No live stream key is still a valid pending target.
	assert.ok(targetGetter(rejected.at(-1))({ chatId: 'c1', messageId: 'm1' }));

	// queue 非空属于暂时不可用：仍返回目标并标记 queueBusy，由控制器延后重试。
	const queued = makeState({ stream: { queue: [{}], sequence: undefined } });
	const queuedTarget = targetGetter(queued)({ chatId: 'c1', messageId: 'm1' });
	assert.ok(queuedTarget);
	assert.equal(queuedTarget.queueBusy, true);
});

test('extractRecoverableServerMessage requires exact assistant message and done=true, error 终态可接受', () => {
	const payload = completedPayload('m1');
	assert.equal(extractRecoverableServerMessage(payload, 'm1').content, 'server final answer');
	assert.equal(extractRecoverableServerMessage(payload, 'other'), null);

	const msg = payload.chat.history.messages.m1;
	const wrap = (message) => ({ chat: { history: { messages: { m1: message } } } });
	assert.equal(extractRecoverableServerMessage(wrap({ ...msg, done: false }), 'm1'), null);
	assert.equal(extractRecoverableServerMessage(wrap({ ...msg, done: 1 }), 'm1'), null);
	assert.equal(extractRecoverableServerMessage(wrap({ ...msg, role: 'user' }), 'm1'), null);
	// done=true + error 终态：允许被对账读取（控制器/构建层再合并 error 字段）。
	const errored = extractRecoverableServerMessage(wrap({ ...msg, error: 'boom' }), 'm1');
	assert.ok(errored);
	assert.equal(errored.error, 'boom');
	assert.equal(extractRecoverableServerMessage(null, 'm1'), null);
});

test('buildRecoveredMessage restores content/output/usage/meta and done; merges error on error terminal', () => {
	const local = makeState().message;
	const server = completedPayload().chat.history.messages.m1;
	const recovered = buildRecoveredMessage(local, server);
	assert.equal(recovered.done, true);
	assert.equal(recovered.content, 'server final answer');
	assert.deepEqual(recovered.usage, { input_tokens: 10, output_tokens: 20 });
	assert.deepEqual(recovered.meta, { response_ended_at: 1234 });
	assert.equal(recovered.id, local.id);
	assert.equal(recovered.parentId, local.parentId);
	assert.deepEqual(recovered.childrenIds, local.childrenIds);
	assert.equal(recovered.model, local.model);
	assert.equal(buildRecoveredMessage({ ...local, done: true }, server), null);
	assert.equal(buildRecoveredMessage({ ...local, error: { content: 'x' } }, server), null);
	assert.equal(buildRecoveredMessage(local, { ...server, done: false }), null);

	// 服务端 done=true + error：合并 error 到本地消息，done 置真。
	const erroredRecovered = buildRecoveredMessage(local, { ...server, error: { content: 'boom' } });
	assert.ok(erroredRecovered);
	assert.equal(erroredRecovered.done, true);
	assert.deepEqual(erroredRecovered.error, { content: 'boom' });
});

test('finite backoff recovers a completed server message once and applies content/done', async () => {
	const timers = makeFakeTimers();
	const state = makeState();
	let fetches = 0;
	let recovered = null;
	const controller = createCompletionRecoveryController({
		fetchChat: async () => {
			fetches++;
			return completedPayload();
		},
		getTarget: targetGetter(state),
		onRecovered: ({ recoveredMessage }) => {
			recovered = recoveredMessage;
			state.message = recoveredMessage;
			state.hasStream = false;
			state.stream = undefined;
			return true;
		},
		delays: COMPLETION_RECOVERY_DELAYS_MS,
		windowMs: COMPLETION_RECOVERY_WINDOW_MS,
		now: () => timers.clock.now,
		setTimer: timers.setTimer,
		clearTimer: timers.clearTimer
	});

	assert.ok(Array.isArray(COMPLETION_RECOVERY_DELAYS_MS));
	assert.ok(COMPLETION_RECOVERY_DELAYS_MS.length >= 4);
	assert.equal(COMPLETION_RECOVERY_WINDOW_MS, 300_000);
	controller.watch('c1', 'm1');
	await timers.advance(COMPLETION_RECOVERY_DELAYS_MS[0] - 1);
	assert.equal(fetches, 0);
	await timers.advance(1);
	assert.equal(fetches, 1);
	assert.equal(recovered.content, 'server final answer');
	assert.equal(recovered.done, true);
	assert.equal(recovered.usage.output_tokens, 20);
	assert.equal(state.message.done, true);
	assert.equal(controller.activeKeys().length, 0);
	assert.equal(timers.pending, 0);
});

test('incomplete server message is never applied and stops after the bounded window', async () => {
	const timers = makeFakeTimers();
	const state = makeState();
	let fetches = 0;
	let recoveredCount = 0;
	const controller = createCompletionRecoveryController({
		fetchChat: async () => {
			fetches++;
			return incompletePayload();
		},
		getTarget: targetGetter(state),
		onRecovered: () => {
			recoveredCount++;
			return true;
		},
		delays: [100, 200, 400],
		windowMs: 500,
		now: () => timers.clock.now,
		setTimer: timers.setTimer,
		clearTimer: timers.clearTimer
	});

	controller.watch('c1', 'm1');
	await timers.advance(1000);
	// 窗口内有限探测，超时后停止，不无限轮询。
	assert.ok(fetches >= 1 && fetches <= 4);
	assert.equal(recoveredCount, 0);
	assert.equal(state.message.done, false);
	assert.equal(state.message.content, '');
	assert.equal(controller.activeKeys().length, 0);
	assert.equal(timers.pending, 0);
});

test('live event during GET is not overwritten; next backoff uses a fresh snapshot', async () => {
	const timers = makeFakeTimers();
	const state = makeState();
	let resolveFirst;
	const firstPayload = new Promise((resolve) => (resolveFirst = resolve));
	let fetches = 0;
	const recovered = [];
	const controller = createCompletionRecoveryController({
		fetchChat: async () => {
			fetches++;
			return fetches === 1 ? firstPayload : completedPayload();
		},
		getTarget: targetGetter(state),
		onRecovered: ({ recoveredMessage }) => {
			recovered.push(recoveredMessage);
			state.message = recoveredMessage;
			state.hasStream = false;
			state.stream = undefined;
			return true;
		},
		delays: [100, 200],
		now: () => timers.clock.now,
		setTimer: timers.setTimer,
		clearTimer: timers.clearTimer
	});

	controller.watch('c1', 'm1');
	await timers.advance(100);
	assert.equal(fetches, 1);
	state.message = { ...state.message, content: 'live partial' };
	state.stream = { ...state.stream, sequence: 7 };
	resolveFirst(completedPayload('m1', { content: 'older server snapshot' }));
	await flush();
	assert.equal(recovered.length, 0);
	assert.equal(state.message.content, 'live partial');
	assert.equal(controller.activeKeys().length, 1);

	await timers.advance(200);
	assert.equal(fetches, 2);
	assert.equal(recovered.length, 1);
	assert.equal(recovered[0].content, 'server final answer');
	assert.equal(state.message.content, 'server final answer');
	assert.equal(state.message.done, true);
});

test('chat switch / edit / stop during wait or fetch prevents recovery and cleans up', async () => {
	// Chat switch while waiting: getTarget becomes ineligible, no fetch happens.
	{
		const timers = makeFakeTimers();
		const state = makeState();
		let fetches = 0;
		const controller = createCompletionRecoveryController({
			fetchChat: async () => {
				fetches++;
				return completedPayload();
			},
			getTarget: targetGetter(state),
			onRecovered: () => true,
			delays: [100],
			now: () => timers.clock.now,
			setTimer: timers.setTimer,
			clearTimer: timers.clearTimer
		});
		controller.watch('c1', 'm1');
		state.activeChatId = 'c2';
		await timers.advance(100);
		assert.equal(fetches, 0);
		assert.equal(controller.activeKeys().length, 0);
		assert.equal(timers.pending, 0);
	}

	// Edit/regenerate changes currentId and drops the branch: discard response.
	{
		const timers = makeFakeTimers();
		const state = makeState();
		let resolveFetch;
		const pending = new Promise((resolve) => (resolveFetch = resolve));
		let recovered = 0;
		let signalRef;
		const controller = createCompletionRecoveryController({
			fetchChat: async (_chatId, signal) => {
				signalRef = signal;
				return pending;
			},
			getTarget: targetGetter(state),
			onRecovered: () => {
				recovered++;
				return true;
			},
			delays: [100, 200],
			now: () => timers.clock.now,
			setTimer: timers.setTimer,
			clearTimer: timers.clearTimer
		});
		controller.watch('c1', 'm1');
		await timers.advance(100);
		state.currentId = 'm-new';
		state.branchIds = new Set(['u1', 'm-new']);
		resolveFetch(completedPayload());
		await flush();
		assert.equal(recovered, 0);
		assert.equal(controller.activeKeys().length, 0);
		assert.equal(timers.pending, 0);
		assert.equal(signalRef.aborted, false);
	}

	// User stop: explicit cancelMessage aborts the GET and clears all timers.
	{
		const timers = makeFakeTimers();
		const state = makeState();
		let resolveFetch;
		const pending = new Promise((resolve) => (resolveFetch = resolve));
		let recovered = 0;
		let signalRef;
		const controller = createCompletionRecoveryController({
			fetchChat: async (_chatId, signal) => {
				signalRef = signal;
				return pending;
			},
			getTarget: targetGetter(state),
			onRecovered: () => {
				recovered++;
				return true;
			},
			delays: [100, 200],
			now: () => timers.clock.now,
			setTimer: timers.setTimer,
			clearTimer: timers.clearTimer
		});
		controller.watch('c1', 'm1');
		await timers.advance(100);
		controller.cancelMessage('c1', 'm1');
		assert.equal(signalRef.aborted, true);
		assert.equal(controller.activeKeys().length, 0);
		assert.equal(timers.pending, 0);
		resolveFetch(completedPayload());
		await flush();
		assert.equal(recovered, 0);
	}

	// Destroy / cleanup: cancelAll clears a scheduled timer before it fires.
	{
		const timers = makeFakeTimers();
		const state = makeState();
		let fetches = 0;
		const controller = createCompletionRecoveryController({
			fetchChat: async () => {
				fetches++;
				return completedPayload();
			},
			getTarget: targetGetter(state),
			onRecovered: () => true,
			delays: [100],
			now: () => timers.clock.now,
			setTimer: timers.setTimer,
			clearTimer: timers.clearTimer
		});
		controller.watch('c1', 'm1');
		controller.cancelAll();
		await timers.advance(1000);
		assert.equal(fetches, 0);
		assert.equal(controller.activeKeys().length, 0);
		assert.equal(timers.pending, 0);
	}
});

test('network errors keep local state untouched and retries are finite; later success recovers', async () => {
	const timers = makeFakeTimers();
	const state = makeState();
	let fetches = 0;
	let recovered = null;
	const controller = createCompletionRecoveryController({
		fetchChat: async () => {
			fetches++;
			if (fetches < 3) throw new Error('network unavailable');
			return completedPayload();
		},
		getTarget: targetGetter(state),
		onRecovered: ({ recoveredMessage }) => {
			recovered = recoveredMessage;
			return true;
		},
		delays: [10, 20, 30],
		now: () => timers.clock.now,
		setTimer: timers.setTimer,
		clearTimer: timers.clearTimer
	});
	controller.watch('c1', 'm1');
	await timers.advance(10);
	assert.equal(state.message.done, false);
	assert.equal(state.message.content, '');
	await timers.advance(60);
	assert.equal(fetches, 3);
	assert.equal(recovered?.content, 'server final answer');
	assert.equal(controller.activeKeys().length, 0);
});

test('cancelExceptChat keeps only the active chat watcher', async () => {
	const timers = makeFakeTimers();
	const state = makeState({ chatId: 'c2', activeChatId: 'c2', messageId: 'm2', currentId: 'm2' });
	const recoveredByChat = [];
	const controller = createCompletionRecoveryController({
		fetchChat: async (chatId) => completedPayload(chatId === 'c2' ? 'm2' : 'm1'),
		getTarget: ({ chatId, messageId }) => {
			if (chatId !== 'c2') return null;
			return targetGetter(state)({ chatId, messageId });
		},
		onRecovered: ({ chatId }) => {
			recoveredByChat.push(chatId);
			return true;
		},
		delays: [100],
		now: () => timers.clock.now,
		setTimer: timers.setTimer,
		clearTimer: timers.clearTimer
	});
	controller.watch('c1', 'm1');
	controller.watch('c2', 'm2');
	controller.cancelExceptChat('c2');
	assert.deepEqual(controller.activeKeys(), ['c2:m2']);
	await timers.advance(100);
	assert.deepEqual(recoveredByChat, ['c2']);
	assert.equal(controller.activeKeys().length, 0);
});

// ---- 新增：7 项修复的 fake-timer 覆盖 ----

test('a) 服务端超过 28s（120s）才 done：有限窗口内降频探测成功恢复，不提前 stop', async () => {
	const timers = makeFakeTimers();
	const state = makeState();
	const doneAt = 120_000;
	let fetches = 0;
	let recovered = null;
	const controller = createCompletionRecoveryController({
		fetchChat: async () => {
			fetches++;
			return timers.clock.now >= doneAt ? completedPayload() : incompletePayload();
		},
		getTarget: targetGetter(state),
		onRecovered: ({ recoveredMessage }) => {
			recovered = recoveredMessage;
			state.message = recoveredMessage;
			state.hasStream = false;
			state.stream = undefined;
			return true;
		},
		delays: [1_000, 5_000, 10_000, 20_000, 30_000, 45_000],
		windowMs: COMPLETION_RECOVERY_WINDOW_MS,
		now: () => timers.clock.now,
		setTimer: timers.setTimer,
		clearTimer: timers.clearTimer
	});

	controller.watch('c1', 'm1');
	// 28s（旧预算上限）之前仍未完成，此时不应已停止。
	await timers.advance(28_000);
	assert.equal(recovered, null);
	assert.equal(controller.activeKeys().length, 1);
	assert.ok(fetches >= 2);

	await timers.advance(doneAt - 28_000 + 40_000);
	assert.equal(recovered?.done, true);
	assert.equal(recovered?.content, 'server final answer');
	assert.equal(controller.activeKeys().length, 0);
	assert.equal(timers.pending, 0);
});

test('b) GET 期间多次 live revision 变化不消耗有效尝试，最终 done 时仍能恢复', async () => {
	const timers = makeFakeTimers();
	const state = makeState();
	let fetches = 0;
	let revisionChanges = 0;
	const recovered = [];
	const deferreds = [];
	const controller = createCompletionRecoveryController({
		fetchChat: async () => {
			fetches++;
			if (fetches <= 2) {
				return new Promise((resolve) => deferreds.push(resolve));
			}
			return completedPayload();
		},
		getTarget: targetGetter(state),
		onRecovered: ({ recoveredMessage, attempt }) => {
			recovered.push({ recoveredMessage, attempt });
			state.message = recoveredMessage;
			state.hasStream = false;
			state.stream = undefined;
			return true;
		},
		delays: [100, 300, 600],
		now: () => timers.clock.now,
		setTimer: timers.setTimer,
		clearTimer: timers.clearTimer
	});

	controller.watch('c1', 'm1');
	await timers.advance(100);
	assert.equal(fetches, 1);
	// 第一次 GET 飞行期间制造 live delta（revision 变化），再放行响应。
	state.message = { ...state.message, content: `live delta #${++revisionChanges}` };
	state.stream = { ...state.stream, sequence: revisionChanges };
	deferreds[0](incompletePayload());
	await flush();
	assert.equal(controller.activeKeys().length, 1);

	await timers.advance(300);
	assert.equal(fetches, 2);
	state.message = { ...state.message, content: `live delta #${++revisionChanges}` };
	state.stream = { ...state.stream, sequence: revisionChanges };
	deferreds[1](incompletePayload());
	await flush();
	assert.equal(controller.activeKeys().length, 1);

	await timers.advance(600);
	assert.equal(recovered.length, 1);
	assert.equal(recovered[0].recoveredMessage.done, true);
	// 有效尝试计数不超过真实 GET 轮次；revision 变化本身不额外消耗尝试。
	assert.ok(recovered[0].attempt <= fetches);
	assert.equal(controller.activeKeys().length, 0);
});

test('c) onRecovered 返回 false 时继续重试，下次返回 true 才收尾', async () => {
	const timers = makeFakeTimers();
	const state = makeState();
	let applied = 0;
	const recovered = [];
	const controller = createCompletionRecoveryController({
		fetchChat: async () => completedPayload(),
		getTarget: targetGetter(state),
		onRecovered: ({ recoveredMessage }) => {
			applied++;
			if (applied === 1) return false;
			recovered.push(recoveredMessage);
			state.message = recoveredMessage;
			state.hasStream = false;
			state.stream = undefined;
			return true;
		},
		delays: [100, 200],
		now: () => timers.clock.now,
		setTimer: timers.setTimer,
		clearTimer: timers.clearTimer
	});

	controller.watch('c1', 'm1');
	await timers.advance(100);
	assert.equal(applied, 1);
	assert.equal(recovered.length, 0);
	assert.equal(controller.activeKeys().length, 1);

	await timers.advance(200);
	assert.equal(applied, 2);
	assert.equal(recovered.length, 1);
	assert.equal(controller.activeKeys().length, 0);
});

test('d) 服务端 done:true + error 终态写回本地 done=true + error 并结束等待', async () => {
	const timers = makeFakeTimers();
	const state = makeState();
	let recovered = null;
	const controller = createCompletionRecoveryController({
		fetchChat: async () => completedPayload('m1', { error: { content: 'upstream failed' } }),
		getTarget: targetGetter(state),
		onRecovered: ({ recoveredMessage }) => {
			recovered = recoveredMessage;
			state.message = recoveredMessage;
			return true;
		},
		delays: [100],
		now: () => timers.clock.now,
		setTimer: timers.setTimer,
		clearTimer: timers.clearTimer
	});

	controller.watch('c1', 'm1');
	await timers.advance(100);
	assert.equal(recovered.done, true);
	assert.deepEqual(recovered.error, { content: 'upstream failed' });
	assert.equal(state.message.done, true);
	assert.deepEqual(state.message.error, { content: 'upstream failed' });
	assert.equal(controller.activeKeys().length, 0);
	assert.equal(timers.pending, 0);
});

test('e) stream.queue 非空时延后重试，queue 清空后下一次成功恢复，不立即 stop', async () => {
	const timers = makeFakeTimers();
	const state = makeState({ stream: { queue: [{ type: 'queued' }], sequence: undefined } });
	let fetches = 0;
	let recovered = null;
	let queueCleared = false;
	const controller = createCompletionRecoveryController({
		fetchChat: async () => {
			fetches++;
			return completedPayload();
		},
		getTarget: targetGetter(state),
		onRecovered: ({ recoveredMessage }) => {
			recovered = recoveredMessage;
			state.message = recoveredMessage;
			state.hasStream = false;
			state.stream = undefined;
			return true;
		},
		delays: [100, 200],
		now: () => timers.clock.now,
		setTimer: timers.setTimer,
		clearTimer: timers.clearTimer
	});

	controller.watch('c1', 'm1');
	await timers.advance(100);
	// 队列忙：不应发起 GET，也不应停止。
	assert.equal(fetches, 0);
	assert.equal(recovered, null);
	assert.equal(controller.activeKeys().length, 1);

	queueCleared = true;
	state.stream = { queue: [], sequence: undefined };
	await timers.advance(200);
	assert.equal(fetches, 1);
	assert.equal(recovered?.done, true);
	assert.equal(controller.activeKeys().length, 0);
	assert.ok(queueCleared);
});

test('f) 多模型兄弟列（currentId 指向另一列）仍可恢复；断开分支不可写回', async () => {
	const state = makeState({
		currentId: 'm-other',
		branchIds: new Set(['u1', 'm1', 'm-other'])
	});
	const sibling = makeRecoveryTarget({
		chatId: 'c1',
		activeChatId: 'c1',
		currentId: 'm-other',
		messageId: 'm1',
		message: state.message,
		stream: state.stream,
		hasStream: true,
		embedded: false,
		temporary: false,
		isTemporaryChat: state.isTemporaryChat,
		branchIds: state.branchIds
	});
	assert.ok(sibling);
	assert.equal(sibling.message.id, 'm1');

	// 目标不在当前可见分支（regenerate/编辑后断开）：拒绝。
	const detached = makeRecoveryTarget({
		chatId: 'c1',
		activeChatId: 'c1',
		currentId: 'm-other',
		messageId: 'm1',
		message: state.message,
		stream: state.stream,
		hasStream: true,
		embedded: false,
		temporary: false,
		isTemporaryChat: state.isTemporaryChat,
		branchIds: new Set(['u1', 'm-other'])
	});
	assert.equal(detached, null);
});

test('g) 超过总窗口仍未 done：有界停止，不无限轮询', async () => {
	const timers = makeFakeTimers();
	const state = makeState();
	let fetches = 0;
	const controller = createCompletionRecoveryController({
		fetchChat: async () => {
			fetches++;
			return incompletePayload();
		},
		getTarget: targetGetter(state),
		onRecovered: () => true,
		delays: [100, 200, 400],
		windowMs: 500,
		now: () => timers.clock.now,
		setTimer: timers.setTimer,
		clearTimer: timers.clearTimer
	});

	controller.watch('c1', 'm1');
	await timers.advance(5_000);
	assert.ok(fetches > 0);
	assert.ok(fetches <= 6);
	assert.equal(controller.activeKeys().length, 0);
	assert.equal(timers.pending, 0);
});

test('h) 正常 done 事件到达后 watcher 被取消（静态断言 Chat.svelte done 分支调用 cancelMessage）', () => {
	const chatSource = fs.readFileSync(
		path.join(chatDirs['spin-release'], 'Chat.svelte'),
		'utf8'
	);
	const doneStart = chatSource.indexOf('if (done) {');
	assert.ok(doneStart > 0, 'chatCompletionEventHandler done 分支存在');
	const doneBlock = chatSource.slice(doneStart, doneStart + 600);
	assert.match(doneBlock, /completionRecovery\.cancelMessage\(chatId, message\.id\)/);
	// 错误事件分支同样取消对应 watcher。
	assert.match(chatSource, /completionRecovery\.cancelMessage\(event\.chat_id, event\.message_id\)/);
});
