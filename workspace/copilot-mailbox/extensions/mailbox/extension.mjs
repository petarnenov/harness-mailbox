import { realpath } from 'node:fs/promises';
import { publishTransitionIdentity } from './transition-identity.mjs';
import { joinSession } from '@github/copilot-sdk/extension';
import { createOfferPublisher, createRelay } from './transport.mjs';

try {
  const session = await joinSession({});
  const { HARNESS_MAILBOX_ROOT: root, HARNESS_MAILBOX_ROUTE: route,
    HARNESS_MAILBOX_CWD: cwd } = process.env;
  if (await realpath(process.cwd()) !== await realpath(cwd)) throw new Error();
  await publishTransitionIdentity(session.sessionId);
  const participant = { root, route, cwd, sessionId: session.sessionId };
  let idle = false;
  session.on?.('session.idle', () => { idle = true; });
  session.on?.('user.message', () => { idle = false; });
  session.on?.('assistant.turn_start', () => { idle = false; });
  const relay = await createRelay({ ...participant, idle: () => idle, send: async notification => {
    idle = false;
    return session.send(notification);
  } });
  const offer = route === 'orchestrator' ? undefined : createOfferPublisher(participant);
  await relay.run({ beforePoll: offer, warn: message => console.error(message) });
} catch {
  console.error('Copilot mailbox notifications could not start. Check the launcher and project registration.');
  process.exitCode = 1;
}
