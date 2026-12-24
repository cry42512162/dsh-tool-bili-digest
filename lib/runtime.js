// runtime.js —— 跨机器路径解析（插件包内的 engine / 本机 Python / 默认输出目录）
import { existsSync, readdirSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

export const PACKAGE_DIR = dirname(dirname(fileURLToPath(import.meta.url)));
export const ENGINE_DIR = join(PACKAGE_DIR, 'engine');
export const SCRIPT_PATH = join(ENGINE_DIR, 'bili_digest.py');
export const SCRIPT_DIR = ENGINE_DIR;
export const DSH_HOME_DIR = process.env.DSH_HOME || join(homedir(), '.dsh');

function pythonCandidates() {
  const out = [];
  const envPy = process.env.BILI_DIGEST_PYTHON;
  if (envPy && envPy.trim()) out.push(envPy.trim());
  const runtimes = join(DSH_HOME_DIR, 'dsh-runtimes');
  try {
    for (const ent of readdirSync(runtimes, { withFileTypes: true })) {
      if (!ent.isDirectory()) continue;
      const pyDir = join(runtimes, ent.name, 'dependencies', 'python');
      out.push(join(pyDir, 'python.exe'));
      out.push(join(pyDir, 'bin', 'python3'));
      out.push(join(pyDir, 'bin', 'python'));
      out.push(join(pyDir, 'python'));
    }
  } catch { /* no runtimes dir */ }
  out.push(join(runtimes, 'dsh-primary-runtime', 'dependencies', 'python', 'python.exe'));
  return out;
}

export function resolvePython() {
  for (const c of pythonCandidates()) {
    try { if (existsSync(c)) return c; } catch { /* ignore */ }
  }
  // 最后一步：交给 PATH（Windows 的安装器通常注册 python / py；见 README）
  return process.platform === 'win32' ? 'python' : 'python3';
}

export const PYTHON_CMD = resolvePython();

const LEGACY_OUTPUT_DIR = 'D:\\软件\\AI工具\\输出\\B站';

export function resolveDefaultOutputDir() {
  const envOut = process.env.BILI_DIGEST_OUTPUT_DIR;
  if (envOut && envOut.trim()) return envOut.trim();
  try {
    if (process.platform === 'win32' && existsSync(LEGACY_OUTPUT_DIR)) return LEGACY_OUTPUT_DIR;
  } catch { /* ignore */ }
  return join(homedir(), 'BiliDigest', 'output');
}

export const DEFAULT_OUTPUT_DIR = resolveDefaultOutputDir();
