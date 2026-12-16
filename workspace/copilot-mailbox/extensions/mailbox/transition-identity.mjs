import { link, open, unlink } from 'node:fs/promises';
import { isAbsolute } from 'node:path';

export async function publishTransitionIdentity(sessionId, env = process.env) {
  const { HARNESS_MAILBOX_TRANSITION_PROOF: proof, HARNESS_MAILBOX_TRANSITION_PID: panePid,
    HARNESS_MAILBOX_CWD: cwd } = env;
  if (!proof) return;
  if (!isAbsolute(proof) || !/^[1-9][0-9]*$/.test(panePid)
      || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(sessionId)) {
    throw new Error();
  }
  const temporary = `${proof}.${process.pid}.tmp`;
  const file = await open(temporary, 'wx', 0o600);
  try {
    try {
      await file.writeFile(JSON.stringify({ cwd, pane_pid: panePid, session_id: sessionId }));
      await file.sync();
    } finally {
      await file.close();
    }
    await link(temporary, proof);
  } finally {
    await unlink(temporary);
  }
}
