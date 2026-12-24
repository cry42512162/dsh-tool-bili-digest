// @ts-check
import { spawn } from 'node:child_process';
import { registerUiBridge } from './ui-bridge.js';
import { PYTHON_CMD, SCRIPT_PATH } from './runtime.js';

export const name = 'dsh-tool-bili-digest';
export const inject = ['tools'];

/**
 * 运行 Python 脚本并获取结果
 * @param {string[]} args
 * @param {string} [cwd]
 * @returns {Promise<string>}
 */
function runPy(args, cwd) {
  return new Promise((resolveRes) => {
    const proc = spawn(PYTHON_CMD, [SCRIPT_PATH, ...args], {
      shell: false,
      windowsHide: true,
      cwd: cwd || process.cwd(),
      env: { ...process.env, PYTHONIOENCODING: 'utf-8' }
    });
    let out = '', err = '';
    proc.stdout.on('data', d => { out += d.toString('utf-8'); });
    proc.stderr.on('data', d => { err += d.toString('utf-8'); });
    proc.on('close', code => {
      let res = out.trim();
      if (err.trim()) res += (res ? '\n\n[LOGS/STDERR]:\n' : '[LOGS/STDERR]:\n') + err.trim();
      resolveRes(res || `[Done, exit=${code}]`);
    });
    proc.on('error', e => resolveRes(`[Execution Error]: ${e.message}`));
  });
}

function textOut() {
  return {
    schema: { type: 'object', properties: { result: { type: 'string' } }, required: ['result'] },
    render(_args, val) {
      return [{ type: 'text', text: val && typeof val === 'object' && 'result' in val ? String(val.result) : String(val) }];
    }
  };
}

export function apply(ctx) {
  const disposers = [];
  // 侧边栏 UI 的宿主桥：webServer 路由 + 任务进程管理（服务不存在时自动跳过，不影响 CLI 工具）
  try { registerUiBridge(ctx); } catch (e) { try { console.error('[bili-digest] ui bridge init failed:', e); } catch {} }

  // 工具 0：模糊意图智能路由器（推荐首选入口，自动识别输入类型并分发）
  disposers.push(ctx.tools.register({
    name: 'bili_smart_extract',
    description: '【B站内容万能智能提取入口 · 模糊意图首选】给定任意 B 站输入，自动识别类型并路由到对应提取管线，无需精确指定链接格式或子功能。可接受的输入类型：①视频（BV号、/video/ 链接、av号、b23.tv短链）；②专栏文章（/read/cv 链接、cv号）；③单条动态（t.bilibili.com、opus、纯数字动态ID）；④UP主（space.bilibili.com 主页链接、纯数字UID）；⑤其余任意中文/英文文本一律当作搜索关键词（主题/方向）。当用户意图模糊、口语化、未说明具体要提取什么时，优先调用本工具。典型触发句式：“帮我看看这个B站内容”、“看看这UP主最近发了啥”、“这个视频/专栏/动态讲了啥”、“提取一下这条B站内容”、“帮我整理下这个B站链接”、“关注下这个UP主的动态”、“搜一下XX相关的B站视频”。',
    parameters: {
      type: 'object',
      properties: {
        target: {
          type: 'string',
          description: '任意 B 站输入：视频链接/BV号、动态链接/动态ID、UP主主页链接/UID、或搜索关键词/主题。可直接粘贴用户原话中出现的任何 B 站地址或关键词。'
        },
        count: {
          type: 'number',
          description: '批量场景的数量：关键词搜索时为视频数（默认3），UP主动态时为动态条数（默认6）。单视频/单动态场景可不填。'
        },
        comment_mode: {
          type: 'string',
          description: '评论抓取模式：hot_60（只抓取热门评论前60%，默认推荐）/ all_100（全量抓取100%所有可用评论）。'
        },
        max_comments: {
          type: 'number',
          description: '评论数量上限，默认 20 条。'
        },
        output: {
          type: 'string',
          description: '生成的 Markdown 保存路径（若不填，写入插件默认输出目录并按规范命名）。'
        },
        cookie: {
          type: 'string',
          description: '可选：临时指定的 B站 Cookie 或 SESSDATA。'
        }
      },
      required: ['target']
    },
    async execute(args) {
      const cliArgs = ['auto', String(args.target).trim()];
      if (args.count) {
        cliArgs.push('--count', String(Math.max(1, Math.min(20, Math.round(Number(args.count))))));
      }
      if (args.comment_mode) {
        cliArgs.push('--comment-mode', String(args.comment_mode).trim());
      }
      if (args.max_comments) {
        cliArgs.push('--max-comments', String(Math.max(1, Math.min(1000, Math.round(Number(args.max_comments))))));
      }
      if (args.output) {
        cliArgs.push('--output', String(args.output).trim());
      }
      if (args.cookie) {
        cliArgs.push('--cookie', String(args.cookie).trim());
      }

      const raw = await runPy(cliArgs, process.cwd());
      try {
        const parsed = JSON.parse(raw);
        if (parsed.status === 'success') {
          let head = `✅ B站内容智能提取完成！\n\n${parsed.route_note || ''}\n\n`;
          if (parsed.output_file) {
            head += `📁 **生成文件**：\`${parsed.output_file}\`\n`;
          }
          if (parsed.output_directory) {
            head += `📁 **生成目录**：\`${parsed.output_directory}\`\n`;
          }
          if (parsed.index_file) {
            head += `📑 **总览索引**：\`${parsed.index_file}\`\n`;
          }
          head += `\n---\n\n`;
          const preview = parsed.markdown_preview ? `\n### 📝 内容预览：\n\n${parsed.markdown_preview}` : '';
          return { result: head + preview };
        } else {
          return { result: `❌ 提取失败：${parsed.message || raw}` };
        }
      } catch {
        return { result: raw };
      }
    },
    output: textOut()
  }));

  // 工具 1：单视频提取（摘要、大纲、AI字幕、评论树）
  disposers.push(ctx.tools.register({
    name: 'bili_extract_digest',
    description: '【B站视频摘要与热门评论提取】读取 B站 视频信息（标题、UP主、封面、发布时间、播放/点赞数据）、官方 AI 核心分段摘要、官方 AI/外挂 CC 完整逐句字幕以及精选热门评论树（含楼中楼二级回复），自动排版并生成精美的 Markdown (.md) 笔记文件。仅用于明确的"视频"场景（BV号/video链接/av号/b23.tv视频短链）。典型触发句式：“看看这个视频讲了啥”、“提取这个视频的摘要和评论”、“这个BV号的内容整理一下”。注意：若输入是动态链接（t.bilibili.com）用 bili_extract_dynamic；UP主主页用 bili_fetch_space_dynamics；纯关键词用 bili_search_and_digest；意图模糊不确定时优先用 bili_smart_extract。',
    parameters: {
      type: 'object',
      properties: {
        target: {
          type: 'string',
          description: '待提取的 B站 视频链接（如 https://www.bilibili.com/video/BV... 或 b23.tv 短链）或直接输入 BV 号（如 BV1Ywn46EEyF）。'
        },
        max_comments: {
          type: 'number',
          description: '抓取的热门楼层主评论数量，默认为 20 条（建议 10~50 条）。'
        },
        comment_mode: {
          type: 'string',
          description: '评论抓取模式：hot_60（只抓取热门评论前60%，默认推荐，高效聚焦核心观点）/ all_100（全量抓取100%所有可用评论）/ custom（按 max_comments 具体条数抓取）。'
        },
        include_replies: {
          type: 'boolean',
          description: '是否包含各主楼评论下的全部楼中楼回复：对每层逐页补齐至全量（默认为 true；设为 false 可跳过以加速）。'
        },
        include_subtitles: {
          type: 'boolean',
          description: '是否提取并完整保存官方 AI 字幕或外挂 CC 字幕（默认为 true）。'
        },
        output_path: {
          type: 'string',
          description: '生成的 Markdown 文件保存路径（若不填，写入插件默认输出目录并采用标准化规范命名）。'
        },
        cookie: {
          type: 'string',
          description: '可选：临时指定的 B站 Cookie 字符串或 SESSDATA。'
        }
      },
      required: ['target']
    },
    async execute(args) {
      const cliArgs = ['digest', String(args.target).trim()];
      if (args.comment_mode) {
        cliArgs.push('--comment-mode', String(args.comment_mode).trim());
      }
      if (args.max_comments) {
        cliArgs.push('--max-comments', String(Math.max(1, Math.min(1000, Math.round(Number(args.max_comments))))));
      }
      if (args.include_replies === false) {
        cliArgs.push('--no-replies');
      }
      if (args.include_subtitles === false) {
        cliArgs.push('--no-subtitles');
      }
      if (args.output_path) {
        cliArgs.push('--output', String(args.output_path).trim());
      }
      if (args.cookie) {
        cliArgs.push('--cookie', String(args.cookie).trim());
      }

      const raw = await runPy(cliArgs, process.cwd());
      try {
        const parsed = JSON.parse(raw);
        if (parsed.status === 'success') {
          return {
            result: `✅ 成功提取 B站 视频知识与评论！\n\n` +
                    `📌 **视频标题**：${parsed.title}\n` +
                    `👤 **UP主**：${parsed.up_name} (BV: ${parsed.bvid})\n` +
                    `💬 **热门评论**：${parsed.comment_count} 条精选楼层（含楼中楼回复）\n` +
                    `🤖 **官方 AI 总结**：${parsed.has_ai_conclusion ? '已成功抓取分段大纲' : '未开启/未登录'}\n` +
                    `📜 **逐句字幕**：${parsed.has_subtitles ? `已完整提取并内嵌折叠块 (${parsed.subtitle_lines} 句)` : '未检测到外挂字幕'}\n` +
                    `📁 **生成的 Markdown 文件**：\`${parsed.output_file}\`\n\n` +
                    `---\n\n### 📝 内容预览：\n\n${parsed.markdown_preview}`
          };
        } else {
          return { result: `❌ 提取失败：${parsed.message || raw}` };
        }
      } catch {
        return { result: raw };
      }
    },
    output: textOut()
  }));

  // 工具 2：关键词搜索并自动批量提取（功能②）
  disposers.push(ctx.tools.register({
    name: 'bili_search_and_digest',
    description: '【B站特定主题/方向/关键词视频批量搜索与笔记生成】根据指定的方向、主题或关键词自动在 B 站搜索相关优质视频，并批量抓取每个视频的摘要、分段大纲、AI字幕和评论，一键生成系列 Markdown 笔记和专题总览索引。仅当用户给的是一个"主题/方向/关键词"（而非具体视频/动态/UP主链接）时使用。典型触发句式：“搜一下XX相关的B站视频”、“帮我找XX方面的视频并整理笔记”、“关于XX的B站内容批量提取”、“整理一个XX专题”。',
    parameters: {
      type: 'object',
      properties: {
        keyword: {
          type: 'string',
          description: '搜索主题或关键词，例如 "大肥鱼 刷B站"、"量化交易入门" 等。'
        },
        count: {
          type: 'number',
          description: '批量处理的视频数量，默认为 3 部（建议 1~5 部）。'
        },
        order: {
          type: 'string',
          description: '排序模式：totalrank (综合排序，默认)、click (播放最多)、pubdate (最新发布)、dm (弹幕最多)。'
        },
        comment_mode: {
          type: 'string',
          description: '评论抓取模式：hot_60 (只抓取前60%热门评论，默认) / all_100 (全量抓取100%)。'
        },
        max_comments: {
          type: 'number',
          description: '每个视频抓取的热评数量，默认为 15 条。'
        },
        include_subtitles: {
          type: 'boolean',
          description: '是否提取并保存每个视频的官方逐句字幕（默认为 true）。'
        },
        output_dir: {
          type: 'string',
          description: '生成的笔记目录。若不填，默认在当前目录下自动创建专题文件夹。'
        },
        cookie: {
          type: 'string',
          description: '可选：临时指定的 B站 Cookie。'
        }
      },
      required: ['keyword']
    },
    async execute(args) {
      const cliArgs = ['search', String(args.keyword).trim()];
      if (args.count) {
        cliArgs.push('--count', String(Math.max(1, Math.min(10, Math.round(Number(args.count))))));
      }
      if (args.order) {
        cliArgs.push('--order', String(args.order).trim());
      }
      if (args.comment_mode) {
        cliArgs.push('--comment-mode', String(args.comment_mode).trim());
      }
      if (args.max_comments) {
        cliArgs.push('--max-comments', String(Math.round(Number(args.max_comments))));
      }
      if (args.include_subtitles === false) {
        cliArgs.push('--no-subtitles');
      }
      if (args.output_dir) {
        cliArgs.push('--output-dir', String(args.output_dir).trim());
      }
      if (args.cookie) {
        cliArgs.push('--cookie', String(args.cookie).trim());
      }

      const raw = await runPy(cliArgs, process.cwd());
      try {
        const parsed = JSON.parse(raw);
        if (parsed.status === 'success') {
          return {
            result: `🎉 成功完成「${parsed.keyword}」专题视频的批量提取！\n\n` +
                    `📊 **共成功处理视频**：${parsed.processed_count} 部\n` +
                    `📁 **专题笔记保存目录**：\`${parsed.output_directory}\`\n` +
                    `📑 **汇总总览索引文件**：\`${parsed.index_file}\`\n\n` +
                    `已为每部视频生成独立的结构化 Markdown（含数据统计、AI摘要、完整逐句字幕与热评区）。`
          };
        } else {
          return { result: `❌ 批量搜索提取失败：${parsed.message || raw}` };
        }
      } catch {
        return { result: raw };
      }
    },
    output: textOut()
  }));

  // 工具 3：指定用户评论足迹深度挖掘（功能③）
  disposers.push(ctx.tools.register({
    name: 'bili_find_user_comments',
    description: '【B站指定用户评论批量挖掘】在指定的主题视频群或一组指定视频中，批量深度检索特定用户（按 UID 或昵称）曾经发表过的所有评论、楼中楼回复和发言互动，并整理导出为追踪报告 Markdown。',
    parameters: {
      type: 'object',
      properties: {
        target_user: {
          type: 'string',
          description: '待查询的目标用户 UID（如 12890453）或用户昵称（如 "程序员鱼皮"）。'
        },
        search_scope: {
          type: 'string',
          description: '扫描范围：可以是一个搜索关键词（如 "大肥鱼"），或者多个用逗号分隔的 BV 号（如 "BV1...,BV2..."）。'
        },
        max_videos: {
          type: 'number',
          description: '最大扫描的视频数量，默认 5 个（建议 1~10 个）。'
        },
        scan_pages: {
          type: 'number',
          description: '每个视频评论区扫描的翻页深度，默认 5 页（约前 100 条热门评论楼层及全部楼中楼）。'
        },
        output_path: {
          type: 'string',
          description: '生成的报告保存路径（可选）。'
        },
        cookie: {
          type: 'string',
          description: '可选：临时指定的 B站 Cookie。'
        }
      },
      required: ['target_user', 'search_scope']
    },
    async execute(args) {
      const cliArgs = [
        'find-user',
        String(args.target_user).trim(),
        '--scope',
        String(args.search_scope).trim()
      ];
      if (args.max_videos) {
        cliArgs.push('--max-videos', String(Math.max(1, Math.min(15, Math.round(Number(args.max_videos))))));
      }
      if (args.scan_pages) {
        cliArgs.push('--pages', String(Math.max(1, Math.min(20, Math.round(Number(args.scan_pages))))));
      }
      if (args.output_path) {
        cliArgs.push('--output', String(args.output_path).trim());
      }
      if (args.cookie) {
        cliArgs.push('--cookie', String(args.cookie).trim());
      }

      const raw = await runPy(cliArgs, process.cwd());
      try {
        const parsed = JSON.parse(raw);
        if (parsed.status === 'success') {
          return {
            result: `🎯 用户评论挖掘完成！\n\n` +
                    `👤 **目标用户**：${parsed.target_user}\n` +
                    `📺 **已覆盖扫描视频**：${parsed.scanned_videos_count} 个\n` +
                    `💬 **挖掘命中发言数**：${parsed.hit_comments_count} 条\n` +
                    `📁 **完整报告已保存至**：\`${parsed.output_file}\`\n\n` +
                    `---\n\n### 📝 报告预览：\n\n${parsed.markdown_preview}`
          };
        } else {
          return { result: `❌ 用户评论检索失败：${parsed.message || raw}` };
        }
      } catch {
        return { result: raw };
      }
    },
    output: textOut()
  }));

  // 工具 4：Cookie 配置持久化
  disposers.push(ctx.tools.register({
    name: 'bili_config_auth',
    description: '【配置 B站 登录凭据】保存用户的 B站 Cookie 或 SESSDATA 到安全凭据目录。配置后可直接读取官方 AI 总结分段大纲、防频控限制并抓取高权限内容。',
    parameters: {
      type: 'object',
      properties: {
        cookie: {
          type: 'string',
          description: '用户的 B站 账号 Cookie 字符串，或者仅提供 SESSDATA 值（例如 "SESSDATA=xxxx..." 或纯 token 字符串）。'
        }
      },
      required: ['cookie']
    },
    async execute(args) {
      const cliArgs = ['config', String(args.cookie).trim()];
      const raw = await runPy(cliArgs, process.cwd());
      return { result: raw };
    },
    output: textOut()
  }));

  // 工具 5：单条动态提取（正文、配图、转发原内容、动态评论树）
  disposers.push(ctx.tools.register({
    name: 'bili_extract_dynamic',
    description: '【B站单条动态（动态帖/说说/转发帖）提取】读取一条 B 站动态（t.bilibili.com 链接、opus 链接或纯数字动态 ID）的完整内容：正文、高清配图、转发原内容、互动数据（点赞/评论/转发），以及该动态下方的精选热门（前60%）或全量（100%）评论树（含楼中楼二级回复），自动排版并生成规范化 Markdown (.md) 笔记文件。兼容视频投稿/纯文字/图文/转发/专栏/直播等各类动态类型。典型触发句式：“看看这条B站动态”、“提取这个动态的内容和评论”、“这个动态/说说讲了啥”、“抓一下这条B站帖子”。注意：动态链接以 t.bilibili.com 开头；若输入是 BV号/video 链接请改用 bili_extract_digest。',
    parameters: {
      type: 'object',
      properties: {
        target: {
          type: 'string',
          description: '待提取的 B站 动态链接（如 https://t.bilibili.com/1261186063843459076 或 https://t.bilibili.com/opus/xxx）、b23.tv 短链或纯数字动态 ID。'
        },
        comment_mode: {
          type: 'string',
          description: '评论抓取模式：hot_60（只抓取热门评论前60%，默认推荐）/ all_100（全量抓取100%所有可用评论）/ custom（按 max_comments 具体条数抓取）。'
        },
        max_comments: {
          type: 'number',
          description: '抓取的评论数量上限，默认为 20 条。'
        },
        include_replies: {
          type: 'boolean',
          description: '是否包含各主楼评论下的全部楼中楼回复：对每层逐页补齐至全量（默认为 true；设为 false 可跳过以加速）。'
        },
        output_path: {
          type: 'string',
          description: '生成的 Markdown 文件保存路径（若不填，写入插件默认输出目录并采用标准化规范命名）。'
        },
        cookie: {
          type: 'string',
          description: '可选：临时指定的 B站 Cookie 字符串或 SESSDATA。'
        }
      },
      required: ['target']
    },
    async execute(args) {
      const cliArgs = ['dynamic', String(args.target).trim()];
      if (args.comment_mode) {
        cliArgs.push('--comment-mode', String(args.comment_mode).trim());
      }
      if (args.max_comments) {
        cliArgs.push('--max-comments', String(Math.max(1, Math.min(1000, Math.round(Number(args.max_comments))))));
      }
      if (args.include_replies === false) {
        cliArgs.push('--no-replies');
      }
      if (args.output_path) {
        cliArgs.push('--output', String(args.output_path).trim());
      }
      if (args.cookie) {
        cliArgs.push('--cookie', String(args.cookie).trim());
      }

      const raw = await runPy(cliArgs, process.cwd());
      try {
        const parsed = JSON.parse(raw);
        if (parsed.status === 'success') {
          return {
            result: `✅ 成功提取 B站 单条动态内容与评论！\n\n` +
                    `📌 **动态标题/摘要**：${parsed.title}\n` +
                    `👤 **作者**：${parsed.author} (动态ID: ${parsed.dynamic_id})\n` +
                    `🏷️ **动态类型**：${parsed.dyn_type}\n` +
                    `👍 **点赞数**：${parsed.like_count}\n` +
                    `💬 **评论**：${parsed.comment_count} 条（${parsed.comment_mode_desc}）\n` +
                    `📁 **生成的 Markdown 文件**：\`${parsed.output_file}\`\n\n` +
                    `---\n\n### 📝 内容预览：\n\n${parsed.markdown_preview}`
          };
        } else {
          return { result: `❌ 提取失败：${parsed.message || raw}` };
        }
      } catch {
        return { result: raw };
      }
    },
    output: textOut()
  }));

  // 工具 5.5：专栏文章提取
  disposers.push(ctx.tools.register({
    name: 'bili_extract_article',
    description: '【B站专栏文章提取】读取一条 B 站专栏文章（bilibili.com/read/cv<id> 链接、cv号 或 opus 专栏链接）的完整内容：标题、作者、发布时间、互动数据、专栏正文全文（含文字段落与高清配图），以及该专栏下方的精选热门（前60%）或全量（100%）评论树（含楼中楼二级回复），自动排版并生成规范化 Markdown (.md) 笔记文件。典型触发句式：“提取这篇专栏”、“看看这个专栏文章讲了啥”、“整理一下这篇 B 站专栏”。注意：专栏链接以 /read/cv 开头；若输入是动态链接（t.bilibili.com）用 bili_extract_dynamic，视频用 bili_extract_digest，意图模糊时用 bili_smart_extract。',
    parameters: {
      type: 'object',
      properties: {
        target: {
          type: 'string',
          description: '待提取的 B站 专栏链接（如 https://www.bilibili.com/read/cv24381303）、cv 号（如 cv24381303 或纯数字 24381303）或 opus 专栏链接。'
        },
        comment_mode: {
          type: 'string',
          description: '评论抓取模式：hot_60（只抓取热门评论前60%，默认推荐）/ all_100（全量抓取100%所有可用评论）。'
        },
        max_comments: {
          type: 'number',
          description: '抓取的评论数量上限，默认为 20 条。'
        },
        include_replies: {
          type: 'boolean',
          description: '是否包含各主楼评论下的全部楼中楼回复：对每层逐页补齐至全量（默认为 true；设为 false 可跳过以加速）。'
        },
        output_path: {
          type: 'string',
          description: '生成的 Markdown 文件保存路径（若不填，写入插件默认输出目录并采用标准化规范命名）。'
        },
        cookie: {
          type: 'string',
          description: '可选：临时指定的 B站 Cookie 字符串或 SESSDATA。'
        }
      },
      required: ['target']
    },
    async execute(args) {
      const cliArgs = ['article', String(args.target).trim()];
      if (args.comment_mode) {
        cliArgs.push('--comment-mode', String(args.comment_mode).trim());
      }
      if (args.max_comments) {
        cliArgs.push('--max-comments', String(Math.max(1, Math.min(1000, Math.round(Number(args.max_comments))))));
      }
      if (args.include_replies === false) {
        cliArgs.push('--no-replies');
      }
      if (args.output_path) {
        cliArgs.push('--output', String(args.output_path).trim());
      }
      if (args.cookie) {
        cliArgs.push('--cookie', String(args.cookie).trim());
      }

      const raw = await runPy(cliArgs, process.cwd());
      try {
        const parsed = JSON.parse(raw);
        if (parsed.status === 'success') {
          return {
            result: `✅ 成功提取 B站 专栏文章与评论！\n\n` +
                    `📌 **标题**：${parsed.title}\n` +
                    `👤 **作者**：${parsed.author} (专栏ID: ${parsed.cv_id})\n` +
                    `👍 **点赞数**：${parsed.like_count}\n` +
                    `💬 **评论**：${parsed.comment_count} 条（${parsed.comment_mode_desc}）\n` +
                    `📁 **生成的 Markdown 文件**：\`${parsed.output_file}\`\n\n` +
                    `---\n\n### 📝 内容预览：\n\n${parsed.markdown_preview}`
          };
        } else {
          return { result: `❌ 提取失败：${parsed.message || raw}` };
        }
      } catch {
        return { result: raw };
      }
    },
    output: textOut()
  }));

  // 工具 5.6：UP 主全部专栏批量抓取
  disposers.push(ctx.tools.register({
    name: 'bili_fetch_space_articles',
    description: '【UP主全部专栏批量抓取】给定一个 UP 主的主页链接（space.bilibili.com）或纯数字 UID，自动分页拉取该 UP 主的全部专栏清单并逐篇提取正文全文与高清配图，一键生成系列 Markdown 笔记合集，并构建带概览表格（发布时间/分类/点赞/评论/浏览）与内链跳转的《00_【UP主专栏总览】》导航页。典型触发句式：“抓取这个UP主的全部专栏”、“把这个人的专栏都存下来”、“整理XX的专栏合集”、“导出某人所有专栏文章”。注意：抓单篇专栏用 bili_extract_article；抓动态用 bili_extract_dynamic / bili_fetch_space_dynamics；意图模糊用 bili_smart_extract。',
    parameters: {
      type: 'object',
      properties: {
        target: {
          type: 'string',
          description: 'UP 主主页链接（如 https://space.bilibili.com/141671447）或纯数字 UID。'
        },
        with_comments: {
          type: 'boolean',
          description: '是否同时抓取每篇专栏的评论树（较慢，默认 false 只抓正文全文）。'
        },
        comment_mode: {
          type: 'string',
          description: '评论抓取模式（配合 with_comments）：hot_60（前60%热门，默认）/ all_100（全量100%）。'
        },
        max_comments: {
          type: 'number',
          description: '每篇专栏的评论数量上限，默认 15 条。'
        },
        max_articles: {
          type: 'number',
          description: '最多抓取前 N 篇，0 表示全部（默认 0）。'
        },
        sort: {
          type: 'string',
          description: '按发布时间排序：desc 降序（最新在前，默认）/ asc 升序（最早在前）。'
        },
        output_dir: {
          type: 'string',
          description: '生成的笔记目录。若不填，在插件默认输出目录下自动创建 UP主专栏_作者名_日期 文件夹。'
        },
        cookie: {
          type: 'string',
          description: '可选：临时指定的 B站 Cookie。'
        }
      },
      required: ['target']
    },
    async execute(args) {
      const cliArgs = ['articles', String(args.target).trim()];
      if (args.with_comments === true) {
        cliArgs.push('--with-comments');
      }
      if (args.comment_mode) {
        cliArgs.push('--comment-mode', String(args.comment_mode).trim());
      }
      if (args.max_comments) {
        cliArgs.push('--max-comments', String(Math.max(1, Math.min(500, Math.round(Number(args.max_comments))))));
      }
      if (args.max_articles) {
        cliArgs.push('--max', String(Math.max(0, Math.min(1000, Math.round(Number(args.max_articles))))));
      }
      if (args.sort === 'asc' || args.sort === 'desc') {
        cliArgs.push('--sort', args.sort);
      }
      if (args.output_dir) {
        cliArgs.push('--output-dir', String(args.output_dir).trim());
      }
      if (args.cookie) {
        cliArgs.push('--cookie', String(args.cookie).trim());
      }

      const raw = await runPy(cliArgs, process.cwd());
      try {
        const parsed = JSON.parse(raw);
        if (parsed.status === 'success') {
          if (!parsed.article_count) {
            return { result: `ℹ️ 该 UP 主没有专栏文章：${parsed.message || ''}` };
          }
          let lines = '';
          for (const art of (parsed.articles || [])) {
            lines += `- ${art.pubdate} 《${art.title}》 (cv${art.cv_id})\n`;
          }
          let failNote = '';
          if (parsed.failed_count) {
            failNote = `\n⚠️ **抓取失败**：${parsed.failed_count} 篇（详见总览文件末尾）\n`;
          }
          return {
            result: `✅ UP 主全部专栏批量抓取完成！\n\n` +
                    `👤 **UP主**：${parsed.up_name} (UID: ${parsed.up_mid})\n` +
                    `📊 **接口统计专栏总数**：${parsed.total_reported} ｜ **成功抓取**：${parsed.article_count} 篇${failNote}` +
                    `📁 **合集目录**：\`${parsed.output_directory}\`\n` +
                    `📑 **总览索引**：\`${parsed.index_file}\`\n\n` +
                    `### 📋 专栏清单：\n${lines || '*（无）*'}`
          };
        } else {
          return { result: `❌ UP 主专栏抓取失败：${parsed.message || raw}` };
        }
      } catch {
        return { result: raw };
      }
    },
    output: textOut()
  }));

  // 工具 6：UP 主最新动态批量合集
  disposers.push(ctx.tools.register({
    name: 'bili_fetch_space_dynamics',
    description: '【UP主最新动态批量提取合集】给定一个 UP 主的主页链接（space.bilibili.com）或纯数字 UID，自动拉取该 UP 主最新的一批动态（视频投稿/纯文字/图文/转发等），逐条提取正文、配图、互动数据与评论树（前60%热门或100%全量），一键生成系列 Markdown 笔记合集，并自动构建带对比表格与内链跳转的《00_【UP主动态总览】》汇总导航页。典型触发句式：“看看这UP主最近发了啥”、“拉取XX的最新动态”、“整理下这个UP主的动态”、“关注下XX的空间动态”。注意：输入是 UP 主主页链接或 UID；若输入是单条动态链接（t.bilibili.com）请改用 bili_extract_dynamic。',
    parameters: {
      type: 'object',
      properties: {
        target: {
          type: 'string',
          description: 'UP 主主页链接（如 https://space.bilibili.com/9458053）或纯数字 UID。'
        },
        count: {
          type: 'number',
          description: '拉取的最新动态条数，默认为 6 条（建议 1~20 条）。'
        },
        comment_mode: {
          type: 'string',
          description: '每条动态的评论抓取模式：hot_60（前60%热门，默认）/ all_100（全量抓取100%）。'
        },
        max_comments: {
          type: 'number',
          description: '每条动态提取的评论数量上限，默认为 15 条。'
        },
        include_replies: {
          type: 'boolean',
          description: '是否包含各主楼评论下的全部楼中楼回复：对每层逐页补齐至全量（默认为 true；设为 false 可跳过以加速）。'
        },
        output_dir: {
          type: 'string',
          description: '生成的笔记目录。若不填，在插件默认输出目录下自动创建 UP主动态_作者名_日期 文件夹。'
        },
        cookie: {
          type: 'string',
          description: '可选：临时指定的 B站 Cookie。'
        }
      },
      required: ['target']
    },
    async execute(args) {
      const cliArgs = ['space', String(args.target).trim()];
      if (args.count) {
        cliArgs.push('--count', String(Math.max(1, Math.min(50, Math.round(Number(args.count))))));
      }
      if (args.comment_mode) {
        cliArgs.push('--comment-mode', String(args.comment_mode).trim());
      }
      if (args.max_comments) {
        cliArgs.push('--max-comments', String(Math.max(1, Math.min(500, Math.round(Number(args.max_comments))))));
      }
      if (args.include_replies === false) {
        cliArgs.push('--no-replies');
      }
      if (args.output_dir) {
        cliArgs.push('--output-dir', String(args.output_dir).trim());
      }
      if (args.cookie) {
        cliArgs.push('--cookie', String(args.cookie).trim());
      }

      const raw = await runPy(cliArgs, process.cwd());
      try {
        const parsed = JSON.parse(raw);
        if (parsed.status === 'success') {
          let lines = '';
          for (const dyn of (parsed.dynamics || [])) {
            lines += `- [${dyn.title}](https://t.bilibili.com/${dyn.dynamic_id}) (${dyn.dyn_type}) - 评论 ${dyn.comment_count} 条\n`;
          }
          return {
            result: `✅ UP 主最新动态批量提取完成！\n\n` +
                    `👤 **UP主**：${parsed.up_name} (UID: ${parsed.up_mid})\n` +
                    `📊 **已拉取动态数**：${parsed.dynamics_count} 条\n` +
                    `📁 **合集目录**：\`${parsed.output_directory}\`\n` +
                    `📑 **总览索引**：\`${parsed.index_file}\`\n\n` +
                    `### 📋 动态清单：\n${lines || '*（无）*'}`
          };
        } else {
          return { result: `❌ UP 主动态提取失败：${parsed.message || raw}` };
        }
      } catch {
        return { result: raw };
      }
    },
    output: textOut()
  }));

  return () => {
    for (const d of disposers) {
      try { d(); } catch {}
    }
  };
}
