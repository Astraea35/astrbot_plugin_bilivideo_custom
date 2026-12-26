# Changelog

## v2.5.3 · 修复视频总结自动降级（2026-12-26）

- OpenAI 原生视频必须实际读到画面或音频；中转站或模型只返回文字、元数据或读取诊断时，继续尝试可用的画面、字幕和音频转写。
- 修复 Client 模式抽帧图片的重复编码，并修正 Server 文件上传的请求头。
- 当画面模型明确表示未收到内容时，继续尝试字幕和音频转写，并在结果中标注实际使用的依据。

## v2.5.2 · OpenAI 原生视频理解（2026-12-25）

- 新增 OpenAI Responses API `video_read` 后端，复用 AstrBot 已配置的 OpenAI Provider、模型、密钥、代理和自定义请求头。
- 支持 Server 执行：临时上传视频、调用原生视频读取并在完成后删除远端文件。
- 支持 Client 执行：视频保留在本地，按模型返回的元数据、时间段、帧率、裁剪和音频请求用 FFmpeg 提取后逐个回传。
- `video_native_execution=auto` 默认先尝试 Server；中转站明确不支持文件上传或视频能力时切换 Client，认证、限流和网络超时不重复切换协议。
- 原生视频失败后继续使用已有的字幕、ASR、自适应抽帧回退；结果和缓存区分 OpenAI Server、OpenAI Client 与 Gemini 原生路径。
- 原生配置页与插件控制台增加执行方式和视频模型路由选项；补充本机 Responses 模拟服务测试、临时文件清理、Client 多轮读取和能力回退测试。

## v2.5.1 · 修复总结图片排版（2026-12-12）

- HTML 清洗依赖 `nh3` 无法加载时停止截图，发送文字总结；控制台配置检查提示补装插件依赖。
- 分页图片保留原视频标题，清洗后保留精选评论卡片的布局。

## v2.5.0 · 任务诊断与页面流程重构（2026-12-09）

- 控制台首页改为“平台连接”“最近总结”“订阅运行”三个日常入口；认证区区分未保存、已保存但未验证、验证成功和失败，保留凭据不回显与页面外观入口。
- 视频分析入口统一为“字幕 / 转写”“字幕与画面”“原生视频”，兼容旧 `subtitle`、`frames`、`native` 配置，并展示主模型来源、有序备用模型及保存后的生效时机。
- 新增有界、原子写入且脱敏的运行记录，最多保留 48 条；记录实际下载来源、字幕 / ASR / 视觉依据、模型尝试顺序与回退原因、耗时、渲染和发送结果。URL 去除查询参数，不保存 Cookie、聊天原文、本机路径或带签名链接。
- 普通消息发送记为“已提交 AstrBot”，QQ 合并转发回读成功后记为“已发送”；渲染部分失败或发送失败会把整体任务标为部分完成。插件重载后，未结束任务标记为“结束状态未知”。
- 新增无副作用配置检查与用户明确触发的单条媒体测试。媒体测试复用实际总结管线并强制绕过缓存，结果只回到网页，明确提示下载、转写、画面分析和模型计费，绝不记为 QQ 已投递。
- 最近总结详情和订阅运行共享调度快照；网页支持清空运行记录，只删除状态记录，不触碰配置、凭据、订阅、缓存或背景图。
- 保留生产部署中的 B站 IPv4 下载兜底、抖音高优先级监听、BCut HTTP 412 重试，以及平台字幕超时后继续尝试智能字幕和 ASR 的行为。

## v2.4.34 · 抖音视频双路下载（2026-12-02）

- 通过浏览器访客会话处理抖音短链和视频页。优先从作品详情取得视频，无法使用时尝试播放器加载的媒体，必要时合并音视频。
- 音频转写和画面总结共用下载流程，沿用现有视频理解的时长、大小和画质设置。

## v2.4.33 · 视频总结统一使用简体中文（2026-11-18）

- 明确要求视频总结的章节标题、正文、引用和末尾 AI 总结使用简体中文；繁体字幕、语音和画面文字不再作为输出繁体的依据，英文专有名词仍按原规则保留。
- 字幕 / ASR、抽样画面、按需补看和原生视频理解复用同一语言要求，覆盖简洁、专业、详细三种总结模式。原视频标题和作者名仍保留平台原文。
- 总结缓存版本升级为 5，旧版总结在下次请求时自动重新生成，避免继续命中历史繁体总结；保留订阅记录和推送进度。

## v2.4.32 · HTML 清洗及既有测试修复（2026-11-14）

- 使用 `nh3` 对总结正文执行 HTML 白名单清洗，清除脚本、事件处理属性、iframe 等活动内容，过滤危险协议、本地文件路径及可加载资源的行内 CSS 属性；保留正常 Markdown、表格、评论图片与主页网格的安全样式。
- 模型名称和页脚时间统一转义；模型名称中的反斜杠不会再被正则替换当作分组引用。清洗依赖未安装时按转义文本渲染，不放行原始 HTML。
- 为主页、点播、翻页、全局订阅、卡片样式和直播通知补齐短英文别名，并同步命令帮助。
- 接口异常测试覆盖主接口失败后的备用请求及恢复成功；排版测试改为真实 Chromium 下的明暗主题标题可见性、卡片宽度和垂直排列校验。
- 全量测试 548 项通过、0 项失败，包含编码协议、畸形标签、缺失依赖及实际截图中的正文与页脚注入回归测试。

## v2.4.31 · 测评视频按需补看（2026-11-14）

- 画面总结默认先提供低分辨率预览，由模型请求指定时间的高清帧或原始画面的局部区域；复用 AstrBot 图片接口，不依赖渠道原生工具调用。
- 预览结合时间覆盖与场景变化候选，模型可提前结束；强制校验补看时间、裁剪区域、重复请求、图片总预算和轮数。模型不遵守补看格式时按已有图片总结并提示，最终总结失败时仍遵循字幕回退设置。
- 默认改为 12 张预览、48 张图片总预算、3 轮补看、1080p 下载高度上限、1280 像素补图宽度、3600 秒视频时长及 256 MiB 文件上限；整次请求超时默认为 600 秒。默认总结入口继续为字幕，已保存的旧值保留。
- 设置说明明确区分插件按需补看与 Gemini 原生 Agentic，区分视频时长、请求限时、文件大小及图片预算；多轮重复传图可能增加计费，不承诺抓全所有图表或节省固定比例。
- 结果显示实际图片数与补看轮数；缓存按新策略、预览数、轮数、画质隔离，并使旧版缓存失效。补充规划校验、提前停止、预算、异常、取消、缓存及真实高清裁剪测试。

## v2.4.30 · 复用 AstrBot 原生视频接口配置（2026-11-13）

- 原生配置页和插件控制台移除 Gemini 原生接口地址和配套密钥，删除独立的接口与认证覆盖逻辑。
- 原生视频直接复用所选 AstrBot Gemini 原生提供者的接口、密钥、模型、代理和自定义请求头；反代统一在 AstrBot 中配置。
- 旧接口字段不再读取、回显或接受修改；非 Gemini 原生提供者按原有回退设置处理。

## v2.4.29 · 清理各功能的模型名称覆盖（2026-11-13）

- 原生配置页和插件控制台移除视频理解、酷安、知乎及动态摘要的手填模型名称，保留各功能的 AstrBot 提供者选择。
- 删除配置解析、模型调用参数、Gemini 原生视频模型覆盖及缓存中的旧字段；模型名称统一来自所选 AstrBot 提供者。
- 旧模型名称字段不再读取或通过控制台回显、修改；如需切换模型，请在 AstrBot 中配置后选择相应提供者。

## v2.4.28 · 统一模型选择（2026-11-13）

- 原生配置页和插件控制台移除重复的“指定内置模型标识”字段；默认模式始终跟随 AstrBot 当前默认模型，指定模式使用“AstrBot 指定平台”。
- `/总结模型 <Provider ID>` 同步保存指定平台模式与平台标识；恢复默认时清除平台选择，重载后保持一致，兼容备用模型包装。
- 不再读取旧的 `llm_provider_id` 字段；原先通过该字段指定模型的用户请改在指定平台中选择。

## v2.4.27 · 移除自定义 OpenAI 接口（2026-11-13）

- 原生配置页和插件控制台移除自定义 OpenAI 兼容接口选项，以及独立的接口地址、密钥、模型名称和温度字段。
- 删除独立 OpenAI 请求实现及相关分支，统一调用 AstrBot 当前默认模型或指定平台，保留有序备用模型切换。
- 旧版自定义接口模式回到 AstrBot 默认模式，旧接口字段不再使用或通过控制台回显；Gemini 原生视频专用配置继续保留。

## v2.4.26 · 可选视频理解（2026-11-13）

- 保留默认字幕 / ASR 总结，新增字幕＋限量抽帧及 Gemini 原生视频两种总结依据。
- 原生视频提供自动 / Static / Agentic，支持 Gemini 反代、文件上传和小视频内联回退；不把模型名称当成渠道能力证明。
- 结果标注实际依据、回退情况和未经渠道确认的 Agentic；按模型、模式与配置隔离缓存。
- 增加媒体大小、时长和画面数限制，串行媒体处理，清理本地临时文件并尝试删除远端上传。
- 原生配置页和插件控制台提供开关；补充模式、反代回退、缓存、取消、上传清理与真实 FFmpeg 抽帧测试。详见 [视频理解说明](docs/video-understanding.md)。

## v2.4.25

- 原生配置页与插件控制台的固定选项统一使用中文标签，覆盖总结风格、音频质量、主题、模板、清晰度、图片格式、订阅列表绘制及访问范围。
- 接口地址、接口密钥、模型标识、生成温度和访问令牌等标题补充中文说明；控制台的栏目标题、登录状态与调度状态同步中文化。
- 保留模型名称、语言代码和模板变量等实际配置值；旧版带说明文字的模板设置自动转换为模板标识，保留原来选择的风格。

## v2.4.24

- 提供者下拉选项改为中文标签，保留原有配置值。
- 备用模型复用 AstrBot 原生多选选择器，支持调整顺序；主模型失败后依次尝试备用模型，成功即停止，兼容旧的单模型配置。插件控制台同步支持多选。

## v2.4.23

- 备用模型使用 AstrBot 原生模型选择器；插件控制台同步读取已配置的对话模型，支持下拉选择并保留已有 Provider ID。
- 指定模型优先通过原生 `Context.llm_generate` 调用；旧版 AstrBot 使用原生 `get_provider_by_id`，失效 ID 明确报错。
- 修复备用请求继承主模型名称的问题，备用调用使用其在 AstrBot 中的模型配置，并保留原始提示词、会话和图片输入。
- 在本机运行中的 AstrBot 实测主模型故障切换、备用模型失效报错及主模型正常时跳过备用；补充模型调用与控制台模型列表测试，更新旧模型命令测试的管理员权限模拟。

## v2.4.22

- B站 AI 字幕改用 WBI 签名的 `/x/player/wbi/v2` 接口，避免旧 `/x/player/v2` 对同一 BV/CID 返回其他视频字幕的实测错配；签名不可用时回退音频 ASR，不退回旧接口。
- 修复单段较长中文主题的标题跳过相关性校验的问题，防止苹果智能等视频使用完全无关的字幕生成总结；不符时沿用音频 ASR 回退。
- 总结校验只使用实际章节内容，不把首行标题及章节前引用标题的说明当作相关证据；内存缓存、磁盘缓存和新生成结果统一校验，错误缓存按需淘汰。
- 新生成总结的首行标题和作者使用 B站真实视频资料，避免把字幕听写错误或模型猜测的作者名写进图片。
- 补充 `BV1ooxS6qE42` 苹果智能视频错配水蛭内容的回归测试，覆盖字幕回退、内存/磁盘错误缓存及模型返回不符内容的拦截。

## v2.4.21

- 修复图片格式设置：WebP 在新版 Playwright 中直接输出，旧版自动回退 Pillow 转码；JPG、PNG 使用正确文件后缀和编码。
- 默认长图格式改为 WebP，默认质量为 95；Pillow 降级、动态卡片和订阅列表同步遵循格式设置。
- 修复 Pillow 降级渲染缺少 `BLOCK_GAP` 导致的渲染异常。

## v2.4.20

- 网页或 JSON 元数据提取遇到 TLS EOF、连接重置、超时时，等待 1、2 秒额外重试两次；证书验证、403/412 和 FFmpeg 错误不进入此重试。音频传输使用 yt-dlp 自身的两次重试，避免再叠加整段下载重试。
- 网络失败通知不再当作总结成功：保留旧 `last_bvid`，将恢复状态持久化，随后按 5、15、60 分钟间隔最多补试三轮。同一视频不重复发送失败通知，成功投递总结后才清除待恢复状态；扫描进度可能使执行时间延后。
- 每个 UP 只跟踪最新视频的恢复状态，新视频优先；已被旧版本标记为已推送的历史失败不会自动重做。非网络错误沿用原来的最终通知行为。
- 移除 FFmpeg 定位结果缓存，显式传递当前进程 PATH 找到的工具目录，找不到时使用内置后备；区分音频转换错误与下载断连，避免误报版权或视频已删除。
- 跳过不存在的平台会话，避免失效订阅继续触发视频下载。
- 73 项相关测试通过，并真实下载、转换和全段解码约 20 分 30 秒的视频音频。本版本增强断连容错，不代表上游网络问题已经根治。

## v2.4.19

- 修复正确音频转写因品牌识别差异或标题改写而被误判为内容不符的问题，例如 `WorkBuddy` 被必剪识别成 `work body`、标题“四区兄弟”被识别成“四驱兄弟”。
- 标题与正文存在至少两个不同中文双字片段时，也视为相关性证据，统一适用于字幕、音频转写、总结正文和缓存检查；单个双字片段不足以放行，保留无关内容拦截。该校验仍是词语启发式，不等同于语义判断。
- 增加两条真实转写与单个短词重合的回归测试，52 项相关测试通过；两条真实音频转写用本机配置模型重放后均成功生成总结，内存与磁盘缓存读取验证通过，未发送聊天测试消息。

## v2.4.18

- 修复含 Kimi、Gemini 等英文名称的中英混合标题被相关性校验跳过的问题，兼顾含型号的英文标题，并保持对泛化标题的保守判断。无关字幕在调用模型前回退音频 ASR；音频转写仍明显不符时停止生成，不将已知错误素材交给模型。
- 内存缓存与磁盘缓存都检查总结正文，不能用正确的首行标题掩盖无关正文；ASR 失败或总结不符重试耗尽时移除相应转写缓存。
- 总结缓存增加版本标记，旧版总结会在更新后按需重新生成，避免继续复用错误结果和旧长篇输出。
- 参考 storyAura 上游 `821cbec` 的模式约束，删除“尽可能多记录”的全局要求，限制章节信息密度、逐句复述与重复结论。额外为简洁/专业/详细模式分别加入 600/1200/1800 字的提示词篇幅要求，并同时遵守用户设置的更小上限；这些要求依赖模型执行，原有生成后截断仍保留。
- 补充 Kimi 标题与育儿/歌词错配、内存/磁盘/旧版缓存、ASR 回退失败及提示词回归测试；使用 `BV17BHA68Egy` 的真实音频验证得到 150 段 AI 早报内容，未发送聊天测试消息。

## v2.4.17

- 修复必剪返回成功但未识别出语音时，笼统提示“视频转写失败”的问题；现在明确提示没有可用字幕、未识别出语音及无法仅凭画面总结的限制，不凭标题或简介编造视频总结。
- 统一必剪上传、任务创建和结果查询的模型编号；验证识别状态码和结果结构，服务错误不会被误判成没有语音。
- 补充转写结果、失败阶段及接口错误码日志；转写失败或空结果时清理已下载音频。
- 使用反馈视频的 56 秒音频复现 `SUCCESS / statusCode=0 / utterances=[]`，补充正常语音、空结果、异常响应及音频清理回归测试。

## v2.4.16

- 修复 QQ 合并转发只剩封面和视频资料、总结长图被静默丢弃的问题。当前 NapCat 4.18.41 环境实测单边 29999 像素可发送、30000 像素失败，宽高均如此；这不是 QQ 官方公开标准。
- Playwright 按实际输出像素分图：单边最多 28000、总像素最多 6400 万，并优先在段落边界切分。即使关闭章节分页、只有一个超长章节，也执行安全分图。
- QQ 视频总结和综合总结发送后回读合并转发，核对节点和图片；兼容首次回读暂为空。订阅只有确认完整投递后才更新视频去重记录，缺失平台返回 false 时也保留待推送。
- 增加真实浏览器分图、QQ 投递校验及订阅不完整时保留重试的测试；记录实测方法和适用边界于 `docs/qq-image-limits.md`。

## v2.4.15

- 视频订阅总结发生内容不符、AI 超时等错误后，分别等待 5、10、15 秒，最多额外自动重试 3 次。
- 重试期间不推送失败消息；成功后正常推送总结，重试全部失败才发送一次错误通知，并附上视频链接和重试次数。
- 补充订阅重试成功、耗尽、取消任务及仅提醒订阅的回归测试。

## v2.4.14

- Telegram 视频总结全面实现单条图文一体化消息，封面图通过富媒体卡片直接嵌入消息顶部，杜绝消息拆分与独立多发
- 完整恢复并聚合所有信息块：视频标题、封面预览、详细元数据卡片（UP主、时长、简介、发布时间、全量交互数据、直达链接）、AI 视频总结核心要点、以及前排精选热门评论区与二级回复
- 采用连续引用卡片背景风格（`>` 语法），去除大面积多余空行，手机端阅览紧凑优雅
- QQ 端合并转发多节点消息及 Playwright 长图排版 100% 保持原生不变

## v2.4.13

- v2.4.13 优化 Telegram 动态与视频图文一体化、连续引用块背景卡片排版

## v2.4.12

- 优化 Telegram 平台文字排版，采用现代 3D 卡片式布局（Emoji 徽标、引用强调块、等宽数据胶囊、拟真进度条）
- 适配 Telegram 单条消息图文一体化（Photo + Caption），图文不再拆分成多条消息发送

## v2.4.8

- 修复 B 站新视频发布初期 AI 字幕接口缓存污染导致视频总结内容不符（与标题脱节）的问题。
- 增强 `get_bilibili_ai_subtitle` 的有效性校验（增加时长覆盖率下限 $\ge 65\%$、起始时间及语音密度校验），校验不通过时自动无缝回退至音频下载与必剪 BCut ASR 精准转写。
- 导出 `build_combined_summary_prompt` 辅助函数并完善相关单元测试。

## v2.4.7

- 修复视频简介过长被 100 字符强制截断导致网盘链接等信息丢失的问题。
- 视频简介默认不截断（完整展示），并在设置与 WebUI 面板中新增 `detect_desc_max_len`（简介截断最大字数）配置项，支持自定义截断上限（0 为不限制）。

## v2.4.6

- v2.4.6 自动更新

## v2.4.5

- v2.4.5 自动更新

## v2.4.4

- 本次更新集中修复了近期发现的多项核心指令崩溃、大模型 AI 工具调用异常、重连静默模式启动报错，以及 WebUI 配置保存丢失等问题，大幅提升了插件的稳定性与用户体验。
---
- ### 🐛 重点 Bug 修复
- #### 1. 🛠️ AI 扩展工具（Function Calling）全面修复
- **热门视频与动态查询**：修复了大模型在调用 `bili_search_hot_videos`（热门视频）和 `bili_get_user_dynamics`（UP 主近期动态）时，因底层客户端方法未适配抛出 `AttributeError` 的崩溃问题。
- **新增全站热门接口**：接入 B 站官方热门视频 API 端点（`get_hot_videos`），支持按页码和数量拉取全站高热视频。
- **动态解析过滤优化**：修复大模型查询 UP 主动态时因默认订阅过滤规则误将所有动态拦截的问题，现可正常返回图文、专栏、转发等全类型动态结构化文本。
- #### 2. ⚡ 核心指令与管理员命令修复
- **卡片样式切换**：修复 `/bili_card_style` 与 `/卡片样式` 因缺少 `parse_command_args` 导入导致的 `NameError` 报错，并清理了文件 UTF-8 BOM 字符。
- **全局订阅指令**：修复 `/bili_global_sub`（`/全局订阅`）因缺少 API 模块导入导致无法通过 UID 或用户名全局订阅的崩溃问题。
- #### 3. 🛡️ 插件启动与生命周期稳定性优化
- **重连静默初始化修复**：修复当启用 `reconnect_silent` 且距上次推送时间较长时，在启动阶段同步调用异步协程引发 `TypeError: object of type 'coroutine' has no len()` 导致插件加载崩溃的问题。
- **服务实例安全性**：规范 `_download_task` 初始化时机，防止在未触发热重载前调用 `shutdown()` 抛出 `AttributeError`。
- **重试机制优化**：移除了热重载中对视频总结生成的冗余多层嵌套重试包装，避免长时间阻塞事件循环。
- **动态监听器空指针防范**：优化 AI 工具注册阶段的空值判定，避免 `dynamic_listener` 未就绪时的属性访问报错。
---
- ### ✨ 功能增强与细节优化
- **📢 开播 @全体成员 修复**：在直播开播推送消息链中正确集成 `AtAll` 组件。开启 `/订阅开播@全体` 后，UP 主开播时将正常提醒全体成员（下播通知不会打扰）。
- **🌐 WebUI 配置项补齐**：在 WebUI 后台配置分组中补充了 `enable_bilibili_ai_subtitle`（B 站官方 AI 字幕优先）、`summary_featured_comment_count`（精选评论数）及 `summary_comment_reply_count`（评论楼中楼数），防止在网页端保存设置时配置项被意外过滤丢失。
---
- ### 📦 变更文件一览
- `bilivideo/api/endpoints.py`
- `bilivideo/core/constants.py`
- `bilivideo/bili_services.py`
- `bilivideo/handlers/style_switch.py`
- `bilivideo/handlers/admin_commands.py`
- `bilivideo/services/listener.py`
- `bilivideo/tools/bili_hot_video.py`
- `bilivideo/tools/bili_user_dynamics.py`
- `bilivideo/tools/registry.py`
- `bilivideo/webui.py`
- `main.py`

## v2.4.3

- v2.4.3 自动更新

## v2.4.2

- 新增知乎

## v2.4.1

- 修改设置排布

## v2.4.0

- 设置中新增单独的 "平台开关" 分组。用多选列表分别控制：B站、YouTube、抖音、酷安。关闭任一平台后，该平台的手动 /总结 和裸链接自动识别都会跳过。B 站、抖音、酷安自动识别均已接入各自平台开关。帮助、状态和 YouTube 登录提示也改为读取新的平台开关。旧 enable_multi_platform 配置仍兼容：旧配置开启时会自动映射为四个平台全部开启。

## v2.3.9

- 新增酷安

## v2.3.8

- v2.3.8 自动更新

## v2.3.7

- v2.3.7 自动更新

## v2.3.6

- v2.3.6 自动更新

## v2.3.5

- 添加UI界面

## v2.3.4

- v2.3.4 自动更新

## v2.3.3

- 加入 /检查更新、/订阅列表 等常用命令。
- 修正开播提醒示例为 UID 用法。
- 合并重复说明，重排为“常用指令”和“订阅使用规则”。
- 将“视频自动总结”与“动态摘要按全局配置”区分显示。
- Pillow 版类型说明改为两行，减少横向溢出。

## v2.3.2

- 已接入动态 AI 摘要。启用后，每条动态推送会在原卡片或文本后附加 🤖 AI 摘要；失败不会阻断原推送。
- 已支持专用 Provider 和模型名。填写动态摘要 Provider 时优先使用它；留空则复用插件主模型。模型名会传给支持该参数的 Provider
- 已支持多模态。启用后会将动态图片 URL 传给视觉模型：
- OpenAI 兼容模型使用视觉消息格式。
- AstrBot Provider 调用 image_chat 或 multimodal_chat。
- 不支持视觉输入时自动降级为文字摘要，不影响原动态推送。
- 已移除 runtime_state.json 这套第二状态来源。自动识别开关与模型切换命令现在都写回 AstrBot 配置，并同步更新当前运行配置
- 订阅列表渲染已改为只读取 services.config.sub_list_render_method，不再绕过统一配置
- 此前无效的网页控制台也已删除。

## v2.3.1

- 经典风格统一为四边 10px 留白，移除了仅左/上/下生效的外边距。
- 粉色风格移除了固定 600px 卡片宽度，改为填满带内边距的画布。
- 简约风格补充最大宽度限制，避免边框突破内容区。

## v2.3.0

- v2.3.0 自动更新

## v2.2.9

- 时推送现在始终发送回创建订阅的原群聊/私聊，平台标识从订阅会话自动读取，不再使用或猜测 platform_prefix。
- 配置页已移除“推送平台前缀”“推送 QQ 群列表”“推送 QQ 号列表”。
- 旧 push_targets 缓存不再参与视频推送。
- /推送列表 现在仅列出有订阅的群聊和私聊，不展示 UP 订阅内容。
- /移除推送 <序号> 改为删除该会话的全部订阅，仍限定 AstrBot 管理员。
- 已移除“添加推送群/号”命令入口，并更新帮助与 README。

- v2.2.7 自动更新

- 在 [scheduled_push.py](D:\\飞牛双向同步\\AstrBot插件\\biliVideo视频总结2.0-整合bilibili魔改版本\\astrbot_plugin_bilivideo_custom\\bilivideo\\handlers\\scheduled_push.py) 增加投递目标、成功回执和 30 秒超时日志。重载后再测试，会出现以下之一：
- delivering scheduled push ... target(s): [...]：显示实际发往的会话。
- scheduled push delivered to ...：AstrBot 已接受发送请求。
- push to ... failed 或 timed out：可直接据此继续处理。

## v2.2.5

- AI 模型报错后的整流程自动重试会复用已提取的字幕，不再重复下载字幕或执行 ASR。
- 缓存按视频 ID（无 ID 时按 URL）保存 6 小时，最多 64 条。
- /总结清缓存 会同时清除总结缓存和字幕缓存。
- 新增回归测试，验证首次模型失败、再次调用成功时转写只执行一次。

## v2.2.4

- 默认检查间隔从 600 分钟改为 10 分钟。
- 只有至少一个推送目标发送成功后，才记录该视频为已推送。发送/总结临时失败时，下次检查会自动重试，不会被静默跳过。

## v2.2.3

- 新配置页字段：push_user_list、push_group_list
- 原来的旧字段不再展示，只在旧配置尚未产生新字段时兼容读取
- 新列表为空时会真正清空推送目标，不再回退到旧字符串

## v2.2.2

- 允许自动总结的用户白名单 已确认是遗留配置，之前完全不生效，现已从插件设置中移除。
- 推送 QQ 群列表 与 推送 QQ 号列表 也已改成 AstrBot 原生列表控件，支持逐项添加和批量导入，不再需要逗号分隔。旧的逗号文本配置仍可兼容读取。

## v2.2.1

- 已改为 AstrBot 原生列表控件：
- 总访问名单
- 手动总结名单
- 自动总结名单
- 现在每项会显示“添加更多/批量导入”的列表编辑界面，不再需要逗号分隔。解析层原本已支持列表，旧的逗号分隔配置也仍兼容。

## v2.2.0

- 设置页现在有“总访问 / 手动总结 / 自动总结”三套范围，每套均为 全部、仅私聊、白名单、黑名单，名单统一填写群号或用户 ID，精确匹配会话或发送者。手动与自动总结必须先通过总访问范围，无法越过总开关。用户订阅时若不具备自动总结权限，会直接保存为“仅推送提醒”；定时推送和手动检查更新也会二次校验，并自动关闭已失效订阅的自动总结。登录、登出、模型切换、缓存清理、识别开关、推送目标、全局订阅、卡片样式、直播 @全体等已改为仅 AstrBot 管理员可执行。保留旧的 group_list、summary_command_* 配置读取兼容，旧配置不会立即失效。已新增权限、旧配置迁移和订阅授权持久化测试；配置 JSON、全部 Python 文件语法及核心断言均通过。

## v2.1.7

- 修复订阅逻辑，/订阅不再覆盖已有订阅类型，改为合并去重；已订阅动态后执行/订阅 319785096 现保留动态并新增视频，重复订阅不产生重复记录；/取消订阅 动态 仅移除该类型，保留其他类型，仅当最后一个类型被移除时删除整个订阅；订阅数量上限仅限制新增UP主，已存在的UP主可继续增加类型；相关改动位于manager.py、subscription.py，并增加回归测试，重启插件后生效。

## v2.1.6

- v2.1.6 自动更新

## v2.1.5

- v2.1.5 自动更新

## v2.1.4

- 修复全部base64上传

## v2.1.3

- v2.1.3 自动更新

## v2.1.2

- v2.1.2 自动更新

## v2.1.1

- v2.1.1 自动更新

> 本次更新实现了抖音与 B站 在自动识别、自动总结、权限控制、合并转发上的**体验完全对齐**，
> 并对渲染底层的空白冗余进行了精细化修剪。

### Added

- **抖音自动识别**：支持群聊/私聊裸发抖音链接（短链/长链），自动抓取标题、作者、封面、互动数据。
- **抖音自动总结**：在 `detect_auto_summary` 开启时，自动为抖音视频生成 AI 总结，并完整支持 `auto_summary_mode`（all / private_only / whitelist / blacklist）。
- **抖音合并转发**：开启 `enable_forward_message` 后，抖音的“卡片信息 + AI 总结”会被优雅打包为聊天记录（与 B站 体验完全一致）。
- **yt-dlp 元数据后备**：抖音 HTML 解析失败时自动降级到 yt-dlp 提取元数据，解析成功率提升至 99%。
- **底部模型标签内嵌**：总结图片底部的“总结模型”信息已合并到页脚左侧，不再单独占用一行，图片更紧凑。

### Fixed

- **修复 `BilibiliHTTPClient` 无 `get` 方法**：抖音裸链接自动识别不再因 `AttributeError` 静默崩溃（已替换为 `aiohttp`）。
- **修复 `constants.py` 资源路径错误**：`PROJECT_ROOT` 少回退一层目录导致动态卡片模板/Logo 加载失败的问题已解决。
- **修复 Cookie 持久化竞态**：扫码登录后凭据会可靠写入磁盘，不再因“即抛即忘”导致重启后登录态丢失。
- **修复 `shutil.rmtree` 阻塞事件循环**：AI 搜索下载目录的自动清理已改为 `asyncio.to_thread` 异步执行。

### Dependencies

- 新增 `jinja2>=3.0`（动态卡片渲染必备依赖，此前遗漏）。

### Removed

- 移除 `assets/templates/listener.py` 冗余文件（与 `services/listener.py` 重复，且位置错误）。
# Changelog

All notable changes to this plugin are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## v2.0.0 — Architecture refresh

> Major refactor. **Backward-compatible** for end users (commands and
> config keys preserved) but a complete restructure under the hood.

### Added

- New layered package `bilivideo/` with clear single-responsibility modules:
  `core`, `api`, `auth`, `parsing`, `transcription`, `downloader`, `llm`,
  `summarize`, `render`, `messaging`, `subscription`, `access`, `cache`,
  `handlers`, `tools`.
- Typed configuration via `PluginConfig` dataclass with validation,
  enum-restriction and clamping (no more `dict.get()` everywhere).
- Structured exception hierarchy (`BiliVideoError`, `NetworkError`,
  `TranscriptionError`, `LLMError`, …) — user-friendly messages now ride
  on the exception itself instead of substring-matching.
- LRU + TTL + single-flight cache (`LRUTTLCache`) shared by the WBI key
  fetcher and `get_video_info`.
- Shared `aiohttp.ClientSession` plus exponential-backoff retries for
  every B 站 API call.
- Per-user cooldown tracker for `/总结` (default 8 s, configurable).
- In-flight deduplication (`InflightDeduper`) to fold concurrent requests
  for the same BV into a single underlying job.
- Atomic `JsonStore` (tempfile + `os.replace` + `fsync`) for the
  subscription/push-target file — no more half-written JSON on crash.
- Full PyTest suite with 71 tests covering URL extraction, pagination,
  smart truncation, message parsing, subscription persistence, cooldown,
  LRU cache, in-flight deduplication, access control, and config.
- `pyproject.toml` with Ruff + MyPy + PyTest configuration.
- `user_cooldown_seconds`, `llm_temperature`, `image_width`,
  `forward_bot_name`, `forward_bot_uin`, and `trigger_keywords` config
  options.

### Changed

- `main.py` shrunk from ~2,000 lines to ~160 lines; it now only registers
  AstrBot commands and forwards them to handlers.
- `metadata.yaml` repo URL fixed (it previously concatenated a stray
  `yt-dlp` token, breaking the link).
- `requirements.txt` now lists `segno` (was implicitly required by the
  QR-login flow but missing from the manifest).
- `_conf_schema.json` reorganised with per-section `[xxx]` description
  prefixes for UI grouping; values now validated/clamped on load.
- Cookie storage hardened: atomic writes + `chmod 0600` on creation.
- Auto-detect (`on_all_message`) is now a small composition of typed
  helpers (`MessageContext`, `TriggerSet`, URL extractor) instead of
  ~300 lines of nested branches.
- WBI signing is single-flight: concurrent requests share one fetch.
- Scheduler iterations include jitter so multi-instance deployments don't
  thunder simultaneously.

### Fixed

- `audio_meta.file_path` access on the subtitle-only path no longer
  raises `AttributeError`.
- Short-link resolution now uses async aiohttp throughout (was blocking
  the event loop with `requests.head`).
- `get_uploader_info` failures now fall back gracefully through video
  lookup → search result → UID-based placeholder, mirroring the original
  intent without the duplicate code.
- Quote/reply detection: trigger keywords are configurable; the hard
  intercept for `[CQ:reply` and `[引用消息]` is preserved.
- `metadata.yaml` `name` is now lowercase `astrbot_plugin_bilivideo`
  (was camelCase `astrbot_plugin_biliVideo`). This unblocks installation
  on case-insensitive filesystems (Windows/macOS APFS) where the
  AstrBot extractor would otherwise hit "directory already exists" —
  closes [#14][issue14].

[issue14]: https://github.com/storyAura/astrbot_plugin_biliVideo/issues/14

### Security

- `bili_cookies.json` is created with mode `0600` (was 0644) so SESSDATA
  isn't world-readable on shared servers.
- Cookie loading no longer surfaces SESSDATA values in debug logs.
- Reduced surface for prompt-injection: search results pass through a
  typed dataclass before reaching the LLM, with `<em>` highlighting
  stripped server-side.

### Removed

- Module-level mutable globals (`_wbi_cache`, `_font_face_cache`)
  replaced by encapsulated caches.
- Legacy `services/`, `downloaders/`, `transcriber/`, `utils/`, `gpt/`,
  `models/` directories — their contents now live in the new
  `bilivideo/` package.

---

## v1.0.5a (2026-05-14)

- Optional summary on auto-push (`auto_push_summary`).
- Hard-intercept quoted/reply messages from re-triggering auto detection.

## v1.0.4b (2026-05-14)

- Fix `audio_meta.file_path` crash on subtitle-only path.
- Harden cleanup function to skip `None`/empty paths.

## v1.0.4 (2026-05-13)

- Fix `extract_video_id` UnboundLocalError for BCut transcript flow.
- Fix unterminated subpattern regex on `b23.tv` resolution.

## v1.0.3 (2026-05-12)

- Quote-message false-trigger fix; trigger keyword mechanism.
- Forward-message mode; long-summary pagination.
- Prefer subtitles config option.

## v1.0.2 (2026-03-01)

- AstrBot v4.17.2 compatibility, mini-app link recognition,
  `/识别开关` toggle command.

## v1.0.1

- First release.
