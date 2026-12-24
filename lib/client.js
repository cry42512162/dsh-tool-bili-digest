window.__ModuleLoader__.load({
  id: 'dsh-tool-bili-digest',
  factory: (require) => {
    var module = { exports: {} };
    var exports = module.exports;
    const React = require('react');
    const h = React.createElement;
    const { useState, useEffect, useRef, useCallback } = React;

    const API = '/dsh-bili-digest/api';
    const PANEL = 'bili-digest';
    const ORDER = 21;
    const DEFAULT_OUTPUT_DIR = '默认输出目录';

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
    const TYPE_OPTIONS = [
      ['auto', '自动识别'], ['video', '视频'], ['dynamic', '动态'],
      ['article', '专栏'], ['up', 'UP主'], ['keyword', '关键词'],
    ];
    const TYPE_LABEL = {
      auto: '自动识别', video: '视频', dynamic: '动态', article: '专栏',
      up: 'UP主', keyword: '关键词',
    };
    const COMMENT_MODES = [
      ['hot_60', '热门 60%', '热门前 60%，快速聚焦'],
      ['all_100', '全量', '全部主楼，四路并集防漏'],
      ['custom', '自定义', '只取指定数量的主楼'],
    ];
    const ARTICLE_MODES = [
      ['body', '仅专栏正文', '只抓正文与配图，不抓评论'],
      ['both', '专栏正文 + 评论', '正文 + 全部楼中楼评论'],
      ['comments', '仅评论', '保留标题/作者/数据，不抓正文'],
    ];
    const UP_SCOPES = [
      ['space', '最新动态'],
      ['videos', '最新投稿视频'],
      ['articles', '专栏'],
    ];
    const KEYWORD_ORDERS = [
      ['totalrank', '综合排序'], ['click', '最多播放'],
      ['pubdate', '最新发布'], ['dm', '弹幕最多'],
    ];

    // -----------------------------------------------------------------
    // API 小工具
    // -----------------------------------------------------------------
    async function apiGet(path) {
      const r = await fetch(API + path, { cache: 'no-store' });
      let d = null;
      try { d = await r.json(); } catch { /* ignore */ }
      if (!r.ok) throw new Error((d && (d.error || d.message)) || ('HTTP ' + r.status));
      return d || {};
    }
    async function apiPost(path, body) {
      const r = await fetch(API + path, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(body || {}),
      });
      let d = null;
      try { d = await r.json(); } catch { /* ignore */ }
      if (!r.ok) throw new Error((d && (d.error || d.message)) || ('HTTP ' + r.status));
      return d || {};
    }

    function classifyTarget(t) {
      t = String(t || '').trim();
      if (/BV[0-9A-Za-z]{10}/i.test(t)) return 'video';
      if (/\/video\//i.test(t)) return 'video';
      if (/(?:^|[^a-z])av\d{1,12}/i.test(t)) return 'video';
      if (t.indexOf('space.bilibili.com') >= 0) return 'up';
      if (/\/read\/cv\d+/i.test(t) || /(?:^|\s)cv\d+/i.test(t)) return 'article';
      if (t.indexOf('t.bilibili.com') >= 0 || t.indexOf('/opus/') >= 0) return 'dynamic';
      if (/^\d{15,25}$/.test(t)) return 'dynamic';
      if (/^\d{5,14}$/.test(t)) return 'up';
      return 'keyword';
    }

    function fmtTime(ts) {
      try {
        const d = new Date(ts);
        const p = (n) => String(n).padStart(2, '0');
        return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
      } catch { return ''; }
    }
    const wait = (ms) => new Promise((res) => setTimeout(res, ms));

    async function copyText(text) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch {
        try {
          const ta = document.createElement('textarea');
          ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
          document.body.appendChild(ta); ta.select();
          const ok = document.execCommand('copy');
          document.body.removeChild(ta);
          return ok;
        } catch { return false; }
      }
    }

    // -----------------------------------------------------------------
    // 图标
    // -----------------------------------------------------------------
    function PanelIcon(props) {
      const s = (props && props.size) || 18;
      return h('svg', {
        width: s, height: s, viewBox: '0 0 24 24', fill: 'none',
        stroke: 'currentColor', strokeWidth: 1.6, strokeLinecap: 'round', strokeLinejoin: 'round',
        'aria-hidden': true, focusable: false,
      },
        h('rect', { x: 3, y: 8, width: 18, height: 11, rx: 2.4 }),
        h('path', { d: 'M8.5 4.5 12 8l3.5-3.5' }),
        h('path', { d: 'M8 12.2h3.4M13.2 12.2h2.8' }),
        h('path', { d: 'M8 15.2h8' }),
      );
    }

    // -----------------------------------------------------------------
    // 小组件
    // -----------------------------------------------------------------
    function Card(props) {
      return h('section', { className: 'bdg-card' },
        h('div', { className: 'bdg-card-head' },
          h('div', { className: 'bdg-card-title' },
            props.num ? h('span', { className: 'bdg-num' }, props.num) : null,
            h('span', null, props.title),
            props.right || null,
          ),
          props.desc ? h('div', { className: 'bdg-card-desc' }, props.desc) : null,
        ),
        props.children,
      );
    }

    function Seg(props) {
      return h('div', { className: 'bdg-seg', role: 'radiogroup', 'aria-label': props.ariaLabel || '' },
        (props.options || []).map((op) =>
          h('button', {
            key: op[0], type: 'button', role: 'radio',
            'aria-checked': props.value === op[0],
            className: 'bdg-seg-btn' + (props.value === op[0] ? ' on' : ''),
            onClick: () => props.onChange(op[0]),
          }, op[1])
        )
      );
    }

    function RadioCards(props) {
      return h('div', { className: 'bdg-radio-cards' },
        (props.options || []).map((op) =>
          h('button', {
            key: op[0], type: 'button', role: 'radio',
            'aria-checked': props.value === op[0],
            className: 'bdg-radio-card' + (props.value === op[0] ? ' on' : ''),
            onClick: () => props.onChange(op[0]),
          },
            h('span', { className: 'bdg-radio-dot' }),
            h('span', { className: 'bdg-radio-text' },
              h('b', null, op[1]),
              h('small', null, op[2]),
            ),
          )
        )
      );
    }

    function CheckRow(props) {
      return h('button', {
        type: 'button', role: 'switch', 'aria-checked': !!props.checked,
        className: 'bdg-check' + (props.checked ? ' on' : ''),
        onClick: () => props.onChange(!props.checked),
      },
        h('span', { className: 'bdg-check-box' }, props.checked ? '✓' : ''),
        h('span', { className: 'bdg-check-text' }, props.label),
        props.hint ? h('small', { className: 'bdg-check-hint' }, props.hint) : null,
      );
    }

    function CopyRow(props) {
      const [copied, setCopied] = useState(false);
      return h('div', { className: 'bdg-file-row' },
        props.label ? h('span', { className: 'bdg-file-label' }, props.label) : null,
        h('code', { className: 'bdg-file-path', title: props.path }, props.path),
        h('button', { type: 'button', className: 'bdg-btn bdg-btn-ghost bdg-btn-s',
          onClick: async () => { const ok = await copyText(props.path); setCopied(ok); setTimeout(() => setCopied(false), 1200); } },
          copied ? '已复制' : '复制'),
      );
    }

    // -----------------------------------------------------------------
    // 登录面板（扫码 / 手动粘贴兜底）
    // -----------------------------------------------------------------
    function LoginPanel(props) {
      const { onSuccess, onClose } = props;
      const cb = useRef({ onSuccess, onClose });
      cb.current = { onSuccess, onClose };
      const [qr, setQr] = useState(null);
      const [stage, setStage] = useState('loading');
      const [message, setMessage] = useState('');
      const [expiresAt, setExpiresAt] = useState(0);
      const [now, setNow] = useState(Date.now());
      const [manual, setManual] = useState('');
      const [manualBusy, setManualBusy] = useState(false);
      const [manualMsg, setManualMsg] = useState('');
      const alive = useRef(true);

      const start = useCallback(async () => {
        setStage('loading'); setMessage('');
        try {
          const d = await apiPost('/account/qr', {});
          if (!alive.current) return;
          if (d.status !== 'success' || !d.qr_key) {
            setStage('error');
            setMessage(d.message || '获取二维码失败');
            return;
          }
          setQr({ key: d.qr_key, url: d.url || '', png: d.png_base64 || '' });
          setStage('waiting');
          setExpiresAt(Date.now() + (Number(d.expires_in) || 180) * 1000);
        } catch (e) {
          if (alive.current) { setStage('error'); setMessage(String(e.message || e)); }
        }
      }, []);

      useEffect(() => {
        alive.current = true;
        start();
        return () => { alive.current = false; };
      }, [start]);

      useEffect(() => {
        if (!expiresAt) return;
        const t = setInterval(() => setNow(Date.now()), 1000);
        return () => clearInterval(t);
      }, [expiresAt]);

      useEffect(() => {
        if (!qr || !qr.key) return;
        let dead = false;
        let timer = null;
        const poll = async () => {
          if (dead) return;
          try {
            const d = await apiPost('/account/qr/poll', { key: qr.key });
            if (dead) return;
            if (d.status === 'success') {
              setStage('success');
              setMessage('登录成功' + (d.uname ? '：' + d.uname : ''));
              try { cb.current.onSuccess(d); } catch { /* ignore */ }
              setTimeout(() => { if (!dead) { try { cb.current.onClose(); } catch { /* ignore */ } } }, 1000);
              return;
            }
            if (d.status === 'expired') {
              setStage('expired');
              setMessage('二维码已过期，正在刷新…');
              setTimeout(() => { if (!dead) start(); }, 700);
              return;
            }
            if (d.status === 'scanned') { setStage('scanned'); setMessage(''); }
            else if (d.status === 'waiting') { setStage((s) => s === 'scanned' ? 'scanned' : 'waiting'); }
            else {
              setStage('error');
              setMessage(d.message || '二维码状态异常');
              timer = setTimeout(poll, 2200);
              return;
            }
            timer = setTimeout(poll, 1600);
          } catch (e) {
            if (dead) return;
            setMessage(String(e.message || e));
            timer = setTimeout(poll, 2500);
          }
        };
        timer = setTimeout(poll, 600);
        return () => { dead = true; if (timer) clearTimeout(timer); };
      }, [qr && qr.key, start]);

      const doImport = async () => {
        if (!manual.trim() || manualBusy) return;
        setManualBusy(true); setManualMsg('');
        try {
          const d = await apiPost('/account/import', { cookie: manual.trim() });
          if (d.status === 'success') {
            setManualMsg('登录成功：' + (d.uname || d.mid || ''));
            try { cb.current.onSuccess(d); } catch { /* ignore */ }
            setTimeout(() => { try { cb.current.onClose(); } catch { /* ignore */ } }, 800);
          } else {
            setManualMsg(d.message || 'Cookie 无效或已过期');
          }
        } catch (e) { setManualMsg(String(e.message || e)); }
        finally { setManualBusy(false); }
      };

      const left = expiresAt ? Math.max(0, Math.round((expiresAt - now) / 1000)) : 0;
      let stageText = '正在获取二维码…';
      if (stage === 'waiting') stageText = `请用哔哩哔哩 App 扫码登录${left ? `（${left}s）` : ''}`;
      else if (stage === 'scanned') stageText = '已扫码，请在手机上确认登录';
      else if (stage === 'expired') stageText = '二维码已过期，正在刷新…';
      else if (stage === 'success') stageText = message || '登录成功';
      else if (stage === 'error') stageText = '登录失败：' + (message || '未知错误');

      return h('section', { className: 'bdg-card bdg-login-card' },
        h('div', { className: 'bdg-card-head bdg-row-between' },
          h('div', { className: 'bdg-card-title' }, '登录 B站账号'),
          h('button', { type: 'button', className: 'bdg-btn bdg-btn-ghost bdg-btn-s', onClick: onClose }, '关闭'),
        ),
        h('p', { className: 'bdg-card-desc' }, '扫码登录后写入与 CLI / 旧桌面版共用的凭据；登录态能读取官方 AI 总结、完整字幕，评论抓取也更稳。'),
        h('div', { className: 'bdg-login-grid' },
          h('div', { className: 'bdg-qr-box' },
            qr && qr.png
              ? h('img', { className: 'bdg-qr-img', alt: 'B站登录二维码', src: 'data:image/png;base64,' + qr.png })
              : h('div', { className: 'bdg-qr-missing' }, qr ? '无法生成二维码图片，请复制右侧链接用手机打开' : '二维码加载中…'),
          ),
          h('div', { className: 'bdg-login-side' },
            h('div', { className: 'bdg-login-stage ' + stage }, stageText),
            h('div', { className: 'bdg-btn-row' },
              h('button', { type: 'button', className: 'bdg-btn bdg-btn-ghost bdg-btn-s', onClick: start }, '刷新二维码'),
              qr && qr.url ? h('button', { type: 'button', className: 'bdg-btn bdg-btn-ghost bdg-btn-s',
                onClick: async () => { await copyText(qr.url); setMessage('链接已复制'); } }, '复制链接') : null,
            ),
            qr && qr.url ? h('input', { className: 'bdg-input bdg-input-s', readOnly: true, value: qr.url }) : null,
            h('p', { className: 'bdg-hint' }, '二维码有效期约 3 分钟，过期会自动刷新。'),
            h('details', { className: 'bdg-details' },
              h('summary', null, '手动粘贴 Cookie（兜底）'),
              h('textarea', { className: 'bdg-textarea', rows: 3, placeholder: 'SESSDATA=xxxx; bili_jct=xxxx; DedeUserID=xxxx …',
                value: manual, onChange: (e) => setManual(e.target.value) }),
              h('div', { className: 'bdg-btn-row' },
                h('button', { type: 'button', className: 'bdg-btn bdg-btn-ghost bdg-btn-s', disabled: manualBusy, onClick: doImport },
                  manualBusy ? '验证中…' : '验证并保存'),
                manualMsg ? h('span', { className: 'bdg-hint' }, manualMsg) : null,
              ),
            ),
          ),
        ),
      );
    }

    // -----------------------------------------------------------------
    // 任务面板
    // -----------------------------------------------------------------
    function JobPanel(props) {
      const { job, onCancel } = props;
      if (!job) return null;
      const running = job.status === 'running' || job.status === 'cancelling';
      const res = job.result || {};
      const statusLabel = { running: '进行中', cancelling: '取消中', success: '完成', error: '失败', cancelled: '已取消' }[job.status] || job.status;
      const pct = job.progress && job.progress.total
        ? Math.max(0, Math.min(100, Math.round((job.progress.current / job.progress.total) * 100))) : null;
      const files = [];
      if (res.output_file) files.push(['输出文件', res.output_file]);
      if (res.index_file) files.push(['总览索引', res.index_file]);
      if (res.output_directory) files.push(['保存目录', res.output_directory]);
      if (res.comments_json_file) files.push(['评论 JSON', res.comments_json_file]);
      if (res.json_file) files.push(['分析 JSON', res.json_file]);
      if (res.danmaku_detail_file) files.push(['弹幕明细', res.danmaku_detail_file]);
      // 粗粒度摘要数字
      const nums = [];
      if (res.processed_count != null) nums.push(`处理 ${res.processed_count} 个`);
      if (res.comment_count != null) nums.push(`评论 ${res.comment_count} 条`);
      if (res.has_danmaku) nums.push(`弹幕 ${res.danmaku_fetched || 0} 条`);
      if (res.hit_comments_count != null) nums.push(`命中 ${res.hit_comments_count} 条`);
      if (res.comments_analyzed != null) nums.push(`分析评论 ${res.comments_analyzed} 条 · 雷同组 ${res.total_group_count || 0} 个`);
      if (res.scanned_videos_count != null) nums.push(`扫描 ${res.scanned_videos_count} 个视频`);
      if (res.videos_scanned != null) nums.push(`扫描 ${res.videos_scanned} 个视频`);

      return h('section', { className: 'bdg-card bdg-job' },
        h('div', { className: 'bdg-card-head bdg-row-between' },
          h('div', { className: 'bdg-card-title' },
            h('span', { className: 'bdg-num' }, '▶'),
            h('span', null, '运行状态'),
            h('span', { className: 'bdg-job-label' }, job.label || ''),
          ),
          h('div', { className: 'bdg-btn-row' },
            running && job.status !== 'cancelling'
              ? h('button', { type: 'button', className: 'bdg-btn bdg-btn-ghost bdg-btn-s', onClick: onCancel }, '取消任务')
              : null,
            h('span', { className: 'bdg-status ' + job.status }, statusLabel),
          ),
        ),
        running ? h('div', { className: 'bdg-progress-wrap' },
          h('div', { className: 'bdg-progress' },
            h('div', { className: pct !== null ? 'bdg-progress-bar' : 'bdg-progress-bar bdg-indet', style: { width: pct !== null ? pct + '%' : '35%' } }),
          ),
          h('div', { className: 'bdg-progress-text' },
            job.progress ? `${job.progress.current} / ${job.progress.total}` : '正在运行…（日志见下）'),
        ) : null,
        job.error ? h('div', { className: 'bdg-error' }, job.error) : null,
        job.status === 'cancelled' ? h('div', { className: 'bdg-hint' }, '任务已取消。') : null,
        nums.length ? h('div', { className: 'bdg-job-nums' }, nums.join(' ｜ ')) : null,
        files.map(([label, p]) => h(CopyRow, { key: label + p, label, path: p })),
        res.markdown_preview ? h('details', { className: 'bdg-details', open: true },
          h('summary', null, '结果预览'),
          h('pre', { className: 'bdg-preview' }, res.markdown_preview),
        ) : null,
        h('details', { className: 'bdg-details', open: running },
          h('summary', null, `运行日志（${(job.logs || []).length} 行）`),
          h('pre', { className: 'bdg-log' }, (job.logs || []).join('\n') || '（暂无日志）'),
        ),
      );
    }

    // -----------------------------------------------------------------
    // 主组件
    // -----------------------------------------------------------------
    function App() {
      const [prefs, setPrefs] = useState({ ...DEFAULT_PREFS });
      const [prefsLoaded, setPrefsLoaded] = useState(false);
      const [defaultOutput, setDefaultOutput] = useState(DEFAULT_OUTPUT_DIR);
      const [account, setAccount] = useState({ loading: true, is_login: false });
      const [loginOpen, setLoginOpen] = useState(false);
      const [confirmLogout, setConfirmLogout] = useState(false);
      const [tab, setTab] = useState('scrape');
      const [target, setTarget] = useState('');
      const [targetType, setTargetType] = useState('auto');
      const [job, setJob] = useState(null);
      const [starting, setStarting] = useState(false);
      const [formErr, setFormErr] = useState('');
      const [toast, setToast] = useState('');

      // 账号足迹
      const [fpUser, setFpUser] = useState('');
      const [fpKind, setFpKind] = useState('videos');
      const [fpValue, setFpValue] = useState('');
      const [fpMax, setFpMax] = useState(10);
      // 雷同评论
      const [dupSource, setDupSource] = useState('videos');
      const [dupVideos, setDupVideos] = useState('');
      const [dupKeyword, setDupKeyword] = useState('');
      const [dupCount, setDupCount] = useState(5);
      const [dupMinLen, setDupMinLen] = useState(6);
      const [dupThreshold, setDupThreshold] = useState(0.85);
      const [dupNear, setDupNear] = useState(true);

      const refreshAccount = useCallback(async () => {
        setAccount((a) => ({ ...a, loading: true }));
        try {
          const d = await apiGet('/account/status');
          setAccount({
            loading: false, is_login: !!d.is_login, uname: d.uname || '',
            mid: d.mid || 0, face: d.face || '', has_cookie: !!d.has_cookie,
            error: d.error || '',
          });
        } catch (e) {
          setAccount({ loading: false, is_login: false, error: String(e.message || e) });
        }
      }, []);

      useEffect(() => {
        let dead = false;
        (async () => {
          try {
            const p = await apiGet('/prefs');
            if (dead) return;
            setPrefs({ ...DEFAULT_PREFS, ...(p.prefs || {}) });
            setDefaultOutput(p.defaultOutputDir || DEFAULT_OUTPUT_DIR);
            setPrefsLoaded(true);
          } catch (e) { if (!dead) { setFormErr(String(e.message || e)); setPrefsLoaded(true); } }
        })();
        refreshAccount();
        return () => { dead = true; };
      }, [refreshAccount]);

      useEffect(() => {
        if (!prefsLoaded) return;
        const t = setTimeout(() => { apiPost('/prefs', prefs).catch(() => {}); }, 500);
        return () => clearTimeout(t);
      }, [prefs, prefsLoaded]);

      useEffect(() => {
        if (!prefsLoaded) return;
        let dead = false;
        const loadJob = async () => {
          try {
            const d = await apiGet('/jobs/current');
            if (!dead) setJob(d.job || null);
          } catch { /* ignore polling errors */ }
        };
        loadJob();
        const t = setInterval(loadJob, 1800);
        return () => { dead = true; clearInterval(t); };
      }, [prefsLoaded]);

      const effectiveType = targetType === 'auto'
        ? (target.trim() ? classifyTarget(target) : 'video')
        : targetType;
      const isVideoLike = effectiveType === 'video' && targetType !== 'keyword'
        ? true
        : (effectiveType === 'keyword' || (effectiveType === 'up' && prefs.upScope === 'videos'));
      const showArticle = effectiveType === 'article' || (effectiveType === 'up' && prefs.upScope === 'articles');
      const showUp = effectiveType === 'up';
      const showKeyword = effectiveType === 'keyword';
      const commentsOff = showArticle && prefs.articleMode === 'body';
      const isRunning = !!(job && (job.status === 'running' || job.status === 'cancelling'));
      const nScope = (showUp || showKeyword) ? 3 : null;
      const nArticle = showArticle ? (nScope ? 4 : 3) : null;
      const nComments = showArticle ? ((nScope ? 4 : 3) + 1) : (nScope ? 4 : 3);

      const setP = (patch) => setPrefs((p) => ({ ...p, ...patch }));
      const notify = (msg) => { setToast(msg); setTimeout(() => setToast(''), 1600); };

      const doLoginSuccess = (d) => {
        setAccount({
          loading: false, is_login: true, uname: d.uname || '',
          mid: d.mid || 0, face: d.face || '', has_cookie: true, error: '',
        });
        notify('登录成功');
      };

      const doLogout = async () => {
        setConfirmLogout(false);
        try {
          await apiPost('/account/logout', {});
          await refreshAccount();
          notify('已退出登录');
        } catch (e) { setFormErr(String(e.message || e)); }
      };

      const runScrape = async () => {
        if (!target.trim()) { setFormErr('请先填要抓取的目标'); return; }
        if (isRunning) return;
        setFormErr(''); setStarting(true);
        try {
          await apiPost('/prefs', prefs);
          const d = await apiPost('/jobs', {
            kind: 'scrape', target: target.trim(), targetType,
            options: { ...prefs, output: String(prefs.output || '').trim() },
          });
          setJob(d.job || null);
        } catch (e) { setFormErr(String(e.message || e)); }
        finally { setStarting(false); }
      };

      const runFootprint = async () => {
        if (!fpUser.trim()) { setFormErr('请填目标账号（UID 或昵称）'); return; }
        if (!fpValue.trim()) { setFormErr('请填扫描范围内容'); return; }
        if (isRunning) return;
        setFormErr(''); setStarting(true);
        try {
          await apiPost('/prefs', prefs);
          const d = await apiPost('/jobs', {
            kind: 'footprint', targetUser: fpUser.trim(), scopeKind: fpKind,
            scopeValue: fpValue.trim(), maxVideos: fpMax, output: String(prefs.output || '').trim(),
          });
          setJob(d.job || null);
        } catch (e) { setFormErr(String(e.message || e)); }
        finally { setStarting(false); }
      };

      const runDuplicates = async () => {
        if (dupSource === 'videos' && !dupVideos.trim()) { setFormErr('请填视频列表（至少 2 个 BV 号/链接）'); return; }
        if (dupSource === 'keyword' && !dupKeyword.trim()) { setFormErr('请填关键词'); return; }
        if (isRunning) return;
        setFormErr(''); setStarting(true);
        try {
          await apiPost('/prefs', prefs);
          const d = await apiPost('/jobs', {
            kind: 'duplicates',
            videos: dupSource === 'videos' ? dupVideos.trim() : '',
            keyword: dupSource === 'keyword' ? dupKeyword.trim() : '',
            count: dupCount, minLen: dupMinLen, threshold: dupThreshold,
            includeNear: dupNear, output: String(prefs.output || '').trim(),
          });
          setJob(d.job || null);
        } catch (e) { setFormErr(String(e.message || e)); }
        finally { setStarting(false); }
      };

      const cancelJob = async () => {
        try { const d = await apiPost('/jobs/cancel', {}); setJob(d.job || job); } catch (e) { setFormErr(String(e.message || e)); }
      };

      // ----------------------- 页头 / 账号 -----------------------
      const header = h('div', { className: 'bdg-head' },
        h('div', null,
          h('h1', { className: 'bdg-h1' }, 'B站抓取'),
          h('div', { className: 'bdg-sub' }, 'bili-digest · 视频 / 专栏 / 动态 / 评论树 / 弹幕'),
        ),
        h('div', { className: 'bdg-acct' },
          account.loading
            ? h('span', { className: 'bdg-chip' }, '读取登录态…')
            : (account.is_login
              ? h(React.Fragment, null,
                account.face ? h('img', { className: 'bdg-avatar', src: account.face, alt: '' }) : null,
                h('span', { className: 'bdg-chip bdg-acct-chip' },
                  h('b', null, account.uname || ('UID ' + account.mid)),
                  h('small', null, ' UID ' + account.mid + ' · 已登录')),
                h('button', { type: 'button', className: 'bdg-btn bdg-btn-ghost bdg-btn-s', onClick: () => setLoginOpen((v) => !v) }, '切换账号'),
                confirmLogout
                  ? h(React.Fragment, null,
                    h('button', { type: 'button', className: 'bdg-btn bdg-btn-danger bdg-btn-s', onClick: doLogout }, '确认退出'),
                    h('button', { type: 'button', className: 'bdg-btn bdg-btn-ghost bdg-btn-s', onClick: () => setConfirmLogout(false) }, '取消'),
                  )
                  : h('button', { type: 'button', className: 'bdg-btn bdg-btn-ghost bdg-btn-s', onClick: () => setConfirmLogout(true) }, '退出登录'),
              )
              : h(React.Fragment, null,
                h('span', { className: 'bdg-chip bdg-chip-warn' }, '未登录 · 游客权限'),
                h('button', { type: 'button', className: 'bdg-btn bdg-btn-primary bdg-btn-s', onClick: () => setLoginOpen(true) }, '扫码登录'),
              )
            ),
        ),
      );

      const loginPanel = loginOpen
        ? h(LoginPanel, { onSuccess: doLoginSuccess, onClose: () => setLoginOpen(false) })
        : null;

      const tabs = h('div', { className: 'bdg-tabs', role: 'tablist' },
        [['scrape', '抓取'], ['footprint', '账号足迹'], ['duplicates', '雷同评论']].map(([k, label]) =>
          h('button', {
            key: k, type: 'button', role: 'tab', 'aria-selected': tab === k,
            className: 'bdg-tab' + (tab === k ? ' active' : ''),
            onClick: () => { setTab(k); setFormErr(''); },
          }, label)
        ),
      );

      // ----------------------- 抓取页 -----------------------
      const scrapeView = h('div', null,
        h(Card, { num: '1', title: '目标',
          desc: '粘贴 BV / 视频链接 / 动态 / 专栏 cv / UP 主空间（UID）/ 关键词。类型自动识别，也可以手动指定。' },
          h('div', { className: 'bdg-target-row' },
            h('input', { className: 'bdg-input bdg-input-lg', value: target,
              placeholder: 'BV1… / https://… / space.bilibili.com/… / 关键词',
              onChange: (e) => { setTarget(e.target.value); setFormErr(''); } }),
            h('select', { className: 'bdg-select bdg-select-type', value: targetType,
              onChange: (e) => setTargetType(e.target.value), 'aria-label': '目标类型' },
              TYPE_OPTIONS.map(([v, l]) => h('option', { key: v, value: v }, l)),
            ),
          ),
          h('div', { className: 'bdg-hint' },
            targetType === 'auto'
              ? (target.trim() ? `自动识别为：${TYPE_LABEL[classifyTarget(target)]}` : '自动识别：等待输入')
              : `手动指定为：${TYPE_LABEL[targetType]}`),
        ),

        h(Card, { num: '2', title: '抓取内容',
          desc: isVideoLike ? '按需勾选；字幕 / AI 总结 / 弹幕只对视频目标有效。' : '当前目标没有可勾选的视频附加项。' },
          isVideoLike
            ? h('div', { className: 'bdg-checks' },
              h(CheckRow, { checked: prefs.includeAi, onChange: (v) => setP({ includeAi: v }), label: '官方 AI 总结', hint: '速览 + 分段大纲' }),
              h(CheckRow, { checked: prefs.includeSubtitles, onChange: (v) => setP({ includeSubtitles: v }), label: '视频字幕', hint: 'AI / CC 逐句字幕' }),
              h(CheckRow, { checked: prefs.includeDanmaku, onChange: (v) => setP({ includeDanmaku: v }), label: '高频弹幕 TOP10', hint: '精确次数 + 归一化合并数' }),
            )
            : h('div', { className: 'bdg-hint' }, '该类型包含正文/配图等基础内容；评论选项在下方。'),
        ),

        showUp ? h(Card, { num: '3', title: 'UP 主范围',
          desc: '选一种范围：最新动态（space）/ 最新投稿视频（逐个完整 digest）/ 专栏（可配专栏模式）。' },
          h('div', { className: 'bdg-inline' },
            h(Seg, { value: prefs.upScope, onChange: (v) => setP({ upScope: v }),
              options: UP_SCOPES, ariaLabel: 'UP主范围' }),
            h('label', { className: 'bdg-mini-field' },
              h('span', null, '数量'),
              h('input', { type: 'number', min: 1, max: 50, className: 'bdg-input bdg-input-s', value: prefs.upCount,
                onChange: (e) => setP({ upCount: Math.max(1, Math.min(50, Number(e.target.value) || 1)) }) }),
              h('small', null, prefs.upScope === 'space' ? '条动态' : prefs.upScope === 'articles' ? '篇专栏' : '个视频'),
            ),
          ),
        ) : null,

        showKeyword ? h(Card, { num: '3', title: '关键词范围',
          desc: '搜索结果里的前 N 个视频，按下面排序；支持逐视频抓取。' },
          h('div', { className: 'bdg-inline' },
            h('label', { className: 'bdg-mini-field' },
              h('span', null, '抓取视频数'),
              h('input', { type: 'number', min: 1, max: 10, className: 'bdg-input bdg-input-s', value: prefs.keywordCount,
                onChange: (e) => setP({ keywordCount: Math.max(1, Math.min(10, Number(e.target.value) || 1)) }) }),
            ),
            h('label', { className: 'bdg-mini-field bdg-mini-field-grow' },
              h('span', null, '排序'),
              h('select', { className: 'bdg-select', value: prefs.keywordOrder,
                onChange: (e) => setP({ keywordOrder: e.target.value }) },
                KEYWORD_ORDERS.map(([v, l]) => h('option', { key: v, value: v }, l))),
            ),
          ),
        ) : null,

        showArticle ? h(Card, { num: String(nArticle), title: '专栏抓取模式',
          desc: '三选一。仅评论时仍保留标题/作者/数据这层元信息，但不取正文与配图。' },
          h(RadioCards, { value: prefs.articleMode, onChange: (v) => setP({ articleMode: v }), options: ARTICLE_MODES }),
        ) : null,

        commentsOff ? null : h(Card, { num: String(nComments), title: '评论范围',
          desc: '楼中楼默认全部抓取（按 parent 关系树状输出）；主楼可选热门 / 全量 / 自定义数量。' },
          h('div', { className: 'bdg-row-gap' },
            h(Seg, { value: prefs.commentMode, onChange: (v) => setP({ commentMode: v }),
              options: COMMENT_MODES.map((x) => [x[0], x[1]]), ariaLabel: '评论模式' }),
            h('div', { className: 'bdg-hint' },
              COMMENT_MODES.filter((x) => x[0] === prefs.commentMode).map((x) => x[2]).join('')),
          ),
          prefs.commentMode === 'custom' ? h('label', { className: 'bdg-mini-field' },
            h('span', null, '主楼数量上限'),
            h('input', { type: 'number', min: 1, max: 1000, className: 'bdg-input bdg-input-s', value: prefs.maxComments,
              onChange: (e) => setP({ maxComments: Math.max(1, Math.min(1000, Number(e.target.value) || 20)) }) }),
            h('small', null, '条主楼'),
          ) : null,
          h('div', { className: 'bdg-pill-row' },
            h('span', { className: 'bdg-pill ok' }, '✓ 全部楼中楼已启用'),
            h('span', { className: 'bdg-pill ok' }, '✓ 按 parent 树状输出'),
            h('span', { className: 'bdg-pill' }, '✓ 评论 JSON 附件'),
          ),
        ),

        h('div', { className: 'bdg-output-row' },
          h('div', { className: 'bdg-output-label' }, '输出目录'),
          h('input', { className: 'bdg-input', value: prefs.output,
            placeholder: defaultOutput,
            onChange: (e) => setP({ output: e.target.value }) }),
          h('button', { type: 'button', className: 'bdg-btn bdg-btn-ghost bdg-btn-s', onClick: () => setP({ output: '' }) }, '用默认'),
        ),
        h('div', { className: 'bdg-hint' }, '留空则写入默认目录；自定义目录也用于账号足迹 / 雷同评论报告。'),

        formErr ? h('div', { className: 'bdg-error' }, formErr) : null,
        h('div', { className: 'bdg-action-row' },
          h('button', { type: 'button', className: 'bdg-btn bdg-btn-primary bdg-btn-lg',
            disabled: starting || isRunning, onClick: runScrape },
            starting ? '提交中…' : (isRunning ? '任务运行中…' : '开始抓取')),
          h('button', { type: 'button', className: 'bdg-btn bdg-btn-ghost', onClick: () => { setTarget(''); setTargetType('auto'); } }, '清空'),
          toast ? h('span', { className: 'bdg-toast' }, toast) : null,
        ),
      );

      // ----------------------- 账号足迹页 -----------------------
      const fpValueLabel = fpKind === 'videos' ? '视频列表（每行一个 BV 号或视频链接）'
        : fpKind === 'keyword' ? '关键词（取搜索前 N 个视频）' : 'UP 主空间链接 / UID（取最近投稿视频）';
      const footprintView = h('div', null,
        h(Card, { num: '1', title: '目标账号',
          desc: '填 UID 最准确；也可以填昵称，后端会搜用户并取第一个结果。' },
          h('input', { className: 'bdg-input bdg-input-lg', value: fpUser, placeholder: 'UID，例如 12345678 / 昵称',
            onChange: (e) => { setFpUser(e.target.value); setFormErr(''); } }),
        ),
        h(Card, { num: '2', title: '扫描范围',
          desc: 'B站没有公开的“按 UID 查全站历史评论”接口。这里只在所选范围内抓取：全量主楼 + 全部楼中楼，按 UID 过滤。' },
          h(Seg, { value: fpKind, onChange: (v) => { setFpKind(v); setFpValue(''); },
            options: [['videos', '视频列表'], ['keyword', '关键词'], ['up', 'UP 主投稿视频']], ariaLabel: '账号足迹范围' }),
          h('div', { className: 'bdg-hint' }, fpValueLabel),
          fpKind === 'videos'
            ? h('textarea', { className: 'bdg-textarea', rows: 4,
              placeholder: 'BV1xxxxxxxxx\nBV1yyyyyyyyy\n（每行一个 BV 号或链接）',
              value: fpValue, onChange: (e) => setFpValue(e.target.value) })
            : h('input', { className: 'bdg-input', placeholder: fpKind === 'keyword' ? '例如：DeepSeek 教程' : '例如：https://space.bilibili.com/12345678',
              value: fpValue, onChange: (e) => setFpValue(e.target.value) }),
          h('div', { className: 'bdg-inline' },
            h('label', { className: 'bdg-mini-field' },
              h('span', null, '最多扫描视频数'),
              h('input', { type: 'number', min: 1, max: 50, className: 'bdg-input bdg-input-s', value: fpMax,
                onChange: (e) => setFpMax(Math.max(1, Math.min(50, Number(e.target.value) || 10))) }),
            ),
            h('span', { className: 'bdg-pill ok' }, '评论模式：全量 + 全部楼中楼'),
          ),
          h('div', { className: 'bdg-warn' }, '⚠️ 扫描结果只代表这个范围，不是该账号的全站历史评论；范围越大耗时越久。'),
        ),
        formErr ? h('div', { className: 'bdg-error' }, formErr) : null,
        h('div', { className: 'bdg-action-row' },
          h('button', { type: 'button', className: 'bdg-btn bdg-btn-primary bdg-btn-lg',
            disabled: starting || isRunning, onClick: runFootprint },
            starting ? '提交中…' : (isRunning ? '任务运行中…' : '开始扫描')),
        ),
      );

      // ----------------------- 雷同评论页 -----------------------
      const duplicateView = h('div', null,
        h(Card, { num: '1', title: '视频来源',
          desc: '至少 2 个视频，最多 20 个。会抓取每个视频的全量主楼 + 全部楼中楼评论。' },
          h(Seg, { value: dupSource, onChange: (v) => setDupSource(v),
            options: [['videos', '视频列表'], ['keyword', '关键词搜索']], ariaLabel: '雷同评论来源' }),
          dupSource === 'videos'
            ? h('textarea', { className: 'bdg-textarea', rows: 4,
              placeholder: 'BV1xxxxxxxxx\nBV1yyyyyyyyy\n（每行一个 BV 号或视频链接）',
              value: dupVideos, onChange: (e) => setDupVideos(e.target.value) })
            : h('div', { className: 'bdg-inline' },
              h('input', { className: 'bdg-input', placeholder: '关键词',
                value: dupKeyword, onChange: (e) => setDupKeyword(e.target.value) }),
              h('label', { className: 'bdg-mini-field' },
                h('span', null, '取前 N 个视频'),
                h('input', { type: 'number', min: 2, max: 10, className: 'bdg-input bdg-input-s', value: dupCount,
                  onChange: (e) => setDupCount(Math.max(2, Math.min(10, Number(e.target.value) || 5))) }),
              ),
            ),
          h('div', { className: 'bdg-warn' }, '⚠️ 抓取多个视频的全量评论会比较慢，请耐心等待；中途可取消。'),
        ),
        h(Card, { num: '2', title: '匹配规则',
          desc: '归一化：NFKC 全半角统一 + 小写 + 去掉空白/标点/emoji，仅保留字母数字与汉字。' },
          h('div', { className: 'bdg-inline' },
            h('label', { className: 'bdg-mini-field' },
              h('span', null, '最小字数'),
              h('input', { type: 'number', min: 1, max: 100, className: 'bdg-input bdg-input-s', value: dupMinLen,
                onChange: (e) => setDupMinLen(Math.max(1, Math.min(100, Number(e.target.value) || 6))) }),
              h('small', null, '低于此长度不参与'),
            ),
            h('label', { className: 'bdg-mini-field' },
              h('span', null, '近似阈值'),
              h('input', { type: 'number', step: 0.01, min: 0.1, max: 1, className: 'bdg-input bdg-input-s', value: dupThreshold,
                disabled: !dupNear,
                onChange: (e) => setDupThreshold(Math.max(0.1, Math.min(1, Number(e.target.value) || 0.85))) }),
              h('small', null, '3-gram Jaccard'),
            ),
            h('label', { className: 'bdg-check bdg-check-inline' },
              h('input', { type: 'checkbox', checked: dupNear, onChange: (e) => setDupNear(e.target.checked) }),
              h('span', { className: 'bdg-check-text' }, '启用近似雷同（否则只做归一化精确匹配）'),
            ),
          ),
          h('div', { className: 'bdg-hint' }, '报告会按“雷同组”展示：出现次数、跨几个视频、几个账号、每条来源（视频 / 作者 / 时间 / 点赞 / 主楼或楼中楼 / 原评论直达）。'),
        ),
        formErr ? h('div', { className: 'bdg-error' }, formErr) : null,
        h('div', { className: 'bdg-action-row' },
          h('button', { type: 'button', className: 'bdg-btn bdg-btn-primary bdg-btn-lg',
            disabled: starting || isRunning, onClick: runDuplicates },
            starting ? '提交中…' : (isRunning ? '任务运行中…' : '开始分析')),
        ),
      );

      const tabView = tab === 'scrape' ? scrapeView : tab === 'footprint' ? footprintView : duplicateView;

      return h('div', { className: 'bdg-app' },
        h('style', null, CSS),
        h('div', { className: 'bdg-wrap' },
          header,
          loginPanel,
          tabs,
          tabView,
          h(JobPanel, { job, onCancel: cancelJob }),
        ),
      );
    }

    // -----------------------------------------------------------------
    // 样式（全部使用 DSH 主题变量）
    // -----------------------------------------------------------------
    const CSS = `
.bdg-app{height:100%;overflow:auto;background:var(--dsw-alias-bg-base);color:var(--dsw-alias-label-primary);font-family:inherit;}
.bdg-wrap{max-width:940px;margin:0 auto;padding:26px 28px 64px;box-sizing:border-box;}
.bdg-head{display:flex;align-items:flex-start;justify-content:space-between;gap:16px;flex-wrap:wrap;}
.bdg-h1{font-size:20px;line-height:1.25;font-weight:650;margin:0;letter-spacing:.2px;}
.bdg-sub{font-size:12px;color:var(--dsw-alias-label-secondary);margin-top:4px;}
.bdg-acct{display:flex;align-items:center;gap:8px;flex-wrap:wrap;justify-content:flex-end;}
.bdg-avatar{width:26px;height:26px;border-radius:50%;object-fit:cover;border:1px solid var(--dsw-alias-border-l1);}
.bdg-chip{display:inline-flex;align-items:center;gap:4px;background:var(--dsw-alias-bg-layer-1);border:1px solid var(--dsw-alias-border-l2);border-radius:999px;padding:5px 10px;font-size:12px;color:var(--dsw-alias-label-secondary);}
.bdg-chip small{font-size:11px;color:var(--dsw-alias-label-secondary);}
.bdg-chip b{color:var(--dsw-alias-label-primary);font-weight:600;}
.bdg-chip-warn{color:var(--dsw-alias-state-warn-primary);border-color:var(--dsw-alias-border-l1);}
.bdg-tabs{display:flex;gap:2px;margin:20px 0 16px;border-bottom:1px solid var(--dsw-alias-border-l2);}
.bdg-tab{appearance:none;background:none;border:none;border-bottom:2px solid transparent;margin-bottom:-1px;color:var(--dsw-alias-label-secondary);font-size:13px;line-height:1.2;padding:9px 12px;cursor:pointer;font-family:inherit;}
.bdg-tab:hover{color:var(--dsw-alias-label-primary);}
.bdg-tab.active{color:var(--dsw-alias-label-primary);border-bottom-color:var(--dsw-alias-state-business-primary);font-weight:600;}
.bdg-card{background:var(--dsw-alias-bg-layer-1);border:1px solid var(--dsw-alias-border-l2);border-radius:10px;padding:15px 16px 16px;margin-bottom:12px;box-sizing:border-box;}
.bdg-card-head{display:flex;flex-direction:column;}
.bdg-row-between{flex-direction:row;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;}
.bdg-card-title{display:flex;align-items:center;gap:8px;font-size:13px;font-weight:600;line-height:1.3;}
.bdg-num{display:inline-flex;align-items:center;justify-content:center;min-width:19px;height:19px;border-radius:50%;background:var(--dsw-alias-bg-layer-2);color:var(--dsw-alias-label-secondary);font-size:11px;font-weight:600;border:1px solid var(--dsw-alias-border-l2);}
.bdg-card-desc{font-size:12px;line-height:1.55;color:var(--dsw-alias-label-secondary);margin-top:4px;}
.bdg-hint{font-size:12px;line-height:1.55;color:var(--dsw-alias-label-secondary);margin-top:6px;}
.bdg-warn{font-size:12px;line-height:1.55;color:var(--dsw-alias-state-warn-primary);margin-top:8px;}
.bdg-error{font-size:12.5px;line-height:1.5;color:var(--dsw-alias-state-error-primary);margin-top:8px;word-break:break-word;}
.bdg-target-row{display:flex;gap:8px;margin-top:10px;}
.bdg-input{border:0.5px solid var(--dsw-alias-border-l4);border-radius:7px;background:var(--dsw-alias-bg-base);color:var(--dsw-alias-label-primary);font:inherit;font-size:13px;line-height:1.4;padding:7px 10px;height:34px;box-sizing:border-box;width:100%;outline:none;}
.bdg-input:focus,.bdg-select:focus,.bdg-textarea:focus{border-color:var(--dsw-alias-state-business-primary);}
.bdg-input::placeholder,.bdg-textarea::placeholder{color:var(--dsw-alias-label-tertiary);}
.bdg-input-lg{height:38px;font-size:13.5px;}
.bdg-input-s{height:30px;width:76px;padding:4px 8px;font-size:12.5px;}
.bdg-select{border:0.5px solid var(--dsw-alias-border-l4);border-radius:7px;background:var(--dsw-alias-bg-base);color:var(--dsw-alias-label-primary);font:inherit;font-size:12.5px;height:34px;padding:0 8px;outline:none;}
.bdg-select option{background:var(--dsw-alias-bg-layer-1);color:var(--dsw-alias-label-primary);}
.bdg-select-type{width:118px;flex:none;}
.bdg-textarea{border:0.5px solid var(--dsw-alias-border-l4);border-radius:7px;background:var(--dsw-alias-bg-base);color:var(--dsw-alias-label-primary);font:inherit;font-size:12.5px;line-height:1.5;padding:8px 10px;box-sizing:border-box;width:100%;resize:vertical;margin-top:8px;outline:none;}
.bdg-btn{appearance:none;border:1px solid var(--dsw-alias-border-l2);border-radius:7px;background:var(--dsw-alias-bg-layer-2);color:var(--dsw-alias-label-primary);font:inherit;font-size:12.5px;line-height:1.2;height:34px;padding:0 12px;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:4px;white-space:nowrap;}
.bdg-btn:hover:not(:disabled){border-color:var(--dsw-alias-state-business-primary);}
.bdg-btn:disabled{opacity:.45;cursor:not-allowed;}
.bdg-btn-s{height:28px;padding:0 9px;font-size:12px;}
.bdg-btn-lg{height:38px;padding:0 22px;font-size:13.5px;font-weight:600;}
.bdg-btn-primary{background:var(--dsw-alias-button-primary-fill);color:var(--dsw-alias-label-primary-foreground);border-color:transparent;}
.bdg-btn-primary:hover:not(:disabled){background:var(--dsw-alias-button-primary-hover);border-color:transparent;}
.bdg-btn-ghost{background:transparent;}
.bdg-btn-danger{background:var(--dsw-alias-state-error-primary);border-color:transparent;color:var(--dsw-alias-label-primary-foreground);}
.bdg-btn-row{display:flex;gap:6px;flex-wrap:wrap;align-items:center;}
.bdg-inline{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:10px;}
.bdg-mini-field{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--dsw-alias-label-secondary);}
.bdg-mini-field small{font-size:11px;color:var(--dsw-alias-label-secondary);}
.bdg-mini-field-grow{flex:1;min-width:150px;}
.bdg-mini-field-grow .bdg-select{flex:1;min-width:110px;}
.bdg-checks{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;}
.bdg-check{appearance:none;background:transparent;border:1px solid var(--dsw-alias-border-l2);border-radius:8px;padding:8px 10px;color:var(--dsw-alias-label-primary);font:inherit;font-size:12.5px;cursor:pointer;display:inline-flex;align-items:center;gap:7px;line-height:1.3;}
.bdg-check:hover{border-color:var(--dsw-alias-state-business-primary);}
.bdg-check.on{border-color:var(--dsw-alias-state-business-primary);background:var(--dsw-alias-bg-layer-2);}
.bdg-check-box{width:14px;height:14px;border-radius:4px;border:1px solid var(--dsw-alias-border-l2);display:inline-flex;align-items:center;justify-content:center;font-size:11px;line-height:1;color:var(--dsw-alias-label-primary-foreground);flex:none;}
.bdg-check.on .bdg-check-box{background:var(--dsw-alias-button-primary-fill);border-color:var(--dsw-alias-button-primary-fill);}
.bdg-check-hint{display:block;font-size:11px;color:var(--dsw-alias-label-secondary);}
.bdg-check-text{display:flex;flex-direction:column;align-items:flex-start;gap:2px;text-align:left;}
.bdg-check-inline{padding:0;border:none;background:none;gap:6px;flex-direction:row;}
.bdg-check-inline input{accent-color:var(--dsw-alias-state-business-primary);}
.bdg-seg{display:inline-flex;border:1px solid var(--dsw-alias-border-l2);border-radius:8px;overflow:hidden;background:var(--dsw-alias-bg-base);flex-wrap:wrap;}
.bdg-seg-btn{appearance:none;border:none;border-right:1px solid var(--dsw-alias-border-l2);background:transparent;color:var(--dsw-alias-label-secondary);font:inherit;font-size:12.5px;line-height:1.2;padding:8px 11px;cursor:pointer;white-space:nowrap;}
.bdg-seg-btn:last-child{border-right:none;}
.bdg-seg-btn.on{background:var(--dsw-alias-button-primary-fill);color:var(--dsw-alias-label-primary-foreground);font-weight:600;}
.bdg-radio-cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:8px;margin-top:10px;}
.bdg-radio-card{appearance:none;border:1px solid var(--dsw-alias-border-l2);border-radius:8px;background:var(--dsw-alias-bg-base);color:var(--dsw-alias-label-primary);font:inherit;text-align:left;padding:10px 11px;cursor:pointer;display:flex;gap:8px;align-items:flex-start;}
.bdg-radio-card:hover{border-color:var(--dsw-alias-state-business-primary);}
.bdg-radio-card.on{border-color:var(--dsw-alias-state-business-primary);background:var(--dsw-alias-bg-layer-2);}
.bdg-radio-dot{width:13px;height:13px;border-radius:50%;border:1px solid var(--dsw-alias-border-l2);flex:none;margin-top:2px;position:relative;}
.bdg-radio-card.on .bdg-radio-dot{border-color:var(--dsw-alias-state-business-primary);}
.bdg-radio-card.on .bdg-radio-dot:after{content:"";position:absolute;inset:3px;border-radius:50%;background:var(--dsw-alias-state-business-primary);}
.bdg-radio-text{display:flex;flex-direction:column;gap:2px;}
.bdg-radio-text b{font-size:12.5px;font-weight:600;line-height:1.35;}
.bdg-radio-text small{font-size:11px;color:var(--dsw-alias-label-secondary);line-height:1.4;}
.bdg-pill-row{display:flex;gap:6px;flex-wrap:wrap;margin-top:10px;}
.bdg-pill{display:inline-flex;align-items:center;border:1px solid var(--dsw-alias-border-l2);border-radius:999px;padding:3px 9px;font-size:11px;color:var(--dsw-alias-label-secondary);background:var(--dsw-alias-bg-base);}
.bdg-pill.ok{color:var(--dsw-alias-state-success-primary);}
.bdg-output-row{display:flex;gap:8px;align-items:center;margin-top:14px;}
.bdg-output-label{font-size:12.5px;color:var(--dsw-alias-label-primary);flex:none;width:64px;}
.bdg-output-row .bdg-input{flex:1;min-width:160px;}
.bdg-action-row{display:flex;gap:10px;align-items:center;margin-top:14px;flex-wrap:wrap;}
.bdg-toast{font-size:12px;color:var(--dsw-alias-state-success-primary);}
.bdg-qr-box{width:190px;height:190px;display:flex;align-items:center;justify-content:center;border-radius:8px;background:#fff;overflow:hidden;flex:none;}
.bdg-qr-img{width:186px;height:186px;display:block;image-rendering:pixelated;}
.bdg-qr-missing{font-size:11px;line-height:1.5;color:#555;padding:12px;text-align:center;}
.bdg-login-grid{display:flex;gap:18px;margin-top:12px;flex-wrap:wrap;}
.bdg-login-side{flex:1;min-width:220px;display:flex;flex-direction:column;gap:8px;}
.bdg-login-stage{font-size:12.5px;line-height:1.5;font-weight:600;color:var(--dsw-alias-label-primary);}
.bdg-login-stage.success{color:var(--dsw-alias-state-success-primary);}
.bdg-login-stage.error{color:var(--dsw-alias-state-error-primary);}
.bdg-login-stage.expired,.bdg-login-stage.scanned{color:var(--dsw-alias-state-warn-primary);}
.bdg-details{margin-top:8px;font-size:12px;color:var(--dsw-alias-label-secondary);}
.bdg-details summary{cursor:pointer;color:var(--dsw-alias-label-secondary);line-height:1.6;}
.bdg-preview,.bdg-log{margin:8px 0 0;padding:10px;border-radius:7px;background:var(--dsw-alias-bg-base);border:1px solid var(--dsw-alias-border-l1);font-size:11.5px;line-height:1.5;white-space:pre-wrap;word-break:break-word;overflow:auto;max-height:280px;font-family:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace;color:var(--dsw-alias-label-primary);}
.bdg-log{opacity:.85;}
.bdg-job{margin-top:16px;}
.bdg-job-label{font-size:11.5px;color:var(--dsw-alias-label-secondary);font-weight:400;max-width:430px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.bdg-status{font-size:11px;border-radius:999px;padding:2px 8px;border:1px solid var(--dsw-alias-border-l2);color:var(--dsw-alias-label-secondary);}
.bdg-status.success{color:var(--dsw-alias-state-success-primary);}
.bdg-status.error{color:var(--dsw-alias-state-error-primary);}
.bdg-status.running,.bdg-status.cancelling{color:var(--dsw-alias-state-warn-primary);}
.bdg-progress-wrap{margin-top:10px;}
.bdg-progress{height:6px;background:var(--dsw-alias-bg-layer-2);border-radius:3px;overflow:hidden;}
.bdg-progress-bar{height:100%;background:var(--dsw-alias-state-business-primary);border-radius:3px;transition:width .3s ease;}
.bdg-progress-bar.bdg-indet{animation:bdg-indet 1.4s ease-in-out infinite;transform-origin:left;}
@keyframes bdg-indet{0%{transform:translateX(-70%)}50%{transform:translateX(90%)}100%{transform:translateX(200%)}}
.bdg-progress-text{font-size:11.5px;color:var(--dsw-alias-label-secondary);margin-top:4px;}
.bdg-job-nums{font-size:12px;color:var(--dsw-alias-label-primary);margin-top:8px;line-height:1.6;}
.bdg-file-row{display:flex;align-items:center;gap:8px;margin-top:6px;flex-wrap:wrap;}
.bdg-file-label{font-size:11.5px;color:var(--dsw-alias-label-secondary);flex:none;}
.bdg-file-path{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:11.5px;line-height:1.5;background:var(--dsw-alias-bg-base);border:1px solid var(--dsw-alias-border-l2);border-radius:6px;padding:4px 6px;word-break:break-all;flex:1;min-width:180px;color:var(--dsw-alias-label-primary);}
.bdg-file-row .bdg-btn{flex:none;}
`;
    function apply(ctx) {
      ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
        name: 'sidebar.panellist', id: PANEL, order: ORDER, label: () => 'B站抓取',
      }, (props) => h(PanelIcon, props)));
      ctx.slots.inject('main', () => ctx.slots.register({ name: 'main', key: PANEL }, App));
    }
    exports.inject = ['slots'];
    exports.apply = apply;
    return module.exports;
  },
});
