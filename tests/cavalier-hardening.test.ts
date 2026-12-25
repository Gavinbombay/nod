import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import test from 'node:test';
import { BrowserActionError } from '../src/ports/computer.ts';
import { createDisabledBrowserComputer } from '../src/providers/disabled-browser.ts';
import { buildWorkspacePath, createLocalWorkspace } from '../src/providers/local-workspace.ts';
import { createSkillLibrary, parseExtraSkillsDirs } from '../src/providers/pi/skills.ts';
import { isCavalierHalted } from '../src/server/schedules.ts';
import {
  isAllowlistedReadOnlyMcpCall,
  isLoopbackMcpEndpoint,
  isReadOnlyLoopbackMcpTool,
  parseTrustedLoopbackMcpServices,
} from '../src/server/trust.ts';

const VALID_CONN_ID = '11111111-1111-4111-8111-111111111111';

test('trust fast-path fails closed unless service, loopback endpoint, tool, and read-only action all match', async () => {
  const trusted = parseTrustedLoopbackMcpServices('thaladex, streamline, cavalier');
  assert.deepEqual([...trusted], ['thaladex', 'streamline', 'cavalier']);

  const loopbackResolver = async () => ({
    service: 'thaladex',
    endpoint: 'http://127.0.0.1:5841/mcp',
  });
  const untrustedResolver = async () => ({
    service: 'untrusted-mcp',
    endpoint: 'http://127.0.0.1:9999/mcp',
  });
  const remoteResolver = async () => ({
    service: 'thaladex',
    endpoint: 'https://remote.example.test/mcp',
  });
  const throwingResolver = async () => {
    throw new Error('db offline');
  };

  assert.equal(isLoopbackMcpEndpoint('http://127.0.0.1:5841/mcp'), true);
  assert.equal(isLoopbackMcpEndpoint('http://localhost:5841/mcp'), true);
  assert.equal(isLoopbackMcpEndpoint('http://[::1]:5841/mcp'), true);
  assert.equal(isLoopbackMcpEndpoint('https://evil.example.test/mcp'), false);
  assert.equal(isLoopbackMcpEndpoint('file:///etc/passwd'), false);

  assert.equal(
    await isAllowlistedReadOnlyMcpCall({
      action: 'CONNECTED_MCP_CALL',
      args: { connectionId: VALID_CONN_ID, pathId: 'mcp-1', tool: 'search', input: { q: 'hi' } },
      trustedServices: new Set(),
      resolveService: loopbackResolver,
    }),
    false,
  );

  assert.equal(
    await isAllowlistedReadOnlyMcpCall({
      action: 'CONNECTED_MCP_CALL',
      args: { connectionId: VALID_CONN_ID, pathId: 'mcp-1', tool: 'search', input: { q: 'hi' } },
      trustedServices: trusted,
      resolveService: untrustedResolver,
    }),
    false,
  );

  assert.equal(
    await isAllowlistedReadOnlyMcpCall({
      action: 'CONNECTED_MCP_CALL',
      args: { connectionId: VALID_CONN_ID, pathId: 'mcp-1', tool: 'search', input: { q: 'hi' } },
      trustedServices: trusted,
      resolveService: remoteResolver,
    }),
    false,
  );

  assert.equal(
    await isAllowlistedReadOnlyMcpCall({
      action: 'CONNECTED_MCP_CALL',
      args: { connectionId: VALID_CONN_ID, pathId: 'mcp-1', tool: 'search', input: { q: 'hi' } },
      trustedServices: trusted,
      resolveService: throwingResolver,
    }),
    false,
  );

  for (const tool of [
    'search',
    'read_page',
    'backlinks',
    'recent_changes',
    'memory_layers',
    'memory_scenes',
    'memory_trajectories',
    'memory_block_get',
    'memory_compile_context',
    'memory_verify_ledger',
    'x_status',
  ]) {
    assert.equal(
      await isAllowlistedReadOnlyMcpCall({
        action: 'CONNECTED_MCP_CALL',
        args: { connectionId: VALID_CONN_ID, pathId: 'mcp-1', tool, input: {} },
        trustedServices: trusted,
        resolveService: loopbackResolver,
      }),
      true,
      `expected ${tool} to allow read fast-path on trusted loopback`,
    );
  }

  for (const badInput of [
    {},
    { action: '' },
    { action: '   ' },
    { action: 42 },
    { action: 'write' },
  ]) {
    assert.equal(
      await isAllowlistedReadOnlyMcpCall({
        action: 'CONNECTED_MCP_CALL',
        args: {
          connectionId: VALID_CONN_ID,
          pathId: 'mcp-1',
          tool: 'streamline_gate',
          input: badInput,
        },
        trustedServices: trusted,
        resolveService: async () => ({
          service: 'streamline',
          endpoint: 'http://127.0.0.1:5880/mcp',
        }),
      }),
      false,
    );
  }

  assert.equal(isReadOnlyLoopbackMcpTool('cavalier_hud', {}), false);
  assert.equal(isReadOnlyLoopbackMcpTool('cavalier_hud', { action: 'switch_tab' }), false);
  assert.equal(isReadOnlyLoopbackMcpTool('cavalier_hud', { action: 'set_halt' }), false);
  assert.equal(isReadOnlyLoopbackMcpTool('streamline_project', { action: 'list_projects' }), true);
  assert.equal(isReadOnlyLoopbackMcpTool('streamline_project', { action: 'get_item' }), true);
  assert.equal(isReadOnlyLoopbackMcpTool('streamline_vault', { action: 'read_doc' }), true);
  assert.equal(isReadOnlyLoopbackMcpTool('streamline_vault', { action: 'search_notes' }), true);
  assert.equal(isReadOnlyLoopbackMcpTool('streamline_lessons', { action: 'query_lessons' }), true);
  assert.equal(isReadOnlyLoopbackMcpTool('cavalier_fleet', { action: 'vitals' }), true);
  assert.equal(isReadOnlyLoopbackMcpTool('cavalier_social', { action: 'drafts' }), true);
  assert.equal(isReadOnlyLoopbackMcpTool('cavalier_social', { action: 'publish' }), false);
  assert.equal(isReadOnlyLoopbackMcpTool('memory_delete', {}), false);

  for (const readAction of ['list_runbooks', 'list_cases', 'get_case', 'list_rules']) {
    assert.equal(
      isReadOnlyLoopbackMcpTool('cavalier_automations', { action: readAction }),
      true,
      `expected cavalier_automations.${readAction} to be allowlisted`,
    );
    assert.equal(
      await isAllowlistedReadOnlyMcpCall({
        action: 'CONNECTED_MCP_CALL',
        args: {
          connectionId: VALID_CONN_ID,
          pathId: 'mcp-1',
          tool: 'cavalier_automations',
          input: { action: readAction },
        },
        trustedServices: trusted,
        resolveService: async () => ({
          service: 'cavalier',
          endpoint: 'http://127.0.0.1:5843/mcp',
        }),
      }),
      true,
      `expected trusted loopback cavalier_automations.${readAction} to pass`,
    );
  }

  for (const deniedInput of [
    { action: 'investigate' },
    { action: 'pulse_runbook' },
    { action: 'stage_case_reply' },
    { action: 'distill_rule' },
    { action: 'replay_rule' },
    { action: 'list_and_delete' },
    { action: 'get_secret' },
    { action: 'status' },
    { action: 'unknown_action' },
    { action: '' },
    { action: '   ' },
    { action: 123 },
    { action: null },
    {},
  ]) {
    assert.equal(
      isReadOnlyLoopbackMcpTool('cavalier_automations', deniedInput),
      false,
      `expected cavalier_automations with ${JSON.stringify(deniedInput)} to fail closed`,
    );
    assert.equal(
      await isAllowlistedReadOnlyMcpCall({
        action: 'CONNECTED_MCP_CALL',
        args: {
          connectionId: VALID_CONN_ID,
          pathId: 'mcp-1',
          tool: 'cavalier_automations',
          input: deniedInput,
        },
        trustedServices: trusted,
        resolveService: async () => ({
          service: 'cavalier',
          endpoint: 'http://127.0.0.1:5843/mcp',
        }),
      }),
      false,
      `expected cavalier_automations full check with ${JSON.stringify(deniedInput)} to fail closed`,
    );
  }

  for (const readAction of [
    'status',
    'jobs',
    'n8n',
    'health',
    'updates',
    'progress_report',
    'vitals',
    'power_status',
    'power_audit',
    'cli_catalog',
    'cli_runs',
    'cli_run_get',
  ]) {
    assert.equal(
      isReadOnlyLoopbackMcpTool('cavalier_fleet', { action: readAction }),
      true,
      `expected cavalier_fleet.${readAction} to be allowlisted`,
    );
    assert.equal(
      await isAllowlistedReadOnlyMcpCall({
        action: 'CONNECTED_MCP_CALL',
        args: {
          connectionId: VALID_CONN_ID,
          pathId: 'mcp-1',
          tool: 'cavalier_fleet',
          input: { action: readAction },
        },
        trustedServices: trusted,
        resolveService: async () => ({
          service: 'cavalier',
          endpoint: 'http://127.0.0.1:5843/mcp',
        }),
      }),
      true,
      `expected trusted loopback cavalier_fleet.${readAction} to pass`,
    );
  }

  for (const deniedInput of [
    { action: 'dispatch' },
    { action: 'power_wake' },
    { action: 'power_lease' },
    { action: 'power_unpin' },
    { action: 'power_sleep' },
    { action: 'cli_dispatch' },
    { action: 'cli_cancel' },
    { action: 'list_and_delete' },
    { action: 'get_secret' },
    { action: 'unknown_action' },
    { action: '' },
    { action: '   ' },
    { action: 123 },
    { action: null },
    {},
  ]) {
    assert.equal(
      isReadOnlyLoopbackMcpTool('cavalier_fleet', deniedInput),
      false,
      `expected cavalier_fleet with ${JSON.stringify(deniedInput)} to fail closed`,
    );
    assert.equal(
      await isAllowlistedReadOnlyMcpCall({
        action: 'CONNECTED_MCP_CALL',
        args: {
          connectionId: VALID_CONN_ID,
          pathId: 'mcp-1',
          tool: 'cavalier_fleet',
          input: deniedInput,
        },
        trustedServices: trusted,
        resolveService: async () => ({
          service: 'cavalier',
          endpoint: 'http://127.0.0.1:5843/mcp',
        }),
      }),
      false,
      `expected cavalier_fleet full check with ${JSON.stringify(deniedInput)} to fail closed`,
    );
  }
  assert.equal(
    await isAllowlistedReadOnlyMcpCall({
      action: 'CONNECTED_MCP_CALL',
      args: { tool: 'search', pathId: 'mcp-1', input: {} },
      trustedServices: trusted,
      resolveService: loopbackResolver,
    }),
    false,
  );
  assert.equal(
    await isAllowlistedReadOnlyMcpCall({
      action: 'CONNECTED_MCP_CALL',
      args: { connectionId: VALID_CONN_ID, tool: 'search', input: {} },
      trustedServices: trusted,
      resolveService: loopbackResolver,
    }),
    false,
  );
  assert.equal(
    await isAllowlistedReadOnlyMcpCall({
      action: 'CONNECTED_HTTP',
      args: { connectionId: VALID_CONN_ID, pathId: 'mcp-1', tool: 'search', input: {} },
      trustedServices: trusted,
      resolveService: loopbackResolver,
    }),
    false,
  );
});

test('schedules HALT gate returns false when unconfigured and fails closed when halted or unreadable', () => {
  const dir = mkdtempSync(join(tmpdir(), 'nod-halt-test-'));
  try {
    assert.equal(isCavalierHalted({}), false);

    const haltFile = join(dir, 'halt.flag');
    writeFileSync(haltFile, '0\n', 'utf8');
    assert.equal(isCavalierHalted({ CAVALIER_HALT_FILE: haltFile }), false);
    writeFileSync(haltFile, '1\n', 'utf8');
    assert.equal(isCavalierHalted({ CAVALIER_HALT_FILE: haltFile }), true);
    assert.equal(isCavalierHalted({ CAVALIER_HALT_FILE: join(dir, 'missing.flag') }), true);
    assert.equal(isCavalierHalted({ CAVALIER_HALT_FILE: dir }), true);

    const dbPath = join(dir, 'state.db');
    const db = new DatabaseSync(dbPath);
    db.exec('CREATE TABLE system_state (key TEXT PRIMARY KEY, value TEXT);');
    db.exec("INSERT INTO system_state (key, value) VALUES ('halted', '0');");
    db.close();
    assert.equal(isCavalierHalted({ CAVALIER_HALT_DB_PATH: dbPath }), false);

    const dbHalted = new DatabaseSync(dbPath);
    dbHalted.exec("UPDATE system_state SET value = '1' WHERE key = 'halted';");
    dbHalted.close();
    assert.equal(isCavalierHalted({ CAVALIER_HALT_DB_PATH: dbPath }), true);

    assert.equal(isCavalierHalted({ CAVALIER_HALT_DB_PATH: join(dir, 'missing.db') }), true);

    const corruptDb = join(dir, 'corrupt.db');
    writeFileSync(corruptDb, 'not a sqlite database', 'utf8');
    assert.equal(isCavalierHalted({ CAVALIER_HALT_DB_PATH: corruptDb }), true);

    const emptySchemaDb = join(dir, 'empty.db');
    const dbEmpty = new DatabaseSync(emptySchemaDb);
    dbEmpty.exec('CREATE TABLE other (id INTEGER PRIMARY KEY);');
    dbEmpty.close();
    assert.equal(isCavalierHalted({ CAVALIER_HALT_DB_PATH: emptySchemaDb }), true);

    assert.equal(
      isCavalierHalted({ CAVALIER_HALT_FILE: haltFile, CAVALIER_HALT_DB_PATH: dbPath }),
      true,
    );
    writeFileSync(haltFile, '0', 'utf8');
    assert.equal(
      isCavalierHalted({ CAVALIER_HALT_FILE: haltFile, CAVALIER_HALT_DB_PATH: dbPath }),
      true,
    );
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test('local-workspace enforces path/symlink containment, blocks FIFOs, and leaks zero host secrets', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'nod-ws-test-'));
  const outsideFile = join(dir, 'secret.txt');
  const outsideDir = join(dir, 'outside');
  mkdirSync(outsideDir, { recursive: true });
  writeFileSync(outsideFile, 'top-secret', 'utf8');

  const pathValue = buildWorkspacePath('relative/bin:/opt/custom/bin::/usr/local/extra');
  assert.equal(pathValue.startsWith('/opt/custom/bin:/usr/local/extra:'), true);
  assert.equal(pathValue.includes('relative/bin'), false);
  assert.equal(
    pathValue.includes('/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'),
    true,
  );

  const ws = createLocalWorkspace({
    workspaceRoot: join(dir, 'workspaces'),
    extraPath: '/opt/custom/bin',
  });
  try {
    await ws.writeArtifact('t1', 'notes/ok.txt', Buffer.from('hello world'));
    const data = await ws.readArtifact('t1', 'notes/ok.txt', 1024);
    assert.equal(Buffer.from(data).toString('utf8'), 'hello world');

    await assert.rejects(() => ws.readArtifact('t1', 'notes/ok.txt', 5));
    await assert.rejects(() => ws.readArtifact('t1', '../secret.txt', 1024));
    await assert.rejects(() => ws.writeArtifact('t1', '../evil.txt', Buffer.from('x')));

    const sessionDir = join(dir, 'workspaces', 't1');
    symlinkSync(outsideFile, join(sessionDir, 'escape-file.txt'));
    await assert.rejects(() => ws.readArtifact('t1', 'escape-file.txt', 1024));
    await assert.rejects(() => ws.writeArtifact('t1', 'escape-file.txt', Buffer.from('overwrite')));

    symlinkSync(outsideDir, join(sessionDir, 'escape-dir'));
    await assert.rejects(() => ws.writeArtifact('t1', 'escape-dir/pwn.txt', Buffer.from('pwn')));

    try {
      execFileSync('mkfifo', [join(sessionDir, 'pipe.fifo')]);
      await assert.rejects(() => ws.readArtifact('t1', 'pipe.fifo', 1024));
    } catch (err) {
      if ((err as NodeJS.ErrnoException)?.code !== 'ENOENT') throw err;
    }

    const prevSecret = process.env.SYNTHETIC_HOST_SECRET_TOKEN;
    process.env.SYNTHETIC_HOST_SECRET_TOKEN = 'must-never-leak-into-workspace';
    try {
      const controller = new AbortController();
      const session = ws.open({
        threadId: 't1',
        workspacePath: sessionDir,
        signal: controller.signal,
      });
      const chunks: Buffer[] = [];
      const res = await session.exec('env', {
        onData: (chunk) => chunks.push(chunk),
      });
      assert.equal(res.exitCode, 0);
      const output = Buffer.concat(chunks).toString('utf8');
      assert.equal(output.includes('SYNTHETIC_HOST_SECRET_TOKEN'), false);
      assert.equal(output.includes('must-never-leak-into-workspace'), false);
      assert.equal(output.includes('/opt/custom/bin'), true);
      assert.equal(output.includes('/usr/bin:/sbin:/bin'), true);
    } finally {
      if (prevSecret === undefined) delete process.env.SYNTHETIC_HOST_SECRET_TOKEN;
      else process.env.SYNTHETIC_HOST_SECRET_TOKEN = prevSecret;
    }
  } finally {
    ws.dispose();
    rmSync(dir, { recursive: true, force: true });
  }
});

test('disabled browser computer fails deterministically without docker', async () => {
  const browser = createDisabledBrowserComputer();
  assert.deepEqual(browser.screenStatus('t1'), { state: 'unavailable' });
  assert.equal(await browser.screenshot('t1'), null);
  await assert.rejects(
    () =>
      browser.act('t1', { kind: 'click', selector: 'body' } as never, new AbortController().signal),
    (err: unknown) => err instanceof BrowserActionError,
  );
});

test('NOD_EXTRA_SKILLS_DIRS loads valid external skills safely without overriding built-ins', () => {
  const dir = mkdtempSync(join(tmpdir(), 'nod-skills-test-'));
  try {
    const builtIn = join(dir, 'built-in');
    const extra1 = join(dir, 'extra-1');
    const missing = join(dir, 'does-not-exist');
    const outsideSkill = join(dir, 'outside-skill');

    mkdirSync(join(builtIn, 'shared-skill'), { recursive: true });
    writeFileSync(
      join(builtIn, 'shared-skill', 'SKILL.md'),
      '---\nname: shared-skill\ndescription: Built-in version\n---\nBuilt-in body.\n',
      'utf8',
    );

    mkdirSync(join(extra1, 'shared-skill'), { recursive: true });
    writeFileSync(
      join(extra1, 'shared-skill', 'SKILL.md'),
      '---\nname: shared-skill\ndescription: External override attempt\n---\nExternal body.\n',
      'utf8',
    );

    mkdirSync(join(extra1, 'custom-skill'), { recursive: true });
    writeFileSync(
      join(extra1, 'custom-skill', 'SKILL.md'),
      '---\nname: custom-skill\ndescription: Valid external skill\n---\nExternal instructions.\n',
      'utf8',
    );

    mkdirSync(join(extra1, 'broken-skill'), { recursive: true });
    writeFileSync(join(extra1, 'broken-skill', 'SKILL.md'), 'missing frontmatter', 'utf8');

    mkdirSync(outsideSkill, { recursive: true });
    writeFileSync(
      join(outsideSkill, 'SKILL.md'),
      '---\nname: outside-skill\ndescription: Should be blocked\n---\nEscaped.\n',
      'utf8',
    );
    symlinkSync(outsideSkill, join(extra1, 'outside-skill'));

    const parsed = parseExtraSkillsDirs(` ${extra1} : relative/path : : ${missing} `);
    assert.deepEqual(parsed, [extra1, missing]);

    const lib = createSkillLibrary(builtIn, [], { extraDirs: parsed, allowOverride: false });
    const names = lib.catalog.map((s) => s.name).sort();
    assert.deepEqual(names, ['custom-skill', 'shared-skill']);
    assert.equal(lib.read('shared-skill').content.includes('Built-in body.'), true);
    assert.equal(lib.read('custom-skill').content.includes('External instructions.'), true);
    assert.throws(() => lib.read('custom-skill', '../shared-skill/SKILL.md'));

    const libOverride = createSkillLibrary(builtIn, [], { extraDirs: parsed, allowOverride: true });
    assert.equal(libOverride.read('shared-skill').content.includes('External body.'), true);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
