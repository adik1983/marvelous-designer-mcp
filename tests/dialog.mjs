import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, rm, readFile } from 'node:fs/promises';
import path from 'node:path';
import { loadConfig } from '../dist/config.js';
import { Catalog } from '../dist/catalog.js';
import { Bridge, atomicJSON } from '../dist/bridge.js';
import { Broker } from '../dist/broker.js';
import { classifyButton, decideDialogAnswer, parseDialogs } from '../dist/dialog.js';

// Dialog shapes as md-helper 0.3.0 reports them. The live "Open File" dialog of MD (2026-10-06) was
// AXWindow/AXDialog, modal; its texts and buttons here are illustrative, not a host recording.
const fp = digit => digit.repeat(64);
const dialog = (overrides = {}) => ({ fingerprint: fp('a'), title: 'Open File', role: 'AXWindow', subrole: 'AXDialog', modal: true,
  texts: ['Look in:'], buttons: [{ title: 'Open', enabled: true }, { title: 'Cancel', enabled: true }], secure_text_field: false,
  cancel_button: 'Cancel', default_button: 'Open', ...overrides });
const save = dialog({ fingerprint: fp('b'), title: 'Marvelous Designer', texts: ['Do you want to save the changes? Unsaved changes will be lost.'],
  buttons: [{ title: 'Save', enabled: true }, { title: "Don't Save", enabled: true }, { title: 'Cancel', enabled: true }], cancel_button: 'Cancel', default_button: 'Save' });
const info = dialog({ fingerprint: fp('c'), title: 'Notice', texts: ['Simulation finished.'], buttons: [{ title: 'OK', enabled: true }], cancel_button: null, default_button: 'OK' });

test('answers need the current fingerprint, an existing enabled button and confirm for anything but cancel', () => {
  assert.throws(() => decideDialogAnswer([dialog()], { fingerprint: fp('f'), action: 'escape', confirm: false }), { code: 'DIALOG_CHANGED' });
  assert.throws(() => decideDialogAnswer([dialog(), dialog()], { fingerprint: fp('a'), action: 'escape', confirm: false }), { code: 'DIALOG_AMBIGUOUS' });
  assert.equal(decideDialogAnswer([dialog()], { fingerprint: fp('a'), action: 'escape', confirm: false }).mode, 'escape');
  assert.equal(decideDialogAnswer([dialog()], { fingerprint: fp('a'), action: 'button', button: 'Cancel', confirm: false }).button, 'Cancel');
  assert.throws(() => decideDialogAnswer([dialog()], { fingerprint: fp('a'), action: 'button', button: 'Open', confirm: false }), { code: 'CONFIRMATION_REQUIRED' });
  assert.equal(decideDialogAnswer([dialog()], { fingerprint: fp('a'), action: 'button', button: 'Open', confirm: true }).button, 'Open');
  assert.throws(() => decideDialogAnswer([dialog()], { fingerprint: fp('a'), action: 'button', button: 'open', confirm: true }), { code: 'BUTTON_NOT_FOUND' });
  assert.throws(() => decideDialogAnswer([dialog({ buttons: [{ title: 'Open', enabled: false }] })], { fingerprint: fp('a'), action: 'button', button: 'Open', confirm: true }), { code: 'BUTTON_DISABLED' });
  assert.throws(() => decideDialogAnswer([dialog({ secure_text_field: true })], { fingerprint: fp('a'), action: 'escape', confirm: false }), { code: 'DIALOG_NOT_ALLOWED' });
  assert.throws(() => decideDialogAnswer([dialog()], { fingerprint: fp('a'), action: 'button', confirm: false }), { code: 'INVALID_ARGUMENT' });
});

test('destructive answers are flagged and refused without confirm; a sole OK of a notice is safe', () => {
  const dontSave = classifyButton(save, save.buttons[1]);
  assert.equal(dontSave.needs_confirm, true); assert.equal(dontSave.destructive_hint, true);
  assert.equal(classifyButton(save, save.buttons[0]).destructive_hint, true); // "Save" answers a data-loss question
  assert.throws(() => decideDialogAnswer([save], { fingerprint: fp('b'), action: 'button', button: "Don't Save", confirm: false }), { code: 'CONFIRMATION_REQUIRED' });
  assert.equal(classifyButton(info, info.buttons[0]).needs_confirm, false);
  const overwrite = dialog({ fingerprint: fp('d'), texts: ['The file exists. Overwrite it?'], buttons: [{ title: 'OK', enabled: true }] });
  assert.equal(classifyButton(overwrite, overwrite.buttons[0]).needs_confirm, true);
  assert.equal(parseDialogs([{ role: 'AXWindow', subrole: 'AXDialog', title: 'Open File', modal: true }]), undefined); // helper 0.2.0 shape
});

test('escape is safe only when it lands on Cancel or closes a notice', () => {
  const question = dialog({ fingerprint: fp('9'), title: 'Marvelous Designer', texts: ['Save changes before closing?'],
    buttons: [{ title: 'Yes', enabled: true }, { title: 'No', enabled: true }], cancel_button: null, default_button: 'Yes' });
  assert.throws(() => decideDialogAnswer([question], { fingerprint: fp('9'), action: 'escape', confirm: false }), { code: 'CONFIRMATION_REQUIRED' });
  assert.throws(() => decideDialogAnswer([{ ...question, cancel_button: 'No' }], { fingerprint: fp('9'), action: 'escape', confirm: false }), { code: 'CONFIRMATION_REQUIRED' });
  assert.equal(decideDialogAnswer([question], { fingerprint: fp('9'), action: 'escape', confirm: true }).classification.target, 'escape_key');
  assert.equal(decideDialogAnswer([dialog({ cancel_button: null })], { fingerprint: fp('a'), action: 'escape', confirm: false }).classification.target, 'button:Cancel');
  assert.equal(decideDialogAnswer([info], { fingerprint: fp('c'), action: 'escape', confirm: false }).classification.target, 'escape_key');
});

async function fixture(t, runner) {
  const config = loadConfig();
  config.runtimeDir = await mkdtemp(path.join(config.workspace, 'rtest-'));
  config.socketPath = path.join(config.runtimeDir, 'broker.sock');
  config.timeoutMs = 1000; config.persistentAutostart = false;
  const bridge = new Bridge(config, runner?.(config));
  const broker = new Broker(config, await Catalog.load(config), bridge);
  t.after(async () => { await broker.close(); await rm(config.runtimeDir, { recursive: true, force: true }); });
  await broker.listen();
  return { broker, config, bridge };
}
const journal = async config => (await readFile(path.join(config.runtimeDir, 'ui-dialog-journal.jsonl'), 'utf8')).trim().split('\n').map(line => JSON.parse(line));

test('broker answers while the writer is blocked, journals every attempt and never presses a refused answer', async t => {
  let blockedEnvelope;
  const { broker, config, bridge } = await fixture(t, () => async envelope => { blockedEnvelope = envelope; });
  const open = [save];
  const pressed = [];
  bridge.helper = async (command, extra = []) => {
    if (command === 'inspect') return { status: 'observed', dialogs: open };
    if (command === 'dialog-answer') { pressed.push(extra); open.length = 0; return { status: 'answered', pressed: `button:${extra[2]}`, dialog_gone: true, remaining_dialogs: [] }; }
    throw new Error(`unexpected helper command ${command}`);
  };
  const unknown = await broker.apply({ operation_id: 'blocked-by-dialog', commands: [{ kind: 'state.get' }], timeout_ms: 1000 });
  assert.equal(unknown.status, 'unknown');
  const inspected = await broker.handle('ui.inspect', {});
  assert.equal(inspected.dialogs[0].answers.buttons[1].destructive_hint, true);
  assert.equal(inspected.writer.blocked_by, 'blocked-by-dialog');
  await assert.rejects(broker.handle('ui.dialog.answer', { fingerprint: fp('b'), action: 'button', button: "Don't Save" }), { code: 'CONFIRMATION_REQUIRED' });
  await assert.rejects(broker.handle('ui.dialog.answer', { fingerprint: fp('e'), action: 'button', button: 'Cancel' }), { code: 'DIALOG_CHANGED' });
  assert.deepEqual(pressed, []);
  const answered = await broker.handle('ui.dialog.answer', { fingerprint: fp('b'), action: 'button', button: 'Cancel' });
  assert.equal(answered.status, 'answered'); assert.equal(answered.dialog_gone, true);
  assert.equal(answered.writer.blocked_by, 'blocked-by-dialog');
  assert.deepEqual(pressed, [[fp('b'), 'button', 'Cancel']]);
  await assert.rejects(broker.handle('ui.dialog.answer', { fingerprint: fp('b') }), { code: 'DIALOG_CHANGED' }); // already gone: no second press
  assert.deepEqual((await journal(config)).map(entry => entry.event), ['refused', 'refused', 'pressing', 'answered', 'refused']);
  await atomicJSON(path.join(config.runtimeDir, 'outbox', 'blocked-by-dialog.json'), { schema_version: '1', operation_id: blockedEnvelope.operation_id, arguments_hash: blockedEnvelope.arguments_hash, status: 'succeeded', result: {}, after: { document_id: 'doc-test', observation_id: 'obs-test' }, verification: { level: 'verified', checks: ['mock-only'] } });
  await broker.reconcile();
});

test('escape is the default action and an outdated helper is reported, not guessed', async t => {
  const { broker, bridge } = await fixture(t);
  const calls = [];
  bridge.helper = async (command, extra = []) => {
    calls.push([command, ...extra]);
    if (command === 'inspect') return calls.length === 1 ? { status: 'observed', dialogs: [{ role: 'AXWindow', subrole: 'AXDialog', title: 'Open File', modal: true }] } : { status: 'observed', dialogs: [dialog()] };
    return { status: 'answered', pressed: 'cancel_button:Cancel', dialog_gone: true, remaining_dialogs: [] };
  };
  await assert.rejects(broker.handle('ui.dialog.answer', { fingerprint: fp('a') }), { code: 'HELPER_OUTDATED' });
  assert.equal((await broker.handle('ui.dialog.answer', { fingerprint: fp('a') })).pressed, 'cancel_button:Cancel');
  assert.deepEqual(calls.at(-1), ['dialog-answer', fp('a'), 'escape', '_']);
  await assert.rejects(broker.handle('ui.dialog.answer', { fingerprint: fp('a'), action: 'escape', extra: 1 }));
});
