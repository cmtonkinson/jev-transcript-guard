import type { On } from 'claude-code';
import { expect, test } from 'claude-code/testing';
import type { Engine } from 'claude-code/testing';

/** The programs started when a turn ends on an API error, with the plugin installed at `root`. */
async function programs($: Engine, on: On, root: string): Promise<string[]> {
  const started: string[] = [];
  on('session.info', () => ({ value: { transcriptPath: '/t.jsonl' } }) as never);
  on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_ROOT: root } }) as never);
  on('ui.log', () => ({ value: undefined }));
  on('turn.start', (_$, e) => ({ turnId: e.turnId }));
  on('turn.complete', (_$, e) => ({ text: e.answer }));
  on('process.run', (_$, e) => {
    started.push(e.argv[0] ?? '');
    return { value: { exitCode: 0, stdout: '{"changed":false}', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } };
  });
  await $.turn.start({ turnId: 't1', text: 'hi' } as never);
  await $.turn.complete({ turnId: 't1', answer: '', durationMs: 1, isAborted: false, reason: 'error' } as never);
  return started;
}

test('runs python on Windows, where python3 is a stub and tail is missing', async ($, on) => {
  expect(await programs($, on, 'D:\\plugins\\guard')).toEqual(['python', 'python']);
});

test('runs python3 elsewhere', async ($, on) => {
  expect(await programs($, on, '/plugins/guard')).toEqual(['python3', 'python3']);
});
