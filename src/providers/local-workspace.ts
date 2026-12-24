import { spawn } from 'node:child_process';
import { constants, lstatSync, mkdirSync, realpathSync } from 'node:fs';
import { lstat, mkdir, open, rm } from 'node:fs/promises';
import { basename, dirname, isAbsolute, resolve, sep } from 'node:path';
import type { Workspace, WorkspaceSession } from '../ports/computer.ts';

const DEFAULT_SAFE_PATH = '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin';

export function buildWorkspacePath(extraPath?: string): string {
  const extras = (extraPath ?? '')
    .split(':')
    .map((entry) => entry.trim())
    .filter((entry) => entry.length > 0 && !entry.includes('\0') && isAbsolute(entry));
  return [...extras, DEFAULT_SAFE_PATH].join(':');
}

function safeIdentity(raw: string, fallback: string): string {
  const clean = raw.replace(/[^a-zA-Z0-9._-]/g, '_').slice(0, 80);
  return clean || fallback;
}

function isInsideOrEqual(candidate: string, base: string): boolean {
  return candidate === base || candidate.startsWith(base + sep);
}

function resolveContainedRead(base: string, rel: string): string {
  if (rel.includes('\0')) {
    throw new Error('Workspace path contains an invalid character.');
  }
  const realBase = realpathSync(base);
  const candidate = resolve(realBase, rel);
  if (!candidate.startsWith(realBase + sep)) {
    throw new Error('Workspace path escapes the thread workspace.');
  }
  const realTarget = realpathSync(candidate);
  if (!realTarget.startsWith(realBase + sep)) {
    throw new Error('Workspace path escapes the thread workspace.');
  }
  return realTarget;
}

function resolveContainedWrite(base: string, rel: string): string {
  if (rel.includes('\0')) {
    throw new Error('Workspace path contains an invalid character.');
  }
  const realBase = realpathSync(base);
  const candidate = resolve(realBase, rel);
  if (!candidate.startsWith(realBase + sep)) {
    throw new Error('Workspace path escapes the thread workspace.');
  }
  let ancestor = dirname(candidate);
  while (true) {
    try {
      const realAncestor = realpathSync(ancestor);
      if (!isInsideOrEqual(realAncestor, realBase)) {
        throw new Error('Workspace path escapes the thread workspace.');
      }
      break;
    } catch (err) {
      if ((err as NodeJS.ErrnoException)?.code !== 'ENOENT') throw err;
      const parent = dirname(ancestor);
      if (parent === ancestor) {
        throw new Error('Workspace path escapes the thread workspace.');
      }
      ancestor = parent;
    }
  }
  try {
    const existing = lstatSync(candidate);
    if (existing.isSymbolicLink() || !existing.isFile()) {
      throw new Error('Workspace target is not a writable regular file.');
    }
  } catch (err) {
    if ((err as NodeJS.ErrnoException)?.code !== 'ENOENT') throw err;
  }
  return candidate;
}

function buildSafeEnv(workspaceDir: string, safePath: string): NodeJS.ProcessEnv {
  const tmpDir = resolve(workspaceDir, '.tmp');
  mkdirSync(tmpDir, { recursive: true });
  return {
    PATH: safePath,
    HOME: workspaceDir,
    TMPDIR: tmpDir,
    LANG: process.env.LANG || 'C.UTF-8',
    LC_ALL: process.env.LC_ALL || 'C.UTF-8',
    TERM: process.env.TERM || 'xterm-256color',
    TZ: process.env.TZ || 'UTC',
  };
}

export function createLocalWorkspace(options: {
  workspaceRoot: string;
  extraPath?: string;
}): Workspace {
  const root = resolve(options.workspaceRoot);
  mkdirSync(root, { recursive: true });
  const realRoot = realpathSync(root);
  const safePath = buildWorkspacePath(options.extraPath ?? process.env.NOD_WORKSPACE_EXTRA_PATH);

  const instructions =
    'Local host workspace (isolated env and HOME). Use workspace_command for local python3, node, git, and media tooling.';

  const threadDir = (id: string, bot?: { id: string; uid: number }): string => {
    const safeThread = safeIdentity(id, 'default');
    const dir = bot?.id
      ? resolve(realRoot, safeThread, 'bots', safeIdentity(bot.id, 'bot'))
      : resolve(realRoot, safeThread);
    if (!dir.startsWith(realRoot + sep)) {
      throw new Error('Workspace directory escapes workspace root.');
    }
    mkdirSync(dir, { recursive: true });
    const realDir = realpathSync(dir);
    if (!realDir.startsWith(realRoot + sep)) {
      throw new Error('Workspace directory escapes workspace root.');
    }
    return realDir;
  };

  return {
    connectedCliAvailable: false,
    available: () => true,
    async writeArtifact(threadId, relPath, bytes) {
      const base = threadDir(threadId);
      const target = resolveContainedWrite(base, relPath);
      const parent = dirname(target);
      await mkdir(parent, { recursive: true });
      const realParent = realpathSync(parent);
      if (!isInsideOrEqual(realParent, base)) {
        throw new Error('Workspace path escapes the thread workspace.');
      }
      const finalTarget = resolve(realParent, basename(target));
      if (!finalTarget.startsWith(base + sep)) {
        throw new Error('Workspace path escapes the thread workspace.');
      }
      const handle = await open(
        finalTarget,
        constants.O_WRONLY | constants.O_CREAT | constants.O_TRUNC | constants.O_NOFOLLOW,
        0o600,
      );
      try {
        await handle.writeFile(bytes);
      } finally {
        await handle.close();
      }
    },
    async readArtifact(threadId, relPath, maxBytes) {
      if (!Number.isSafeInteger(maxBytes) || maxBytes < 1) {
        throw new Error('The artifact size limit is invalid.');
      }
      const base = threadDir(threadId);
      const target = resolveContainedRead(base, relPath);
      const linkInfo = await lstat(target);
      if (linkInfo.isSymbolicLink() || !linkInfo.isFile()) {
        throw new Error('That workspace path is not a regular file.');
      }
      const handle = await open(
        target,
        constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK,
      );
      try {
        const info = await handle.stat();
        if (!info.isFile()) {
          throw new Error('That workspace path is not a regular file.');
        }
        if (info.size > maxBytes) {
          throw new Error('The workspace file is larger than the allowed size.');
        }
        const chunks: Buffer[] = [];
        let total = 0;
        const buf = Buffer.allocUnsafe(Math.min(64 * 1024, maxBytes + 1));
        while (true) {
          const remaining = maxBytes + 1 - total;
          const { bytesRead } = await handle.read(buf, 0, Math.min(buf.length, remaining), null);
          if (bytesRead === 0) break;
          total += bytesRead;
          if (total > maxBytes) {
            throw new Error('The workspace file is larger than the allowed size.');
          }
          chunks.push(Buffer.from(buf.subarray(0, bytesRead)));
        }
        return Buffer.concat(chunks, total);
      } finally {
        await handle.close();
      }
    },
    open(input): WorkspaceSession {
      const dir = threadDir(input.threadId, input.bot);
      return {
        path: dir,
        instructions,
        available: () => true,
        async exec(script, { input: stdin, signal, timeoutMs = 120_000, onData } = {}) {
          const combined = signal ? AbortSignal.any([signal, input.signal]) : input.signal;
          const limitMs = Math.max(1000, Math.min(timeoutMs, 600_000));
          return await new Promise<{ exitCode: number }>((resolveExit) => {
            if (combined.aborted) {
              resolveExit({ exitCode: 124 });
              return;
            }
            const child = spawn('/bin/bash', ['--noprofile', '--norc', '-c', script], {
              cwd: dir,
              detached: true,
              stdio: ['pipe', 'pipe', 'pipe'],
              env: buildSafeEnv(dir, safePath),
            });
            let settled = false;
            const killTree = () => {
              try {
                if (child.pid) process.kill(-child.pid, 'SIGTERM');
              } catch {
                try {
                  child.kill('SIGTERM');
                } catch {}
              }
              setTimeout(() => {
                try {
                  if (child.pid) process.kill(-child.pid, 'SIGKILL');
                } catch {}
              }, 1500).unref();
            };
            const finish = (code: number) => {
              if (settled) return;
              settled = true;
              clearTimeout(timer);
              combined.removeEventListener('abort', onAbort);
              resolveExit({ exitCode: code });
            };
            const onAbort = () => {
              killTree();
              finish(130);
            };
            combined.addEventListener('abort', onAbort, { once: true });
            const timer = setTimeout(() => {
              onData?.(
                Buffer.from(
                  `\n[workspace command timed out after ${Math.round(limitMs / 1000)}s]\n`,
                ),
              );
              killTree();
              finish(124);
            }, limitMs);
            timer.unref();

            child.stdout?.on('data', (chunk: Buffer) => onData?.(chunk));
            child.stderr?.on('data', (chunk: Buffer) => onData?.(chunk));
            child.on('error', (err) => {
              onData?.(Buffer.from(`[workspace error: ${err.message}]\n`));
              finish(1);
            });
            child.on('close', (code) => {
              finish(typeof code === 'number' ? code : 1);
            });
            if (stdin !== undefined && child.stdin) {
              child.stdin.end(stdin);
            } else {
              child.stdin?.end();
            }
          });
        },
      };
    },
    async retireBot(threadId, bot) {
      if (!bot?.id) return;
      const dir = resolve(
        realRoot,
        safeIdentity(threadId, 'default'),
        'bots',
        safeIdentity(bot.id, 'bot'),
      );
      if (!dir.startsWith(realRoot + sep)) return;
      await rm(dir, { recursive: true, force: true }).catch(() => {});
    },
    dispose() {},
  };
}
