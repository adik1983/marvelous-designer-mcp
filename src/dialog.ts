// Which answer to an open MD dialog may be given. Pure decision logic: the Swift helper only reads
// dialogs and presses what this module allowed, after re-checking the fingerprint at press time.
import { z } from 'zod/v4';
import { MdError } from './config.js';

const fingerprintSchema = z.string().regex(/^[a-f0-9]{64}$/);
const dialogSchema = z.object({
  fingerprint: fingerprintSchema, title: z.string(), role: z.string(), subrole: z.string(), modal: z.boolean(),
  texts: z.array(z.string()), buttons: z.array(z.object({ title: z.string(), enabled: z.boolean() })), secure_text_field: z.boolean(),
  cancel_button: z.string().nullable().optional(), default_button: z.string().nullable().optional(),
});
export const dialogAnswerSchema = z.object({
  fingerprint: fingerprintSchema, action: z.enum(['escape', 'button']).default('escape'),
  button: z.string().min(1).max(200).optional(), confirm: z.boolean().default(false),
}).strict();
// Dialogs as reported by md-helper >= 0.3.0; undefined for an older helper without fingerprints.
export function parseDialogs(value: unknown): Dialog[] | undefined {
  const parsed = z.array(dialogSchema).safeParse(value);
  return parsed.success ? parsed.data : undefined;
}

export type DialogButton = { title: string; enabled: boolean };
export type Dialog = {
  fingerprint: string; title: string; role: string; subrole: string; modal: boolean;
  texts: string[]; buttons: DialogButton[]; secure_text_field: boolean;
  cancel_button?: string | null; default_button?: string | null;
};
export type DialogAnswerRequest = { fingerprint: string; action: 'escape' | 'button'; button?: string; confirm: boolean };
export type ButtonClass = { title: string; enabled: boolean; needs_confirm: boolean; destructive_hint: boolean; reason: string };
export type EscapeClass = { target: string; needs_confirm: boolean; destructive_hint: boolean; reason: string };
export type DialogDecision = { dialog: Dialog; mode: 'escape' | 'button'; button?: string; classification: ButtonClass | EscapeClass };

// MD's dialogs do not mark irreversible buttons, so only answers that abandon the dialog's action are
// safe by default: a button titled Cancel, and the sole OK/Close of a notice. Every other answer needs
// confirm=true; these patterns only flag likely data loss.
const DESTRUCTIVE_TITLE = /(don['’]?t\s*save|delete|overwrite|replace|discard|remove|revert|erase|clear|reset|quit|exit|force|without\s+saving|lose)/i;
const LOSS_TEXT = /(unsaved|not\s+been\s+saved|will\s+be\s+lost|\blose\b|\blost\b|overwrit|replac|delet|discard|remov|cannot\s+be\s+undone|irreversib|permanent)/i;
const CANCEL = /^cancel$/i;
const ACKNOWLEDGE = /^(ok|close)$/i;

export function classifyButton(dialog: Dialog, button: DialogButton): ButtonClass {
  const text = [dialog.title, ...dialog.texts].join('\n');
  const base = { title: button.title, enabled: button.enabled };
  if (CANCEL.test(button.title))
    return { ...base, needs_confirm: false, destructive_hint: false, reason: "cancels the dialog's action" };
  const loss = LOSS_TEXT.test(text);
  if (dialog.buttons.length === 1 && ACKNOWLEDGE.test(button.title) && !loss)
    return { ...base, needs_confirm: false, destructive_hint: false, reason: 'only button of an informational dialog' };
  const destructive = DESTRUCTIVE_TITLE.test(button.title) || loss;
  return { ...base, needs_confirm: true, destructive_hint: destructive,
    reason: destructive ? 'answer may discard or overwrite data (button title or dialog text)' : 'answer carries out the dialog action; its effect cannot be proven harmless' };
}

// What "escape" presses, in the helper's order: the dialog's AX cancel button, else a button titled Cancel,
// else the Escape key. Qt routes Escape to the escape button, which is "No" on a Yes/No question, so
// escape is only safe when it lands on Cancel or on a notice.
export function classifyEscape(dialog: Dialog): EscapeClass {
  const target = dialog.cancel_button ?? dialog.buttons.find(button => CANCEL.test(button.title))?.title;
  if (target !== undefined) {
    const button = dialog.buttons.find(b => b.title === target) ?? { title: target, enabled: true };
    const { needs_confirm, destructive_hint, reason } = classifyButton(dialog, button);
    return { target: `button:${target}`, needs_confirm, destructive_hint, reason };
  }
  const notice = !dialog.buttons.length || (dialog.buttons.length === 1 && ACKNOWLEDGE.test(dialog.buttons[0].title));
  const loss = LOSS_TEXT.test([dialog.title, ...dialog.texts].join('\n'));
  if (notice && !loss) return { target: 'escape_key', needs_confirm: false, destructive_hint: false, reason: 'Escape closes a notice' };
  return { target: 'escape_key', needs_confirm: true, destructive_hint: loss, reason: 'the dialog has no Cancel; Escape triggers its escape button (on a Yes/No question: No)' };
}

export function annotateDialog(dialog: Dialog) {
  return { ...dialog, answers: { escape: classifyEscape(dialog), buttons: dialog.buttons.map(button => classifyButton(dialog, button)) } };
}

export function decideDialogAnswer(dialogs: Dialog[], request: DialogAnswerRequest): DialogDecision {
  const matches = dialogs.filter(dialog => dialog.fingerprint === request.fingerprint);
  if (!matches.length) throw new MdError('DIALOG_CHANGED', 'No open MD dialog has this fingerprint (closed or changed since inspection); call md_ui_inspect and pass the current fingerprint', false, { open_dialogs: dialogs.map(d => ({ title: d.title, fingerprint: d.fingerprint })) });
  if (matches.length > 1) throw new MdError('DIALOG_AMBIGUOUS', 'Several open MD dialogs share this fingerprint; nothing was pressed', false);
  const dialog = matches[0];
  if (dialog.secure_text_field) throw new MdError('DIALOG_NOT_ALLOWED', 'The dialog has a secure (password) field; it is never answered automatically. Answer it in MD.', false, { title: dialog.title });
  if (request.action === 'escape') {
    if (request.button !== undefined) throw new MdError('INVALID_ARGUMENT', 'action "escape" takes no button', false);
    const classification = classifyEscape(dialog);
    if (classification.needs_confirm && !request.confirm) throw new MdError('CONFIRMATION_REQUIRED', `Escape would press ${classification.target}: ${classification.reason}; repeat with confirm=true only if that is intended`, false, { classification, title: dialog.title, texts: dialog.texts.slice(0, 5) });
    return { dialog, mode: 'escape', classification };
  }
  if (!request.button) throw new MdError('INVALID_ARGUMENT', 'action "button" needs the exact button title from md_ui_inspect', false);
  const hits = dialog.buttons.filter(button => button.title === request.button);
  if (hits.length !== 1) throw new MdError(hits.length ? 'BUTTON_AMBIGUOUS' : 'BUTTON_NOT_FOUND', `The dialog has ${hits.length} buttons titled exactly "${request.button}"`, false, { buttons: dialog.buttons.map(b => b.title) });
  if (!hits[0].enabled) throw new MdError('BUTTON_DISABLED', `The button "${request.button}" is disabled`, false);
  const classification = classifyButton(dialog, hits[0]);
  if (classification.needs_confirm && !request.confirm) throw new MdError('CONFIRMATION_REQUIRED', `Pressing "${request.button}" ${classification.reason}; repeat with confirm=true only if that is intended, or use action "escape"`, false, { classification, title: dialog.title, texts: dialog.texts.slice(0, 5) });
  return { dialog, mode: 'button', button: request.button, classification };
}
