import type { EngineInterface, Register } from 'claude-code'

// The compacter writes its kept messages after the hooks return; the repair waits for that.
const AFTER_COMPACT_MS = 3_000
// The engine swaps a conversation only between turns; the retry waits for the failed one to end.
const AFTER_TURN_MS = 500
const DUPLICATE_IDS_ERROR = '`server_tool_use` ids must be unique'

const TAIL = 'import sys; f = open(sys.argv[1], "rb"); f.seek(max(0, f.seek(0, 2) - 16384)); sys.stdout.buffer.write(f.read())'

type Repaired = { changed: boolean }

/** On Windows `python3` is the Microsoft Store stub; a drive letter marks Windows. */
async function python($: EngineInterface): Promise<string> {
  const { CLAUDE_PLUGIN_ROOT } = await $.process.hookEnv()
  return /^[A-Za-z]:/.test(CLAUDE_PLUGIN_ROOT ?? '') ? 'python' : 'python3'
}

/** Runs scripts/jev-repair.py in place on the main transcript; a no-op on a healthy one. */
async function repair($: EngineInterface, why: string, timeoutMs = 30_000): Promise<Repaired | undefined> {
  const { transcriptPath } = await $.session.info()
  if (!transcriptPath) return undefined
  const { CLAUDE_PLUGIN_ROOT } = await $.process.hookEnv()
  const script = `${CLAUDE_PLUGIN_ROOT}/scripts/jev-repair.py`
  const run = await $.process.run([await python($), '-I', script, '--in-place', transcriptPath], { timeoutMs })
  if (run.exitCode !== 0) {
    $.ui.log(`jev-transcript-guard: repair after ${why} failed: ${run.stderr.trim()}`)
    return undefined
  }
  const counts = JSON.parse(run.stdout) as Repaired
  if (counts.changed) $.ui.log(`jev-transcript-guard: repaired the transcript after ${why}: ${run.stdout.trim()}`)
  return counts
}

/** Whether the transcript's last lines hold the duplicate-id API error. */
async function endedOnDuplicateIds($: EngineInterface): Promise<boolean> {
  const { transcriptPath } = await $.session.info()
  if (!transcriptPath) return false
  const tail = await $.process.run([await python($), '-I', '-c', TAIL, transcriptPath])
  return tail.stdout.includes(DUPLICATE_IDS_ERROR)
}

/**
 * Reloads the conversation from the repaired file and sends the failed prompt again.
 * Claude Code allows the reload only in an interactive terminal; elsewhere the next
 * resume reads the repaired file, so the person's next message goes through.
 */
async function reloadAndResend($: EngineInterface, text: string): Promise<boolean> {
  await $.clock.sleep(AFTER_TURN_MS)
  try {
    const loaded = await $.session.load({ id: await $.session.id() })
    if ('skip' in loaded && loaded.skip) throw new Error(loaded.skip)
  } catch (error) {
    $.ui.log(`jev-transcript-guard: reload refused (${String(error)}); the next message reads the repaired transcript`)
    $.ui.toast('jev-transcript-guard: transcript repaired. Send any message to retry.')
    return false
  }
  $.ui.toast('jev-transcript-guard: transcript repaired; sending your last message again.')
  await $.prompt.submit({ text, asUser: true })
  return true
}

export const register: Register = (on) => {
  // The main loop's prompt per turn, and the prompt last sent again, so a retry runs once.
  const prompts = new Map<string, string>()
  let resent: string | undefined

  on('turn.start', ($, e, next) => {
    if (e.agentId === undefined) prompts.set(e.turnId, e.text)
    return next(e)
  })

  on('session.compact', async ($, e, next) => {
    const result = await next(e)
    if (e.agentId === undefined && e.trigger !== 'precompute' && !('skip' in result && result.skip)) {
      $.session.waitUntil(
        $.clock.sleep(AFTER_COMPACT_MS).then(() => repair($, 'compaction')),
        { label: 'jev-transcript-guard repair' },
      )
    }
    return result
  })

  on('turn.complete', async ($, e, next) => {
    const result = await next(e)
    if (e.agentId !== undefined) return result
    const text = prompts.get(e.turnId)
    prompts.delete(e.turnId)
    if (e.reason !== 'error') {
      if (e.reason === 'answer') resent = undefined
      return result
    }
    await repair($, 'an API error')
    if (text && text !== resent && (await endedOnDuplicateIds($))) {
      resent = text
      void reloadAndResend($, text).catch((error) => $.ui.log(`jev-transcript-guard: resend failed: ${String(error)}`))
    }
    return result
  })

  on('session.end', async ($, e, next) => {
    if (e.reason !== 'unload') {
      const timeoutMs = Math.min(10_000, next.budget.remainingMs - 500)
      if (timeoutMs > 1_000) await repair($, 'session end', timeoutMs).catch(() => undefined)
    }
    return next(e)
  })
}
