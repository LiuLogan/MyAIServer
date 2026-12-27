/*
 * localModelOptions 离线测试（仅 Node 本地执行，不发请求、不跑 build）
 *
 * 运行：node options/localModelOptions.test.cjs
 */

'use strict';

const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');

const ROOT = path.resolve(__dirname, '..');
const MODULE_PATH = path.join(
	ROOT,
	'source',
	'Local-GPT-UI',
	'src',
	'lib',
	'components',
	'chat',
	'localModelOptions.ts'
);
const PROBE_PATH = path.resolve(ROOT, '..', '..', 'work', 'probe-real', 'models.json');
const ACCEPT_PATH = path.resolve(ROOT, '..', '..', 'work', 'acceptance', 'b-real-a-models.json');

function loadModule() {
	const ts = require(path.join(ROOT, 'source', 'Local-GPT-UI', 'node_modules', 'typescript'));
	const source = fs.readFileSync(MODULE_PATH, 'utf8');
	const out = ts.transpileModule(source, {
		compilerOptions: {
			module: ts.ModuleKind.CommonJS,
			target: ts.ScriptTarget.ES2020,
			strict: true
		},
		reportDiagnostics: true
	});
	assert.deepEqual(
		(out.diagnostics ?? []).map((d) => d.messageText),
		[],
		'TS 转译不应有诊断信息'
	);
	const mod = { exports: {} };
	new Function('module', 'exports', out.outputText)(mod, mod.exports);
	return { ts, source, exports: mod.exports };
}

const { ts, source, exports: api } = loadModule();
assert.equal(typeof api.getLocalPickerModels, 'function', '应导出 getLocalPickerModels');
const getLocalPickerModels = api.getLocalPickerModels;

const results = [];
function test(name, fn) {
	fn();
	results.push(`PASS ${name}`);
}

const readJson = (file) => JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
const probe = readJson(PROBE_PATH);
const accept = readJson(ACCEPT_PATH);
const acceptModels = accept.body.models;
const acceptById = new Map(acceptModels.map((m) => [m.id, m]));

const LABELS = {
	low: '轻度',
	medium: '标准',
	high: '深入',
	xhigh: '深度',
	max: '极致',
	ultra: '超强',
	persistent: '持续'
};

// 1. 快照核对：probe 与 acceptance 的 9 个 id / 档位 / 默认档完全一致
test('快照一致性：probe 与 acceptance 的 9 个模型档位/默认档无冲突', () => {
	assert.equal(probe.models.length, 9);
	assert.equal(acceptModels.length, 9);
	for (const pm of probe.models) {
		const am = acceptById.get(pm.id);
		assert.ok(am, `acceptance 缺少 ${pm.id}`);
		assert.deepEqual(pm.reasoning_levels, am.reasoning_levels, `${pm.id} 档位冲突`);
		assert.equal(pm.default_reasoning_level, am.default_reasoning_level, `${pm.id} 默认档冲突`);
	}
});

// 2. 九个精确 id 映射：档位 id 保持英文、中文标签正确、默认 low 排第一
test('九个精确 id：档位、标签、默认 low 第一', () => {
	const input = probe.models.map((m) => ({ id: m.id, name: m.name }));
	const out = getLocalPickerModels(input);
	assert.equal(out.length, 9);
	out.forEach((item, i) => {
		const snap = probe.models[i];
		assert.equal(item.id, snap.id);
		assert.equal(item.name, snap.name);
		assert.deepEqual(
			item.strengths.map((s) => s.id),
			snap.reasoning_levels,
			`${snap.id} 档位顺序应与快照一致（low 已在首位）`
		);
		assert.equal(item.strengths[0].id, snap.default_reasoning_level);
		assert.equal(item.strengths[0].id, 'low');
		for (const s of item.strengths) {
			assert.equal(s.label, LABELS[s.id], `${snap.id}/${s.id} 标签`);
		}
		assert.deepEqual(Object.keys(item).sort(), ['id', 'name', 'strengths']);
		for (const s of item.strengths) {
			assert.deepEqual(Object.keys(s).sort(), ['id', 'label']);
		}
	});
	const byId = new Map(out.map((m) => [m.id, m]));
	assert.deepEqual(
		byId.get('gpt-6.3-astra').strengths,
		[
			{ id: 'low', label: '轻度' },
			{ id: 'medium', label: '标准' },
			{ id: 'high', label: '深入' },
			{ id: 'xhigh', label: '深度' },
			{ id: 'max', label: '极致' },
			{ id: 'ultra', label: '超强' },
			{ id: 'persistent', label: '持续' }
		]
	);
	assert.deepEqual(
		byId.get('gpt-6-luna').strengths.map((s) => s.id),
		['low', 'medium', 'high', 'xhigh', 'max']
	);
	assert.deepEqual(
		byId.get('gpt-6.2-sol').strengths.map((s) => s.id),
		['low', 'medium', 'high', 'xhigh', 'max', 'ultra']
	);
});

// 3. 未知模型：展示但无档位；不做任何模糊匹配
test('未知模型显示但无档位，禁止 ID 模糊匹配', () => {
	const unknownIds = [
		'my-custom-model',
		'gpt-6.3-astra-preview',
		'GPT-6.3-Astra',
		' gpt-6.3-astra',
		'gpt-6.3-astra ',
		'gpt-6.3',
		'gpt-6',
		'gpt-6-luna:latest',
		'constructor',
		'__proto__',
		'toString'
	];
	const out = getLocalPickerModels(unknownIds.map((id) => ({ id, name: `N-${id}` })));
	assert.equal(out.length, unknownIds.length);
	for (const item of out) {
		assert.deepEqual(item.strengths, [], `${item.id} 不应有档位`);
	}
});

// 4. 只来自传入列表：绝不补入快照中其它模型
test('只输出传入模型，绝不自行添加缺失的九个模型', () => {
	assert.deepEqual(getLocalPickerModels([]), []);
	assert.deepEqual(getLocalPickerModels(null), []);
	assert.deepEqual(getLocalPickerModels(undefined), []);
	assert.deepEqual(getLocalPickerModels({ length: 9 }), []);
	const out = getLocalPickerModels([{ id: 'gpt-5.6-luna', name: 'ChatGPT/GPT-5.6-Luna' }]);
	assert.equal(out.length, 1);
	assert.equal(out[0].id, 'gpt-5.6-luna');
	assert.equal(out[0].strengths.length, 5);
});

// 5. 隐藏/无权项过滤 + 无效/重复项处理
test('隐藏与无权项过滤，保留只读共享模型，去重与无效 id 跳过', () => {
	const out = getLocalPickerModels([
		{ id: 'gpt-6-luna', name: 'Luna' },
		{ id: 'hidden-model', name: 'Hidden', info: { meta: { hidden: true } } },
		{ id: 'gpt-6-sol', name: 'Sol hidden', info: { meta: { hidden: true } } },
		{ id: 'gpt-6-astra', name: 'Astra visible', info: { meta: { hidden: false } } },
		{ id: 'no-read', name: 'No read', read_access: false },
		{ id: 'not-accessible', name: 'Not accessible', accessible: false },
		{ id: 'not-accessible-2', name: 'Not accessible 2', is_accessible: false },
		{ id: 'not-allowed', name: 'Not allowed', allowed: false },
		{ id: 'shared-readonly', name: 'Shared readonly', write_access: false },
		{ id: 'gpt-6-luna', name: 'Duplicate' },
		{ id: '', name: 'Empty id' },
		{ id: '   ', name: 'Blank id' },
		{ id: 123, name: 'Numeric id' },
		null,
		'not-an-object',
		{}
	]);
	assert.deepEqual(
		out.map((m) => m.id),
		['gpt-6-luna', 'gpt-6-astra', 'shared-readonly']
	);
	assert.equal(out[0].name, 'Luna');
	assert.equal(out[2].strengths.length, 0);
});

// 6. name 回退与输入不可变
test('name 缺失/空白回退 id，且不修改传入数组与对象', () => {
	const input = [{ id: 'gpt-6-luna' }, { id: 'unknown-x', name: '   ' }, { id: 'gpt-6-sol', name: '  Sol  ' }];
	const snapshot = JSON.stringify(input);
	const out = getLocalPickerModels(input);
	assert.equal(JSON.stringify(input), snapshot, '输入不应被修改');
	assert.deepEqual(out.map((m) => m.name), ['gpt-6-luna', 'unknown-x', 'Sol']);
	assert.notEqual(out, input);
	const outAgain = getLocalPickerModels(input);
	assert.notEqual(out[0].strengths, outAgain[0].strengths, '每次调用应生成新的 strengths 数组');
});

// 7. 纯函数/无网络无存储：源码不含发送或存储调用，且沙箱无 fetch 也能运行
test('源码无请求/存储/DOM 调用，沙箱无 fetch 正常运行', () => {
	const forbidden = [
		/\bfetch\s*\(/,
		/XMLHttpRequest/,
		/localStorage/,
		/sessionStorage/,
		/document\./,
		/window\./,
		/console\./,
		/import\s*\(/,
		/require\s*\(/
	];
	for (const re of forbidden) {
		assert.equal(re.test(source), false, `源码不应匹配 ${re}`);
	}
	const ts2 = ts;
	const out = ts2.transpileModule(source, {
		compilerOptions: { module: ts2.ModuleKind.CommonJS, target: ts2.ScriptTarget.ES2020 }
	});
	const mod = { exports: {} };
	new Function('module', 'exports', out.outputText)(mod, mod.exports);
	const res = mod.exports.getLocalPickerModels([{ id: 'gpt-6.3-astra', name: 'A' }]);
	assert.equal(res[0].strengths.length, 7);
});

// 8. 严格类型检查（单文件，不跑 build）
test('单文件严格类型检查无诊断', () => {
	const program = ts.createProgram([MODULE_PATH], {
		strict: true,
		noEmit: true,
		target: ts.ScriptTarget.ES2020,
		module: ts.ModuleKind.ESNext,
		moduleResolution: ts.ModuleResolutionKind.Bundler,
		skipLibCheck: true
	});
	const diags = ts.getPreEmitDiagnostics(program).filter((d) => d.file?.fileName === MODULE_PATH);
	assert.deepEqual(
		diags.map((d) => `${d.code}: ${ts.flattenDiagnosticMessageText(d.messageText, '\n')}`),
		[]
	);
});

for (const line of results) console.log(line);
console.log(`ALL_PASS (${results.length} checks)`);