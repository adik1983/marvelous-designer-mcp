// LLM-friendly tool schemas. Some MCP clients (verified: Claude) drop `const`, typeless
// `enum`, `pattern`, `minLength/maxLength` and `allOf/if/then`; Codex keeps only a small
// JSON Schema subset and defaults typeless nodes to strings. The advertised schema
// therefore always carries an explicit `type`, turns `const` into a one-value `enum` with
// a default, repeats every constraint in plain words in `description`, and makes required
// const-only fields optional (the server injects them). The strict catalog schema remains
// authoritative in the broker and dispatcher.
type Schema = Record<string, unknown>;
const isObject = (value: unknown): value is Schema => !!value && typeof value === 'object' && !Array.isArray(value);
const show = (value: unknown) => JSON.stringify(value);

export function jsonType(value: unknown) {
  if (value === null) return 'null';
  if (Array.isArray(value)) return 'array';
  if (typeof value === 'number') return Number.isInteger(value) ? 'integer' : 'number';
  return typeof value;
}
function inferType(values: unknown[]) {
  const types = [...new Set(values.map(jsonType))];
  if (types.length === 1) return types[0];
  if (types.every(type => type === 'integer' || type === 'number')) return 'number';
  return types;
}
function range(min: unknown, max: unknown, unit: string) {
  if (typeof min === 'number' && typeof max === 'number') return min === max ? `exactly ${min} ${unit}` : `${min} to ${max} ${unit}`;
  if (typeof min === 'number') return `at least ${min} ${unit}`;
  if (typeof max === 'number') return `at most ${max} ${unit}`;
  return undefined;
}
function sentence(text: string) { return /[.!?]$/.test(text) ? text : `${text}.`; }
// A property whose only valid value is fixed: `const`, or an `enum` with one value.
export function fixedValue(schema: unknown): { value: unknown } | undefined {
  if (!isObject(schema)) return undefined;
  if ('const' in schema) return { value: schema.const };
  if (Array.isArray(schema.enum) && schema.enum.length === 1) return { value: schema.enum[0] };
  return undefined;
}

function condition(schema: Schema) {
  const props = isObject(schema.properties) ? schema.properties : {};
  const required = Array.isArray(schema.required) ? schema.required as string[] : [];
  const parts: string[] = [];
  for (const key of new Set([...required, ...Object.keys(props)])) {
    const prop = isObject(props[key]) ? props[key] as Schema : {};
    const given = required.includes(key) ? '' : ' (when given)';
    if ('const' in prop) parts.push(`${key}${given} is ${show(prop.const)}`);
    else if (Array.isArray(prop.enum)) parts.push(`${key}${given} is one of ${prop.enum.map(show).join(', ')}`);
    else if (required.includes(key)) parts.push(`${key} is given`);
  }
  return parts.join(' and ');
}
function requirement(schema: Schema) {
  const props = isObject(schema.properties) ? schema.properties : {};
  const required = Array.isArray(schema.required) ? schema.required as string[] : [];
  const parts: string[] = [];
  for (const key of new Set([...required, ...Object.keys(props)])) {
    const prop = isObject(props[key]) ? props[key] as Schema : {};
    if ('const' in prop) parts.push(`${key} must be ${show(prop.const)}`);
    else if (Array.isArray(prop.enum)) parts.push(`${key} must be one of ${prop.enum.map(show).join(', ')}`);
    else if (required.includes(key)) parts.push(`${key} must be given`);
  }
  return parts.join(' and ');
}
function ruleText(rule: Schema) {
  const when = isObject(rule.if) ? condition(rule.if) : '';
  const then = isObject(rule.then) ? requirement(rule.then) : '';
  const otherwise = isObject(rule.else) ? requirement(rule.else) : '';
  if (!when || (!then && !otherwise)) return undefined;
  return `Rule: if ${when}, then ${then || 'no extra requirement'}${otherwise ? `; otherwise ${otherwise}` : ''}.`;
}
function ruleKeys(rule: Schema) {
  const keys = new Set<string>();
  for (const part of [rule.if, rule.then, rule.else]) {
    if (!isObject(part)) continue;
    for (const key of Object.keys(isObject(part.properties) ? part.properties : {})) keys.add(key);
    for (const key of Array.isArray(part.required) ? part.required as string[] : []) keys.add(key);
  }
  return keys;
}

export type AdvertiseOptions = { keepRequired?: string[] };

// Returns a new schema; the input is never modified.
export function advertiseSchema(input: Schema, options: AdvertiseOptions = {}, depth = 0): Schema {
  const schema: Schema = { ...input };
  const notes: string[] = [];
  let relaxedConst = false;
  if ('const' in schema) {
    const value = schema.const; delete schema.const;
    schema.type ??= jsonType(value); schema.enum = [value]; schema.default = value;
    relaxedConst = true;
    notes.push(`Fixed value ${show(value)}`);
  } else if (Array.isArray(schema.enum)) {
    schema.type ??= inferType(schema.enum);
    const described = typeof schema.description === 'string' ? schema.description : '';
    // Catalog descriptions often list the values already ("Allowed: a, b."); do not repeat them.
    if (!(/allowed/i.test(described) && schema.enum.every(value => described.includes(String(value))))) notes.push(`Allowed values: ${schema.enum.map(show).join(', ')}`);
  }
  if (schema.type === undefined) {
    if (isObject(schema.properties) || Array.isArray(schema.required) || 'additionalProperties' in schema || Array.isArray(schema.anyOf) || Array.isArray(schema.oneOf)) schema.type = 'object';
    else if ('items' in schema) schema.type = 'array';
    else if ('minimum' in schema || 'maximum' in schema) schema.type = 'number';
    else if ('pattern' in schema || 'minLength' in schema || 'maxLength' in schema) schema.type = 'string';
  }
  if (typeof schema.pattern === 'string') notes.push(`Must match the regular expression ${schema.pattern}`);
  const length = range(schema.minLength, schema.maxLength, 'characters'); if (length) notes.push(`Length: ${length}`);
  const numeric = range(schema.minimum ?? schema.exclusiveMinimum, schema.maximum ?? schema.exclusiveMaximum, '');
  if (numeric) notes.push(`Range: ${numeric.trim()}${'exclusiveMinimum' in schema || 'exclusiveMaximum' in schema ? ' (exclusive bounds)' : ''}`);
  if (schema.type === 'integer') notes.push('Whole number');
  const items = range(schema.minItems, schema.maxItems, 'items'); if (items) notes.push(`List of ${items}`);
  if ('default' in schema && !relaxedConst) notes.push(`Default: ${show(schema.default)}`);

  if (isObject(schema.properties)) {
    const original = schema.properties as Record<string, Schema>;
    const properties: Record<string, Schema> = {};
    for (const [key, value] of Object.entries(original)) properties[key] = isObject(value) ? advertiseSchema(value, {}, depth + 1) : value as Schema;
    if (Array.isArray(schema.required)) {
      const keep = depth === 0 ? options.keepRequired ?? [] : [];
      const relaxed = (schema.required as string[]).filter(key => fixedValue(original[key]) && !keep.includes(key));
      schema.required = (schema.required as string[]).filter(key => !relaxed.includes(key));
      for (const key of relaxed) properties[key] = { default: fixedValue(original[key])!.value, ...properties[key], description: `${properties[key].description ?? ''} Optional: the server fills in this fixed value when omitted.`.trim() };
    }
    if (Array.isArray(schema.allOf) && (schema.allOf as unknown[]).every(rule => isObject(rule) && 'if' in rule && Object.keys(rule).every(key => ['if', 'then', 'else'].includes(key)))) {
      for (const rule of schema.allOf as Schema[]) {
        const text = ruleText(rule);
        if (!text) continue;
        notes.push(text);
        for (const key of ruleKeys(rule)) if (properties[key]) properties[key] = { ...properties[key], description: `${properties[key].description ?? ''} ${text}`.trim() };
      }
      delete schema.allOf;
    }
    schema.properties = properties;
  }
  if (isObject(schema.items)) schema.items = advertiseSchema(schema.items, {}, depth + 1);
  for (const key of ['anyOf', 'oneOf', 'allOf'] as const) {
    if (!Array.isArray(schema[key])) continue;
    const branches = schema[key] as unknown[];
    // Fixed, required fields present in every branch (e.g. `kind`) discriminate the branches:
    // they must stay required or the server could not tell which constants to inject.
    const first = branches.find(isObject);
    const discriminators = first && isObject(first.properties) ? Object.keys(first.properties).filter(name => branches.every(branch => isObject(branch) && isObject(branch.properties) && fixedValue(branch.properties[name]) && Array.isArray(branch.required) && (branch.required as string[]).includes(name))) : [];
    const branchOptions = { keepRequired: [...(depth === 0 ? options.keepRequired ?? [] : []), ...discriminators] };
    schema[key] = branches.map(branch => isObject(branch) ? advertiseSchema(branch, branchOptions, 0) : branch);
  }
  if (isObject(schema.additionalProperties)) schema.additionalProperties = advertiseSchema(schema.additionalProperties, {}, depth + 1);
  if (notes.length) schema.description = [typeof schema.description === 'string' ? sentence(schema.description) : '', ...notes.map(sentence)].filter(Boolean).join(' ');
  return schema;
}

// Fills required const-only fields (dropped from the advertised schema) from the strict
// schema. Values that are present are never changed, so validation stays strict.
export function injectConstants<T>(strict: unknown, value: T): T {
  if (!isObject(strict)) return value;
  if (Array.isArray(strict.anyOf) || Array.isArray(strict.oneOf)) {
    const branches = (strict.anyOf ?? strict.oneOf) as unknown[];
    const kind = isObject(value) ? value.kind : undefined;
    const matches = branches.filter(branch => isObject(branch) && isObject(branch.properties) && fixedValue(branch.properties.kind)?.value === kind);
    return matches.length === 1 ? injectConstants(matches[0], value) : value;
  }
  if (Array.isArray(value)) return (isObject(strict.items) ? value.map(item => injectConstants(strict.items, item)) : value) as T;
  if (!isObject(value) || !isObject(strict.properties)) return value;
  const properties = strict.properties as Record<string, unknown>;
  const required = Array.isArray(strict.required) ? strict.required as string[] : [];
  const out: Schema = { ...value };
  for (const [key, prop] of Object.entries(properties)) {
    if (key in out) out[key] = injectConstants(prop, out[key]);
    else if (required.includes(key) && fixedValue(prop)) out[key] = structuredClone(fixedValue(prop)!.value);
  }
  return out as T;
}
