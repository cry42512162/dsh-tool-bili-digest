// ui-bridge.js —— bili-digest 的 DSH 侧边栏宿主桥：HTTP API + 任务进程管理
// 由 index.js 的 apply(ctx) 调用 registerUiBridge(ctx)。Python 仍是唯一抓取引擎。
import { spawn } from 'node:child_process';
import { existsSync, readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { PYTHON_CMD, SCRIPT_PATH, SCRIPT_DIR, DEFAULT_OUTPUT_DIR, DSH_HOME_DIR } from './runtime.js';

const API = '/dsh-bili-digest/api';
const PREFS_FILE = join(DSH_HOME_DIR, 'bili_digest_ui.json');

const DEFAULT_PREFS = {
  output: '',
  commentMode: 'hot_60',
  maxComments: 20,
  includeSubtitles: true,
  includeAi: true,
  includeDanmaku: true,
  articleMode: 'both',
  upScope: 'space',
  upCount: 6,
  keywordCount: 3,
  keywordOrder: 'totalrank',
};

// ---------------------------------------------------------------------------
// Python 子进程
// ---------------------------------------------------------------------------

function runPython(args, opts = {}) {
  return new Promise((resolvePromise) => {
    let settled = false;
    const finish = (v) => { if (settled) return; settled = true; if (timer) clearTimeout(timer); resolvePromise(v); };
    let out = '';
    let err = '';
    let timer = null;
    let proc;
    try {
      proc = spawn(PYTHON_CMD, [SCRIPT_PATH, ...args], {
        shell: false,
        windowsHide: true,
        cwd: SCRIPT_DIR,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
      });
    } catch (e) {
      resolvePromise({ code: -1, stdout: '', stderr: String((e && e.message) || e) });
      return;
    }
    if (opts.timeoutMs) {
      timer = setTimeout(() => {
        try { proc.kill(); } catch { /* ignore */ }
        finish({ code: -1, stdout: out, stderr: err + '\n[timeout]' });
      }, opts.timeoutMs);
    }
    proc.stdout.on('data', (d) => { out += d.toString('utf-8'); });
    proc.stderr.on('data', (d) => { err += d.toString('utf-8'); });
    proc.on('error', (e) => finish({ code: -1, stdout: out, stderr: err + String((e && e.message) || e) }));
    proc.on('close', (code) => finish({ code: code == null ? -1 : code, stdout: out, stderr: err }));
    if (opts.input !== undefined) {
      try { proc.stdin.write(String(opts.input)); proc.stdin.end(); } catch { /* ignore */ }
    } else {
      try { proc.stdin.end(); } catch { /* ignore */ }
    }
  });
}

function parseJsonFromStdout(stdout) {
  const s = String(stdout || '').replace(/^\uFEFF/, '').trim();
  if (!s) return null;
  try { return JSON.parse(s); } catch { /* mixed logs */ }
  const starts = [];
  for (let i = 0; i < s.length; i++) if (s[i] === '{') starts.push(i);
  for (let i = starts.length - 1; i >= 0; i--) {
    try { return JSON.parse(s.slice(starts[i])); } catch { /* try earlier */ }
  }
  const end = s.lastIndexOf('}');
  for (let i = starts.length - 1; i >= 0; i--) {
    if (starts[i] >= end) continue;
    try { return JSON.parse(s.slice(starts[i], end + 1)); } catch { /* next */ }
  }
  return null;
}

async function runCli(args, opts = {}) {
  const r = await runPython(args, opts);
  const data = parseJsonFromStdout(r.stdout);
  return { data, code: r.code, stderr: r.stderr, stdout: r.stdout };
}

// ---------------------------------------------------------------------------
// 持久化 UI 偏好（不碰 profile 的 cordis.patch.yml）
// ---------------------------------------------------------------------------

function readPrefs() {
  try {
    if (!existsSync(PREFS_FILE)) return { ...DEFAULT_PREFS };
    const raw = JSON.parse(readFileSync(PREFS_FILE, 'utf-8'));
    return { ...DEFAULT_PREFS, ...(raw && typeof raw === 'object' ? raw : {}) };
  } catch {
    return { ...DEFAULT_PREFS };
  }
}

function boolOr(v, d) { return typeof v === 'boolean' ? v : d; }
function intIn(v, d, lo, hi) {
  const n = Math.round(Number(v));
  return Number.isFinite(n) ? Math.max(lo, Math.min(hi, n)) : d;
}
function strIn(v, d, set) { return set.includes(String(v)) ? String(v) : d; }

function writePrefs(body) {
  const cur = readPrefs();
  const b = body && typeof body === 'object' ? body : {};
  if (typeof b.output === 'string') cur.output = b.output.trim().slice(0, 500);
  cur.commentMode = strIn(b.commentMode, cur.commentMode, ['hot_60', 'all_100', 'custom']);
  cur.maxComments = intIn(b.maxComments, cur.maxComments, 1, 1000);
  cur.includeSubtitles = boolOr(b.includeSubtitles, cur.includeSubtitles);
  cur.includeAi = boolOr(b.includeAi, cur.includeAi);
  cur.includeDanmaku = boolOr(b.includeDanmaku, cur.includeDanmaku);
  cur.articleMode = strIn(b.articleMode, cur.articleMode, ['body', 'both', 'comments']);
  cur.upScope = strIn(b.upScope, cur.upScope, ['space', 'videos', 'articles']);
  cur.upCount = intIn(b.upCount, cur.upCount, 1, 50);
  cur.keywordCount = intIn(b.keywordCount, cur.keywordCount, 1, 10);
  cur.keywordOrder = strIn(b.keywordOrder, cur.keywordOrder, ['totalrank', 'click', 'pubdate', 'dm']);
  try {
    mkdirSync(dirname(PREFS_FILE), { recursive: true });
    writeFileSync(PREFS_FILE, JSON.stringify(cur, null, 2), 'utf-8');
  } catch { /* ignore write failure; caller gets effective prefs */ }
  return cur;
}

// ---------------------------------------------------------------------------
// 任务管理（同一时刻只跑一个）
// ---------------------------------------------------------------------------

function trimPreview(s, n = 3500) {
  const t = String(s || '');
  return t.length > n ? t.slice(0, n) + '\n\n…（预览已截断，完整内容在输出文件）' : t;
}

function compactResult(data) {
  if (!data || typeof data !== 'object') return data;
  const r = { ...data };
  if (typeof r.markdown_preview === 'string') r.markdown_preview = trimPreview(r.markdown_preview);
  if (Array.isArray(r.videos)) {
    r.videos = r.videos.slice(0, 60).map((v) => {
      if (!v || typeof v !== 'object') return v;
      return {
        bvid: v.bvid, title: v.title, up_name: v.up_name, comment_count: v.comment_count,
        has_subtitles: v.has_subtitles, has_danmaku: v.has_danmaku, danmaku_fetched: v.danmaku_fetched,
        danmaku_top10: v.danmaku_top10, output_file: v.output_file, comments_json_file: v.comments_json_file,
        comments: v.comments, processed_count: v.processed_count, output_directory: v.output_directory,
      };
    });
  }
  if (Array.isArray(r.articles)) r.articles = r.articles.slice(0, 200);
  return r;
}

function pushLog(job, line) {
  const t = String(line || '').replace(/\r$/, '');
  if (!t.trim()) return;
  job.logs.push(t.length > 600 ? t.slice(0, 600) + '…' : t);
  if (job.logs.length > 400) job.logs.splice(0, job.logs.length - 400);
  const m = t.match(/^\[(\d+)\/(\d+)\]\s/);
  if (m) {
    const cur = Number(m[1]);
    const tot = Number(m[2]);
    if (Number.isFinite(cur) && Number.isFinite(tot) && tot > 0) job.progress = { current: cur, total: tot };
  }
}

function snapshotJob(job) {
  if (!job) return null;
  return {
    id: job.id, kind: job.kind, label: job.label, status: job.status,
    startedAt: job.startedAt, endedAt: job.endedAt, exitCode: job.exitCode,
    logs: job.logs.slice(-160), progress: job.progress,
    result: job.result, error: job.error,
  };
}

function startJob(state, args, label, kind) {
  const job = {
    id: 'bili-' + Date.now(), kind, label, status: 'running', startedAt: Date.now(),
    endedAt: 0, exitCode: null, logs: [], progress: null, result: null, error: '',
    cancelRequested: false, proc: null,
  };
  state.job = job;
  let proc;
  try {
    proc = spawn(PYTHON_CMD, [SCRIPT_PATH, ...args], {
      shell: false, windowsHide: true, cwd: SCRIPT_DIR,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
    });
  } catch (e) {
    job.status = 'error';
    job.endedAt = Date.now();
    job.error = '启动 Python 失败: ' + String((e && e.message) || e);
    return job;
  }
  job.proc = proc;
  let stdout = '';
  let errbuf = '';
  proc.stdout.on('data', (d) => { stdout += d.toString('utf-8'); });
  proc.stderr.on('data', (d) => {
    errbuf += d.toString('utf-8');
    const lines = errbuf.split(/\r?\n/);
    errbuf = lines.pop() || '';
    for (const ln of lines) pushLog(job, ln);
  });
  proc.on('error', (e) => pushLog(job, '[spawn error] ' + String((e && e.message) || e)));
  proc.on('close', (code) => {
    if (errbuf.trim()) pushLog(job, errbuf);
    job.exitCode = code == null ? -1 : code;
    job.endedAt = Date.now();
    job.proc = null;
    if (job.cancelRequested) {
      job.status = 'cancelled';
      job.error = '';
      return;
    }
    const data = parseJsonFromStdout(stdout);
    if (data && data.status === 'success') {
      job.status = 'success';
      job.result = compactResult(data);
    } else {
      job.status = 'error';
      job.error = (data && (data.message || data.error)) ||
        job.logs.slice(-3).join(' / ').slice(0, 500) ||
        `退出码 ${job.exitCode}`;
      job.result = data || null;
    }
  });
  return job;
}

// ---------------------------------------------------------------------------
// scrape 任务参数构造
// ---------------------------------------------------------------------------

const TARGET_TYPES = ['auto', 'video', 'dynamic', 'article', 'up', 'keyword'];

function addCommentArgs(args, o) {
  args.push('--comment-mode', o.commentMode);
  args.push('--max-comments', String(o.maxComments));
}

function addVideoExtras(args, o) {
  if (!o.includeSubtitles) args.push('--no-subtitles');
  if (!o.includeAi) args.push('--no-ai');
  if (o.includeDanmaku) args.push('--with-danmaku');
}

async function buildScrapeJob(state, body) {
  const target = String(body.target || '').trim();
  if (!target) throw Object.assign(new Error('目标不能为空'), { statusCode: 400 });
  const o = { ...readPrefs(), ...(body.options && typeof body.options === 'object' ? body.options : {}) };
  // 规范化选项
  o.commentMode = strIn(o.commentMode, 'hot_60', ['hot_60', 'all_100', 'custom']);
  o.maxComments = intIn(o.maxComments, 20, 1, 1000);
  o.articleMode = strIn(o.articleMode, 'both', ['body', 'both', 'comments']);
  o.upScope = strIn(o.upScope, 'space', ['space', 'videos', 'articles']);
  o.upCount = intIn(o.upCount, 6, 1, 50);
  o.keywordCount = intIn(o.keywordCount, 3, 1, 10);
  o.keywordOrder = strIn(o.keywordOrder, 'totalrank', ['totalrank', 'click', 'pubdate', 'dm']);
  o.includeSubtitles = boolOr(o.includeSubtitles, true);
  o.includeAi = boolOr(o.includeAi, true);
  o.includeDanmaku = boolOr(o.includeDanmaku, true);
  o.output = typeof o.output === 'string' ? o.output.trim() : '';

  let type = strIn(String(body.targetType || 'auto'), 'auto', TARGET_TYPES);
  if (type === 'auto') {
    const cls = await runCli(['classify', target], { timeoutMs: 30000 });
    if (!cls.data || cls.data.status !== 'success') throw new Error('识别目标类型失败: ' + (cls.data?.message || cls.stderr.slice(0, 200)));
    const t = String(cls.data.type || '').toLowerCase();
    type = t === 'user' ? 'up' : t;
  }

  const args = [];
  let label = '';
  if (type === 'video') {
    args.push('digest', target);
    addCommentArgs(args, o); addVideoExtras(args, o);
    if (o.output) args.push('--output', o.output);
    label = `视频 · ${target}`;
  } else if (type === 'dynamic') {
    args.push('dynamic', target);
    addCommentArgs(args, o);
    if (o.output) args.push('--output', o.output);
    label = `动态 · ${target}`;
  } else if (type === 'article') {
    args.push('article', target, '--content-mode', o.articleMode);
    addCommentArgs(args, o);
    if (o.output) args.push('--output', o.output);
    label = `专栏 · ${target}`;
  } else if (type === 'keyword') {
    args.push('search', target, '--count', String(o.keywordCount), '--order', o.keywordOrder);
    addCommentArgs(args, o); addVideoExtras(args, o);
    if (o.output) args.push('--output-dir', o.output);
    label = `关键词 · ${target}`;
  } else if (type === 'up') {
    if (o.upScope === 'space') {
      args.push('space', target, '--count', String(o.upCount));
      addCommentArgs(args, o);
      if (o.output) args.push('--output-dir', o.output);
      label = `UP主动态 · ${target}`;
    } else if (o.upScope === 'articles') {
      args.push('articles', target, '--max', String(o.upCount), '--content-mode', o.articleMode);
      addCommentArgs(args, o);
      if (o.output) args.push('--output-dir', o.output);
      label = `UP主专栏 · ${target}`;
    } else {
      args.push('user-videos', target, '--max-videos', String(o.upCount));
      addCommentArgs(args, o); addVideoExtras(args, o);
      if (o.output) args.push('--output-dir', o.output);
      label = `UP主投稿视频 · ${target}`;
    }
  } else {
    throw new Error('无法识别的目标类型: ' + type);
  }
  return { args, label, kind: 'scrape', type };
}

async function buildAnalysisJob(state, body) {
  const kind = String(body.kind || '');
  if (kind === 'footprint') {
    const targetUser = String(body.targetUser || '').trim();
    const scopeKind = strIn(body.scopeKind, 'videos', ['videos', 'keyword', 'up']);
    const scopeValue = String(body.scopeValue || '').trim();
    if (!targetUser) throw Object.assign(new Error('目标账号不能为空'), { statusCode: 400 });
    if (!scopeValue) throw Object.assign(new Error('扫描范围内容不能为空'), { statusCode: 400 });
    const maxVideos = intIn(body.maxVideos, 10, 1, 50);
    const args = ['footprint', targetUser, '--scope-kind', scopeKind, '--scope-value', scopeValue,
      '--max-videos', String(maxVideos), '--comment-mode', 'all_100'];
    if (body.output) args.push('--output', String(body.output));
    return { args, label: `账号足迹 · ${targetUser}`, kind: 'footprint', type: 'footprint' };
  }
  if (kind === 'duplicates') {
    const videos = String(body.videos || '').trim();
    const keyword = String(body.keyword || '').trim();
    if (!videos && !keyword) throw Object.assign(new Error('请填写视频列表或关键词'), { statusCode: 400 });
    const args = ['duplicates'];
    if (videos) args.push('--videos', videos);
    if (keyword) args.push('--keyword', keyword, '--count', String(intIn(body.count, 5, 2, 10)));
    args.push('--min-len', String(intIn(body.minLen, 6, 1, 100)));
    args.push('--threshold', String(Math.max(0.1, Math.min(1, Number(body.threshold) || 0.85))));
    if (body.includeNear === false) args.push('--no-near');
    args.push('--comment-mode', 'all_100');
    if (body.output) args.push('--output', String(body.output));
    return { args, label: `雷同评论 · ${videos ? videos.split(/[\n,，]+/)[0].trim() : keyword}`, kind: 'duplicates', type: 'duplicates' };
  }
  throw Object.assign(new Error('未知任务类型: ' + kind), { statusCode: 400 });
}

// ---------------------------------------------------------------------------
// HTTP helpers + handler
// ---------------------------------------------------------------------------

function sendJson(res, code, obj) {
  if (res.writableEnded) return;
  res.writeHead(code, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
  });
  res.end(JSON.stringify(obj));
}

function readBody(req, max = 2 * 1024 * 1024) {
  return new Promise((resolvePromise, reject) => {
    const chunks = [];
    let total = 0;
    req.on('data', (d) => {
      total += d.length;
      if (total > max) { reject(new Error('request body too large')); try { req.destroy(); } catch { /* */ } return; }
      chunks.push(d);
    });
    req.on('end', () => resolvePromise(Buffer.concat(chunks).toString('utf-8')));
    req.on('error', reject);
  });
}

async function readJsonBody(req) {
  const t = await readBody(req);
  if (!t.trim()) return {};
  try { return JSON.parse(t); } catch { throw Object.assign(new Error('请求体不是合法 JSON'), { statusCode: 400 }); }
}

function sameOrigin(req) {
  const origin = req.headers && req.headers.origin;
  if (!origin) return true;
  try {
    const u = new URL(origin);
    const host = String((req.headers && req.headers.host) || '');
    return u.host.toLowerCase() === host.toLowerCase();
  } catch { return false; }
}

const OK = (data) => ({ ok: true, ...(data && typeof data === 'object' ? data : { data }) });

async function handleAccount(req, res, path, method) {
  if (path === '/account/status' && method === 'GET') {
    const r = await runCli(['account', 'status'], { timeoutMs: 30000 });
    if (!r.data) return sendJson(res, 502, { ok: false, error: 'account status failed: ' + r.stderr.slice(-300) });
    return sendJson(res, 200, OK(r.data));
  }
  if (path === '/account/qr' && method === 'POST') {
    const r = await runCli(['account', 'qr-start'], { timeoutMs: 30000 });
    if (!r.data) return sendJson(res, 502, { ok: false, error: 'qr start failed: ' + r.stderr.slice(-300) });
    return sendJson(res, 200, OK(r.data));
  }
  if (path === '/account/qr/poll' && method === 'POST') {
    const b = await readJsonBody(req);
    const key = String(b.key || '').trim();
    if (!key) return sendJson(res, 400, { ok: false, error: '缺少 key' });
    const r = await runCli(['account', 'qr-poll', '--key', key], { timeoutMs: 30000 });
    if (!r.data) return sendJson(res, 502, { ok: false, error: 'qr poll failed: ' + r.stderr.slice(-300) });
    return sendJson(res, 200, OK(r.data));
  }
  if (path === '/account/logout' && method === 'POST') {
    const r = await runCli(['account', 'logout'], { timeoutMs: 40000 });
    if (!r.data) return sendJson(res, 502, { ok: false, error: 'logout failed: ' + r.stderr.slice(-300) });
    return sendJson(res, 200, OK(r.data));
  }
  if (path === '/account/import' && method === 'POST') {
    const b = await readJsonBody(req);
    const cookie = String(b.cookie || '').trim();
    if (!cookie) return sendJson(res, 400, { ok: false, error: '请粘贴 Cookie' });
    const r = await runCli(['account', 'import'], { input: JSON.stringify({ cookie }), timeoutMs: 30000 });
    if (!r.data) return sendJson(res, 502, { ok: false, error: 'import failed: ' + r.stderr.slice(-300) });
    return sendJson(res, 200, OK(r.data));
  }
  return sendJson(res, 404, { ok: false, error: 'unknown account endpoint' });
}

async function handleRequest(state, req, res) {
  if (!sameOrigin(req)) return sendJson(res, 403, { ok: false, error: 'cross-origin request rejected' });
  const u = new URL(req.url || '/', 'http://127.0.0.1');
  const path = u.pathname.slice(API.length) || '/';
  const method = (req.method || 'GET').toUpperCase();

  if (path === '/prefs' && method === 'GET') return sendJson(res, 200, { ok: true, prefs: readPrefs(), defaults: DEFAULT_PREFS, defaultOutputDir: DEFAULT_OUTPUT_DIR });
  if (path === '/prefs' && method === 'POST') {
    const b = await readJsonBody(req);
    return sendJson(res, 200, { ok: true, prefs: writePrefs(b) });
  }
  if (path === '/jobs/current' && method === 'GET') {
    return sendJson(res, 200, { ok: true, job: snapshotJob(state.job) });
  }
  if (path === '/jobs/cancel' && method === 'POST') {
    const j = state.job;
    if (j && j.status === 'running' && j.proc) {
      j.cancelRequested = true;
      try { j.proc.kill(); } catch { /* ignore */ }
      return sendJson(res, 200, { ok: true, job: snapshotJob(j) });
    }
    return sendJson(res, 200, { ok: true, job: snapshotJob(j) });
  }
  if (path === '/jobs' && method === 'POST') {
    const existing = state.job;
    if (existing && existing.status === 'running') {
      return sendJson(res, 409, { ok: false, error: '已有任务在运行，请等待或取消' });
    }
    const body = await readJsonBody(req);
    let spec;
    if (body.kind === 'footprint' || body.kind === 'duplicates') spec = await buildAnalysisJob(state, body);
    else spec = await buildScrapeJob(state, body);
    const job = startJob(state, spec.args, spec.label, spec.kind);
    return sendJson(res, 200, { ok: true, job: snapshotJob(job), command: spec.args.slice(0, 3).join(' ') });
  }
  if (path.startsWith('/account/')) return handleAccount(req, res, path, method);
  if (path === '/classify' && method === 'POST') {
    const b = await readJsonBody(req);
    const r = await runCli(['classify', String(b.target || '')], { timeoutMs: 15000 });
    return sendJson(res, 200, r.data ? OK(r.data) : { ok: false, error: 'classify failed' });
  }
  return sendJson(res, 404, { ok: false, error: 'not found: ' + path });
}

export function registerUiBridge(ctx) {
  const state = { job: null };
  ctx.inject(['webServer'], (scope) => {
    scope.effect(() => {
      const dispose = scope.webServer.register({
        kind: 'prefix',
        path: API,
        handler: async (req, res) => {
          try {
            await handleRequest(state, req, res);
          } catch (e) {
            try { sendJson(res, e && e.statusCode ? e.statusCode : 500, { ok: false, error: String((e && e.message) || e) }); } catch { /* */ }
          }
        },
      });
      return () => { try { dispose && dispose(); } catch { /* */ } };
    });
    scope.effect(() => () => {
      try { if (state.job && state.job.proc) state.job.proc.kill(); } catch { /* */ }
    });
  });
}
