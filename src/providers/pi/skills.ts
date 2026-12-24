import { readdirSync, readFileSync, realpathSync, statSync } from 'node:fs';
import { basename, isAbsolute, resolve, sep } from 'node:path';
import { loadSkills, parseFrontmatter } from '@earendil-works/pi-coding-agent';
import type { SkillLibrary } from '../../ports/agent.ts';

export interface SkillLibraryOptions {
  extraDirs?: readonly string[];
  allowOverride?: boolean;
}

export function parseExtraSkillsDirs(raw: string | undefined): string[] {
  if (!raw) return [];
  return raw
    .split(':')
    .map((entry) => entry.trim())
    .filter((entry) => entry.length > 0 && !entry.includes('\0') && isAbsolute(entry));
}

export function createSkillLibrary(
  directory: string | readonly string[],
  excluded: readonly string[] = [],
  options: SkillLibraryOptions = {},
): SkillLibrary {
  const roots = (typeof directory === 'string' ? [directory] : directory).map((path) =>
    realpathSync(path),
  );
  if (!roots.length) throw new Error('At least one skill directory is required.');
  const checkedPath = (base: string, file: string) => {
    const path = realpathSync(resolve(base, file));
    if (!path.startsWith(base + sep) || !path.endsWith('.md'))
      throw new Error('The skill file must be a Markdown file inside its skill directory.');
    if (!statSync(path).isFile()) throw new Error('The skill file must be a regular file.');
    return path;
  };
  const skillPaths = roots.flatMap((root, index) =>
    readdirSync(root, { withFileTypes: true })
      .filter((entry) => entry.isDirectory() && !entry.name.startsWith('.'))
      .filter((entry) => {
        if (!excluded.includes(entry.name)) return true;
        if (index === 0) return false;
        throw new Error(`The app skill ${entry.name} conflicts with a core skill.`);
      })
      .sort((a, b) => a.name.localeCompare(b.name))
      .map((entry) => checkedPath(resolve(root, entry.name), 'SKILL.md')),
  );
  const { skills, diagnostics } = loadSkills({
    cwd: roots[0],
    agentDir: roots[0],
    skillPaths,
    includeDefaults: false,
  });
  if (
    diagnostics.length ||
    new Set(skills.map((skill) => skill.name)).size !== skills.length ||
    skills.length !== skillPaths.length ||
    skills.some((skill) => skill.name !== basename(skill.baseDir))
  )
    throw new Error(
      `The skill metadata is invalid${diagnostics
        .map(
          ({ path, message, collision }, index) =>
            `${index ? ';' : ':'} ${message} in ${collision ? `${collision.winnerPath} and ${collision.loserPath}` : path}`,
        )
        .join('')}.`,
    );
  const allowedRoots = [...roots];
  const builtInNames = new Set([...excluded, ...skills.map((skill) => skill.name)]);
  const merged = new Map(skills.map((skill) => [skill.name, skill]));
  const allowOverride = options.allowOverride === true;
  for (const rawExtra of options.extraDirs ?? []) {
    if (!rawExtra || rawExtra.includes('\0') || !isAbsolute(rawExtra)) continue;
    let realExtra: string;
    try {
      realExtra = realpathSync(rawExtra);
      if (!statSync(realExtra).isDirectory()) continue;
    } catch {
      continue;
    }
    if (!allowedRoots.includes(realExtra)) {
      allowedRoots.push(realExtra);
    }
    let entries;
    try {
      entries = readdirSync(realExtra, { withFileTypes: true });
    } catch {
      continue;
    }
    entries.sort((a, b) => a.name.localeCompare(b.name));
    for (const entry of entries) {
      if (entry.name.startsWith('.')) continue;
      let entryDir: string;
      let skillFile: string;
      try {
        entryDir = realpathSync(resolve(realExtra, entry.name));
        if (!entryDir.startsWith(realExtra + sep) || !statSync(entryDir).isDirectory()) continue;
        skillFile = checkedPath(entryDir, 'SKILL.md');
      } catch {
        continue;
      }
      const extraLoaded = loadSkills({
        cwd: realExtra,
        agentDir: realExtra,
        skillPaths: [skillFile],
        includeDefaults: false,
      });
      if (extraLoaded.diagnostics.length || extraLoaded.skills.length !== 1) continue;
      const skill = extraLoaded.skills[0]!;
      if (skill.name !== basename(skill.baseDir)) continue;
      if (excluded.includes(skill.name)) continue;
      if (builtInNames.has(skill.name) && !allowOverride) continue;
      if (!allowOverride && merged.has(skill.name)) continue;
      merged.set(skill.name, skill);
    }
  }
  const enabled = [...merged.values()].filter((skill) => !skill.disableModelInvocation);
  const byName = new Map(enabled.map((skill) => [skill.name, skill.baseDir]));
  const toolsOf = (path: string) =>
    [parseFrontmatter(readFileSync(path, 'utf8')).frontmatter.tools]
      .flat()
      .filter((tool): tool is string => typeof tool === 'string');
  const toolsByName = new Map([
    ...excluded.flatMap((name) => {
      try {
        return [[name, toolsOf(checkedPath(resolve(roots[0], name), 'SKILL.md'))] as const];
      } catch {
        return [];
      }
    }),
    ...enabled.map((skill) => [skill.name, toolsOf(skill.filePath)] as const),
  ]);
  return {
    core: excluded,
    catalog: enabled.map(({ name, description }) => ({ name, description: description.trim() })),
    read(name: string, file = 'SKILL.md') {
      const base =
        byName.get(name) ?? (excluded.includes(name) ? resolve(roots[0], name) : undefined);
      if (!base || !allowedRoots.some((root) => base.startsWith(root + sep)))
        throw new Error('Select a skill from the skill library.');
      return { name, file, content: readFileSync(checkedPath(base, file), 'utf8').trim() };
    },
    tools: (name) => toolsByName.get(name) ?? [],
  };
}
