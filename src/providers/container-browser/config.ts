import { readFileSync } from 'node:fs';
import { totalmem } from 'node:os';
import type { createAgentBrowserComputer } from '../agent-browser/index.ts';

function cgroupMemoryBytes() {
  try {
    const limit = Number(readFileSync('/sys/fs/cgroup/memory.max', 'utf8').trim());
    if (Number.isFinite(limit) && limit > 0) return limit;
  } catch {}
  return undefined;
}

export function containerBrowserOptions(
  dataRoot: string,
  architecture: NodeJS.Architecture = process.arch,
  memoryBytes = totalmem(),
  containerMemoryBytes = cgroupMemoryBytes(),
): Parameters<typeof createAgentBrowserComputer>[0] {
  if (architecture !== 'arm64' && architecture !== 'x64')
    throw new Error('The workspace browser architecture is unsupported.');
  const lowMemory =
    memoryBytes <= 8 * 1024 ** 3 ||
    (containerMemoryBytes !== undefined && containerMemoryBytes <= 1024 ** 3);
  return {
    dataRoot,
    executable: `/app/node_modules/agent-browser/bin/agent-browser-linux-${architecture}`,
    browserExecutable: '/app/src/providers/container-browser/chromium.sh',
    platform: 'linux',
    headless: false,
    sandbox: false,
    ...(lowMemory && { maxLiveSessions: 2, evictIdleMs: 15_000 }),
    viewport: { width: 1440, height: 900 },
  };
}
