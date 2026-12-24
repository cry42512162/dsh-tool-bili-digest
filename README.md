# B站抓取 · bili-digest

DeepSeek Harness（DSH）侧边栏插件：抓取 B站视频、动态、专栏、UP主与关键词，提取 AI 总结、字幕、评论树与高频弹幕，并把评论分析也放进同一个面板。

## 安装

要求 **DSH ≥ 0.3.0-rc.4**，以及本机可用的 **Python 3.9+**（只用标准库；二维码依赖已内置）。

仓库地址：**https://github.com/cry42512162/dsh-tool-bili-digest**（只从 GitHub 发布，不使用 npm）

在 DSH 的插件安装入口粘贴 GitHub 安装串：

```text
github:cry42512162/dsh-tool-bili-digest#v1.9.0
```

或者在能够使用插件管理器的环境里：

```js
plugin_manager({ action: "install_bundle", target: "github:cry42512162/dsh-tool-bili-digest#v1.9.0" })
```

也可以到仓库的 Releases 页面下载 `dsh-tool-bili-digest-1.9.0.tgz`，作为本地安装包交给插件管理器。

安装并启用后，左侧栏会多出一个「**B站抓取**」入口，点开即可使用。

> DSH Desktop 自带的 Python 运行时会自动探测；如果找不到 Python，请安装 Python 3.9+ 并保证 `python`（Windows）/`python3` 在 PATH 中，或者设置环境变量 `BILI_DIGEST_PYTHON` 指向解释器。

## 界面

### 抓取

- **目标**：视频（BV / 视频链接 / av）、动态、专栏（read/cv、opus）、UP主（空间链接或 UID）、关键词。自动识别；识别不准时可以在下拉里手动改类型。
- **抓取内容**（视频类目标）：官方 AI 总结、逐句字幕、高频弹幕 TOP10。弹幕榜给出**原文精确次数**和**归一化合并数**（NFKC、去空白/符号、小写、连续重复字压缩），并注明本次实抓量与视频显示总数的差距。
- **评论范围**：热门 60% / 全量 / 自定义数量。每个主楼都会补齐**全部楼中楼**，并按 `parent` 父子关系以缩进引用树输出；同时生成 `.comments.json` 结构化附件。未抓全时会明确标出。
- **专栏模式**：`仅专栏正文` / `专栏正文 + 评论` / `仅评论`（仅评论仍保留标题、作者、互动数据和链接）。
- **范围**：UP主可选「最新动态 / 最新投稿视频 / 专栏」；关键词可选前 N 个视频和排序方式。
- **输出**：可填自定义输出目录；留空使用默认目录（首次运行 `~/BiliDigest/output`，也可用 `BILI_DIGEST_OUTPUT_DIR` 指定）。
- 运行中有进度条与日志，可随时取消。

### 账号足迹

选「视频列表 / 关键词 / UP主投稿视频」其中一种范围，输入目标账号 UID（或昵称），扫描该范围内所有主楼与楼中楼中属于该账号的发言。**B站没有按 UID 查询全站历史评论的公开接口**，所以报告只代表所选范围，并会写明覆盖的视频数与评论数。

### 雷同评论

至少 2 个视频（视频列表，或关键词搜出的前 N 个），对全量评论做归一化后精确比对；可选近似匹配（字符 3-gram Jaccard，阈值可调）。输出「雷同组」报告和 JSON，列出每个组的文案、出现次数、跨视频数、账号数及每条来源（视频 / 作者 / 时间 / 点赞 / 主楼或楼中楼 / 原评论链接）。

## 登录

点击右上角「扫码登录」，用哔哩哔哩 App 扫码并确认。也支持手动粘贴 Cookie 兜底。

- 登录态写入 `~/.dsh/bilibili_credentials.json`，与旧的 CLI / 桌面版共享
- 「退出登录」会调用官方退出接口并清除本地共享凭据
- Cookie 只在宿主进程内使用，不下发到浏览器，也不写入日志

## 数据与隐私

- 只有执行任务时才会访问 Bilibili 接口
- 评论、字幕、弹幕、专栏正文等输出全部保存在本地（默认 `~/BiliDigest/output`）
- UI 偏好保存在 `~/.dsh/bili_digest_ui.json`
- 停用插件会移除侧栏入口、原有 `bili_*` 工具，并终止正在运行的任务

## 原有 Agent 工具与 CLI

插件保留了全部原有工具：`bili_smart_extract`、`bili_extract_digest`、`bili_extract_article`、`bili_search_and_digest`、`bili_find_user_comments`、`bili_extract_dynamic`、`bili_fetch_space_dynamics`、`bili_fetch_space_articles`、`bili_config_auth`。

新版本增加了 `account` / `footprint` / `duplicates` / `user-videos` 等 CLI 子命令，以及 `--with-danmaku`、`--no-ai`、`--content-mode` 参数。Python 引擎随包内置在 `engine/`，不需要另外安装。

## 说明与限制

- 账号足迹是**范围扫描**，不是全站历史评论。
- 弹幕接口返回的是实时弹幕池的一部分，可能少于视频显示的弹幕总数。
- B站的非公开接口可能变化；遇到风控时内置了 412/429 退避重试，极端情况下仍可能缺少部分数据。
- 本插件由社区维护，与哔哩哔哩官方无关；请遵守平台规则并自行控制抓取频率。

MIT License.
