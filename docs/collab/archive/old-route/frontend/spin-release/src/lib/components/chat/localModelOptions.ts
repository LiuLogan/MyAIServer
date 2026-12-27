/*!
 * localModelOptions — 本机模型选择器的纯数据映射
 *
 * 只做一件事：把原生模型列表（$models）转成 LocalModelPicker 需要的
 * `{ id, name, strengths: [{ id, label }] }[]` 结构。
 *
 * - 不发起任何请求，不读写存储，不访问 DOM，无副作用；
 * - 只输出传入列表里实际存在的模型，绝不补入静态能力表中的其他模型；
 * - 档位能力只来自已证实的本机快照（probe-real/models.json 的 id /
 *   reasoning_levels / default_reasoning_level，已与 acceptance 的
 *   b-real-a-models.json 逐项核对一致）；未收录的模型照常展示但 strengths 为空；
 * - 档位 id 保持英文原值（low/medium/...），作为 params.reasoning_effort
 *   透传给宿主；label 仅用于中文展示。本文件不包含任何发送逻辑。
 */

export type LocalPickerStrength = {
	id: string;
	label: string;
};

export type LocalPickerModel = {
	id: string;
	name: string;
	strengths: LocalPickerStrength[];
};

type LocalModelCapability = {
	/** 来自快照的 reasoning_levels（仅此字段）。 */
	levels: readonly string[];
	/** 来自快照的 default_reasoning_level（仅此字段），用于把默认档排在第一位。 */
	defaultLevel: string;
};

/** 档位中文展示名；id 与透传值始终用英文原值。 */
const EFFORT_LABELS: ReadonlyMap<string, string> = new Map([
	['low', '轻度'],
	['medium', '标准'],
	['high', '深入'],
	['xhigh', '深度'],
	['max', '极致'],
	['ultra', '超强'],
	['persistent', '持续']
]);

/**
 * 九个精确模型 id 的静态能力表（仅取快照的 id / reasoning_levels /
 * default_reasoning_level 三项）。
 *
 * ultra / persistent 已由两处公开档位快照交叉确认，且 vendor 连接器按目录
 * reasoning_efforts 原样接受目录中列出的档位，故保留并映射为「超强」「持续」。
 * 使用 Map 做精确键匹配，避免原型链键（如 constructor）误命中。
 */
const LOCAL_MODEL_CAPABILITIES: ReadonlyMap<string, LocalModelCapability> = new Map([
	[
		'gpt-6.3-astra',
		{
			levels: ['low', 'medium', 'high', 'xhigh', 'max', 'ultra', 'persistent'],
			defaultLevel: 'low'
		}
	],
	[
		'gpt-6.2-astra',
		{ levels: ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'], defaultLevel: 'low' }
	],
	[
		'gpt-6.2-sol',
		{ levels: ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'], defaultLevel: 'low' }
	],
	[
		'gpt-6.1-terra',
		{ levels: ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'], defaultLevel: 'low' }
	],
	[
		'gpt-6.1-sol',
		{ levels: ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'], defaultLevel: 'low' }
	],
	[
		'gpt-6-astra',
		{ levels: ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'], defaultLevel: 'low' }
	],
	[
		'gpt-6-sol',
		{ levels: ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'], defaultLevel: 'low' }
	],
	['gpt-6-luna', { levels: ['low', 'medium', 'high', 'xhigh', 'max'], defaultLevel: 'low' }],
	['gpt-5.6-luna', { levels: ['low', 'medium', 'high', 'xhigh', 'max'], defaultLevel: 'low' }]
]);

/** 把已确认的档位列表转成带中文标签的 strengths；默认档位排第一，其余保持快照顺序。 */
function buildStrengths(capability: LocalModelCapability): LocalPickerStrength[] {
	const ordered: string[] = [];
	const seen = new Set<string>();

	if (capability.levels.includes(capability.defaultLevel)) {
		ordered.push(capability.defaultLevel);
		seen.add(capability.defaultLevel);
	}

	for (const level of capability.levels) {
		if (seen.has(level)) continue;
		seen.add(level);
		ordered.push(level);
	}

	return ordered.map((level) => ({
		id: level,
		label: EFFORT_LABELS.get(level) ?? level
	}));
}

/**
 * 原生 ModelSelector 普通单模型模式（includeHidden = false）下的可见性：
 * - info.meta.hidden 为真的条目被过滤；
 * - 访问控制在原生 /api/models 已按当前用户过滤（无权模型不会进入 $models），
 *   本函数只消费传入列表，绝不补入能力表里的其他模型；若条目显式带有
 *   无权/不可访问标记，同样不展示。
 */
function isVisibleModel(model: any): boolean {
	if (model?.info?.meta?.hidden) return false;

	if (
		model?.read_access === false ||
		model?.accessible === false ||
		model?.is_accessible === false ||
		model?.allowed === false
	) {
		return false;
	}

	return true;
}

/**
 * 把原生模型列表映射为 LocalModelPicker 的模型选项。
 *
 * @param models 传入的 $models（可为任意值；非数组返回空数组）
 * @returns 仅来自传入列表的可见模型；已收录模型带中文档位，未知模型 strengths 为 []
 */
export function getLocalPickerModels(models: any[]): LocalPickerModel[] {
	if (!Array.isArray(models)) return [];

	const result: LocalPickerModel[] = [];
	const seenIds = new Set<string>();

	for (const model of models) {
		if (!model || typeof model !== 'object') continue;

		const rawId = model.id;
		if (typeof rawId !== 'string' || !rawId.trim() || seenIds.has(rawId)) continue;
		if (!isVisibleModel(model)) continue;

		seenIds.add(rawId);

		const rawName = model.name;
		const name = typeof rawName === 'string' && rawName.trim() ? rawName.trim() : rawId;

		const capability = LOCAL_MODEL_CAPABILITIES.get(rawId);
		const strengths = capability ? buildStrengths(capability) : [];

		result.push({ id: rawId, name, strengths });
	}

	return result;
}