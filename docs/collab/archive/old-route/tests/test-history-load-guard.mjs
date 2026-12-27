import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const forkRoot = path.resolve(here, '..');
const chatRoot = process.env.CHAT_SOURCE_ROOT
	? path.resolve(process.env.CHAT_SOURCE_ROOT)
	: path.join(forkRoot, 'source', 'Local-GPT-UI');
const chatDir = path.join(chatRoot, 'src', 'lib', 'components', 'chat');
const guardModule = await import(pathToFileURL(path.join(chatDir, 'historyLoadGuard.js')).href);
const { CHAT_LOAD_TIMEOUT_MS, CHAT_AUX_TIMEOUT_MS, loadWithTimeout } = guardModule;
const chatSource = fs.readFileSync(path.join(chatDir, 'Chat.svelte'), 'utf8');

const flush = () => new Promise((resolve) => setImmediate(resolve));

function makeClock() {
	const timers = [];
	return {
		timers,
		setTimer(fn, ms) {
			const timer = { fn, ms, cleared: false };
			timers.push(timer);
			return timer;
		},
		clearTimer(timer) {
			timer.cleared = true;
		}
	};
}

test('timeout constants stay finite and short enough for history loading', () => {
	assert.equal(CHAT_LOAD_TIMEOUT_MS, 15000);
	assert.equal(CHAT_AUX_TIMEOUT_MS, 5000);
});

test('resolves ok and clears the timer when the request finishes first', async () => {
	const clock = makeClock();
	const outcome = await loadWithTimeout(() => Promise.resolve({ id: 'chat-1' }), {
		setTimer: clock.setTimer,
		clearTimer: clock.clearTimer
	});
	assert.equal(outcome.status, 'ok');
	assert.deepEqual(outcome.value, { id: 'chat-1' });
	assert.equal(clock.timers.length, 1);
	assert.equal(clock.timers[0].cleared, true);
});

test('times out a hanging request, aborts its request signal and ignores the late result', async () => {
	const clock = makeClock();
	let requestSignal;
	let release;
	const pending = loadWithTimeout(
		(signal) => {
			requestSignal = signal;
			return new Promise((resolve) => (release = resolve));
		},
		{ timeoutMs: 25, setTimer: clock.setTimer, clearTimer: clock.clearTimer }
	);
	assert.equal(requestSignal.aborted, false);
	clock.timers[0].fn();
	const outcome = await pending;
	assert.equal(outcome.status, 'timeout');
	assert.equal(requestSignal.aborted, true);
	assert.equal(clock.timers[0].cleared, true);
	release({ id: 'too-late' });
	await flush();
	assert.equal(outcome.status, 'timeout');
	assert.equal('value' in outcome, false);
});

test('returns an error outcome for synchronous and asynchronous failures', async () => {
	const syncError = new Error('sync-fail');
	const syncOutcome = await loadWithTimeout(() => {
		throw syncError;
	});
	assert.equal(syncOutcome.status, 'error');
	assert.equal(syncOutcome.error, syncError);

	const asyncError = new Error('async-fail');
	const asyncOutcome = await loadWithTimeout(() => Promise.reject(asyncError));
	assert.equal(asyncOutcome.status, 'error');
	assert.equal(asyncOutcome.error, asyncError);
});

test('does not start when the parent signal is already aborted', async () => {
	const parent = new AbortController();
	parent.abort();
	let calls = 0;
	const outcome = await loadWithTimeout(
		() => {
			calls += 1;
			return Promise.resolve('never');
		},
		{ signal: parent.signal }
	);
	assert.equal(outcome.status, 'aborted');
	assert.equal(calls, 0);
});

test('parent abort cancels an in-flight request and ignores its late error', async () => {
	const clock = makeClock();
	const parent = new AbortController();
	let requestSignal;
	let reject;
	const pending = loadWithTimeout(
		(signal) => {
			requestSignal = signal;
			return new Promise((_, rejectPromise) => (reject = rejectPromise));
		},
		{ signal: parent.signal, setTimer: clock.setTimer, clearTimer: clock.clearTimer }
	);
	parent.abort();
	const outcome = await pending;
	assert.equal(outcome.status, 'aborted');
	assert.equal(requestSignal.aborted, true);
	assert.equal(clock.timers[0].cleared, true);
	reject(new Error('late-abort-error'));
	await flush();
	assert.equal(outcome.status, 'aborted');
});

test('timeout clears the timer and does not abort the parent navigation signal', async () => {
	const clock = makeClock();
	const parent = new AbortController();
	const pending = loadWithTimeout(() => new Promise(() => {}), {
		timeoutMs: 10,
		signal: parent.signal,
		setTimer: clock.setTimer,
		clearTimer: clock.clearTimer
	});
	clock.timers[0].fn();
	const outcome = await pending;
	assert.equal(outcome.status, 'timeout');
	assert.equal(parent.signal.aborted, false);
	assert.equal(clock.timers[0].cleared, true);
});

test('loadChat has bounded fetch, outer exception guard and preserves history on failure', () => {
	const start = chatSource.indexOf('const loadChatInner = async');
	const end = chatSource.indexOf('const loadChat = async', start);
	const inner = chatSource.slice(start, end);
	assert.ok(start > 0 && end > start, 'loadChatInner wrapper exists');
	assert.match(inner, /loadWithTimeout\(/);
	assert.match(inner, /outcome\.status === 'timeout'/);
	assert.match(inner, /outcome\.status === 'error'/);
	assert.match(inner, /chatLoadError = true/);
	assert.doesNotMatch(inner, /goto\('\/'\)/);
	const wrapper = chatSource.slice(end, end + 650);
	assert.match(wrapper, /loadChatInner\(signal, fresh\)/);
	assert.match(wrapper, /catch \(error\)/);
	assert.match(wrapper, /chatLoadError = true/);
});

test('manual history retry only reloads the current chat and never sends or refreshes messages', () => {
	const start = chatSource.indexOf('const retryChatLoad');
	const end = chatSource.indexOf('\n\t};', start);
	assert.ok(start > 0 && end > start, 'retryChatLoad exists');
	const retryBody = chatSource.slice(start, end);
	assert.match(retryBody, /navigateHandler\(\)/);
	assert.doesNotMatch(retryBody, /sendMessage|refreshChat|POST|fetch\(/);
	assert.match(chatSource, /chatLoadError && !loading/);
	assert.match(chatSource, /on:click=\{retryChatLoad\}/);
	assert.match(chatSource, /Failed to load chat/);
	assert.doesNotMatch(chatSource, /__owuTimer/);
});

test('functions 404-style rejection is captured as a non-throwing metadata outcome', async () => {
	const notFound = Object.assign(new Error('not found'), { detail: 'not found' });
	let outcome;
	await assert.doesNotReject(async () => {
		outcome = await loadWithTimeout(() => Promise.reject(notFound), {
			timeoutMs: CHAT_AUX_TIMEOUT_MS
		});
	});
	assert.equal(outcome.status, 'error');
	assert.equal(outcome.error, notFound);
	const defaultsStart = chatSource.indexOf('const setDefaults = async');
	const defaultsEnd = chatSource.indexOf('\n\tconst ', defaultsStart + 20);
	const defaults = chatSource.slice(defaultsStart, defaultsEnd);
	assert.doesNotMatch(defaults, /await getFunctions\(/);
	assert.match(defaults, /loadWithTimeout\(\(\) => getFunctions/);
});

test('setDefaults bounds permission metadata calls and still keeps completion recovery wired', () => {
	const defaultsStart = chatSource.indexOf('const setDefaults = async');
	const defaultsEnd = chatSource.indexOf('\n\tconst ', defaultsStart + 20);
	const defaults = chatSource.slice(defaultsStart, defaultsEnd);
	assert.match(defaults, /loadWithTimeout\(\(\) => getTools/);
	assert.match(defaults, /loadWithTimeout\(\(\) => getFunctions/);
	assert.match(defaults, /loadWithTimeout\(\(\) => getSkills/);
	assert.doesNotMatch(defaults, /if \(!\$tools\) tools\.set\(await getTools/);
	assert.match(chatSource, /completionRecovery/);
	const recovery = fs.readFileSync(path.join(chatDir, 'completionRecovery.js'), 'utf8');
	assert.match(recovery, /createCompletionRecoveryController/);
});