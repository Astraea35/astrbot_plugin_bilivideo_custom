const bridge = window.AstrBotPluginPage;
const state = {
  context: null,
  data: null,
  localTheme: null,
  backupOrder: [],
  runFilter: "all",
  pollTimer: 0,
};
const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];

const PLATFORM_LABELS = {
  "B站": "哔哩哔哩",
  YouTube: "YouTube",
  "抖音": "抖音",
  "酷安": "酷安",
  "知乎": "知乎",
};

const KIND_LABELS = {
  manual: "手动总结",
  auto_detect: "链接识别",
  latest_video: "最新视频",
  subscription: "订阅任务",
  web_test: "网页测试",
  youtube: "YouTube",
  space_video: "主页视频",
};

const STATUS_LABELS = {
  running: "运行中",
  completed: "已完成",
  partial: "部分完成",
  failed: "失败",
  unknown: "状态未知",
};

const STAGE_LABELS = {
  download: "下载",
  transcript: "字幕 / 转写",
  visual: "视觉依据",
  model: "模型",
  render: "渲染",
  delivery: "发送",
};

const STAGE_STATUS_LABELS = {
  pending: "未执行",
  running: "进行中",
  completed: "完成",
  partial: "部分完成",
  skipped: "跳过",
  failed: "失败",
  unknown: "状态未知",
};

const DELIVERY_LABELS = {
  sent: "已发送（直接确认）",
  submitted: "已提交 AstrBot（未回读）",
  failed: "发送失败",
  not_attempted: "未投递",
};

const analysisFields = [
  { key: "note_style", label: "总结风格", type: "select", options: [["concise", "简洁要点"], ["detailed", "完整记录"], ["professional", "结构化分析"]] },
  { key: "download_quality", label: "音频质量", type: "select", options: [["fast", "快速（低码率）"], ["medium", "均衡（中码率）"], ["slow", "高质量（高码率）"]] },
  { key: "subtitle_langs", label: "字幕语言顺序", hint: "使用逗号分隔，按从左到右匹配", type: "text", list: true, wide: true },
  { key: "enable_link", label: "插入时间戳", type: "switch" },
  { key: "enable_summary", label: "末尾智能总结", type: "switch" },
  { key: "prefer_subtitle", label: "优先平台字幕", hint: "关闭后仍会尝试智能字幕和 ASR", type: "switch" },
  { key: "enable_bilibili_ai_subtitle", label: "尝试 B站智能字幕", type: "switch" },
  { key: "max_note_length", label: "最大总结长度", type: "number", min: "500", max: "60000" },
  { key: "summary_featured_comment_count", label: "长图精选评论数", type: "number", min: "0", max: "5" },
  { key: "summary_comment_reply_count", label: "每条评论回复数", type: "number", min: "0", max: "3" },
];

const videoFields = [
  { key: "video_summary_provider", label: "视频理解模型", hint: "留空复用主总结模型；原生视频可使用支持 video_read 的 OpenAI 或 Gemini 提供者", type: "provider" },
  { key: "video_model_route", label: "视频模型路由", hint: "留空模型时，从 AstrBot 已配置的模型中自动选择；无法判断时保留默认模型", type: "select", options: [["fixed", "固定选择"], ["auto", "自动按模型族"], ["cheap", "低价优先"], ["quality", "高质量优先"]] },
  { key: "video_processing_mode", label: "原生处理方式", type: "select", options: [["auto", "自动"], ["static", "Static 静态"], ["agentic", "Agentic 智能"]] },
  { key: "video_native_transport", label: "原生接口", type: "select", options: [["auto", "自动"], ["generate_content", "generateContent"], ["interactions", "Interactions"]] },
  { key: "video_native_execution", label: "原生执行方式", hint: "OpenAI 默认先试 Server；中转站不支持上传时切 Client", type: "select", options: [["auto", "自动（推荐）"], ["server", "Server：上传读取"], ["client", "Client：本地切片"]] },
  { key: "video_frame_strategy", label: "画面选择", type: "select", options: [["adaptive", "模型按需补看"], ["uniform", "固定均匀取样"]] },
  { key: "video_fallback", label: "失败时尝试其他依据", type: "switch", wide: true },
  { key: "video_preview_count", label: "首批预览张数", type: "number", min: "1", max: "24" },
  { key: "video_max_rounds", label: "最多补看轮数", type: "number", min: "1", max: "6" },
  { key: "video_download_height", label: "下载画质上限", type: "number", min: "360", max: "1080" },
  { key: "video_frame_count", label: "图片预算（张）", type: "number", min: "1", max: "96" },
  { key: "video_frame_width", label: "补看宽度上限", type: "number", min: "320", max: "1920" },
  { key: "video_max_duration", label: "视频时长上限（秒）", type: "number", min: "10", max: "10800" },
  { key: "video_max_size_mb", label: "文件大小上限（MiB）", type: "number", min: "1", max: "512" },
];

const subscriptionFields = [
  { key: "enable_auto_push", label: "启用自动检查与推送", type: "switch", wide: true },
  { key: "auto_push_summary", label: "视频推送时附带总结", type: "switch" },
  { key: "check_interval_minutes", label: "检查间隔（分钟）", type: "number", min: "5", max: "1440" },
  { key: "max_subscriptions", label: "每会话最大订阅数", type: "number", min: "1", max: "100" },
];

function esc(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function attr(value) {
  return esc(value).replaceAll("`", "&#96;");
}

function showToast(message, error = false) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.className = `toast show${error ? " error" : ""}`;
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => {
    toast.className = "toast";
  }, 4200);
}

function statusPill(label, kind = "neutral") {
  return `<span class="status-pill ${kind}">${esc(label)}</span>`;
}

function formatDuration(milliseconds) {
  const value = Number(milliseconds || 0);
  if (!value) return "—";
  if (value < 1000) return `${value} ms`;
  if (value < 60_000) return `${(value / 1000).toFixed(value < 10_000 ? 1 : 0)} 秒`;
  const minutes = Math.floor(value / 60_000);
  const seconds = Math.round((value % 60_000) / 1000);
  return `${minutes} 分 ${seconds} 秒`;
}

function formatDate(timestamp, withTime = true) {
  const value = Number(timestamp || 0);
  if (!value) return "—";
  const date = new Date(value * 1000);
  return date.toLocaleString("zh-CN", withTime
    ? { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }
    : { month: "2-digit", day: "2-digit" });
}

function formatNextRun(timestamp) {
  const value = Number(timestamp || 0);
  if (!value) return "未安排";
  const seconds = Math.round(value - Date.now() / 1000);
  if (seconds <= 0) return "即将执行";
  if (seconds < 60) return `${seconds} 秒后`;
  if (seconds < 3600) return `${Math.ceil(seconds / 60)} 分钟后`;
  return `${Math.ceil(seconds / 3600)} 小时后`;
}

function providerLabel(providerId) {
  if (!providerId) return "AstrBot 当前默认模型";
  const provider = state.data?.providers?.find((item) => item.id === providerId);
  return provider?.model ? `${providerId} · ${provider.model}` : providerId;
}

function renderField(def) {
  const id = `field-${def.key}`;
  const fieldClass = `field${def.wide ? " wide" : ""}`;
  const hint = def.hint ? `<span class="field-hint">${esc(def.hint)}</span>` : "";
  if (def.type === "switch") {
    return `<label class="${fieldClass}"><span class="field-label"><span>${esc(def.label)}</span>${hint}</span><span class="switch-field"><span>启用</span><span class="switch"><input id="${id}" data-config="${def.key}" data-kind="switch" type="checkbox" /><i class="switch-ui"></i></span></span></label>`;
  }
  let control = "";
  if (def.type === "select") {
    control = `<select id="${id}" data-config="${def.key}" data-kind="select">${def.options.map(([value, label]) => `<option value="${attr(value)}">${esc(label)}</option>`).join("")}</select>`;
  } else if (def.type === "provider") {
    control = `<select id="${id}" data-config="${def.key}" data-kind="select">${providerOptions("")}</select>`;
  } else {
    control = `<input id="${id}" data-config="${def.key}" data-kind="${def.type}" ${def.list ? 'data-list="true"' : ""} type="${def.type}" ${def.min ? `min="${attr(def.min)}"` : ""} ${def.max ? `max="${attr(def.max)}"` : ""} />`;
  }
  return `<label class="${fieldClass}"><span class="field-label"><span>${esc(def.label)}</span>${hint}</span>${control}</label>`;
}

function providerOptions(selected = "", includeCurrent = false, includeVariant = false) {
  const providers = state.data?.providers || [];
  let options = "";
  if (includeCurrent) {
    options += `<option value="">AstrBot 当前默认模型</option>`;
  }
  if (includeVariant && !providers.some((provider) => provider.id === selected)) {
    options += `<option value="">自动继承视频理解模型</option>`;
  }
  const seen = new Set();
  for (const provider of providers) {
    seen.add(provider.id);
    const label = provider.model ? `${provider.id} · ${provider.model}` : provider.id;
    options += `<option value="${attr(provider.id)}">${esc(label)}</option>`;
  }
  if (selected && !seen.has(selected)) {
    options = `<option value="${attr(selected)}">${esc(selected)}（当前配置，未在列表中发现）</option>` + options;
  }
  return options;
}

function renderStaticFields() {
  $("#analysis-fields").innerHTML = analysisFields.map(renderField).join("");
  $("#video-fields").innerHTML = videoFields.map(renderField).join("");
  $("#subscription-fields").innerHTML = subscriptionFields.map(renderField).join("");
}

function renderBackupEditor() {
  const selected = state.backupOrder;
  const available = $("#backup-available");
  const candidates = (state.data?.providers || []).filter((provider) => !selected.includes(provider.id));
  available.innerHTML = candidates.length
    ? candidates.map((provider) => `<option value="${attr(provider.id)}">${esc(provider.model ? `${provider.id} · ${provider.model}` : provider.id)}</option>`).join("")
    : `<option value="">没有可添加的平台</option>`;
  $("#backup-add").disabled = !candidates.length;
  $("#backup-empty").hidden = Boolean(selected.length);
  $("#backup-order").innerHTML = selected.map((providerId, index) => `
    <li>
      <span class="backup-index">${index + 1}</span>
      <span class="backup-name">${esc(providerLabel(providerId))}</span>
      <button type="button" class="mini-button" data-backup-action="up" data-provider="${attr(providerId)}" ${index === 0 ? "disabled" : ""} aria-label="上移 ${attr(providerId)}">↑</button>
      <button type="button" class="mini-button" data-backup-action="down" data-provider="${attr(providerId)}" ${index === selected.length - 1 ? "disabled" : ""} aria-label="下移 ${attr(providerId)}">↓</button>
      <button type="button" class="mini-button danger-text" data-backup-action="remove" data-provider="${attr(providerId)}" aria-label="移除 ${attr(providerId)}">×</button>
    </li>`).join("");
}

function renderProviderControls(config) {
  const primarySelected = config.llm_provider === "astrbot_custom" ? config.astrbot_provider_id || "" : "";
  $("#llm-provider").value = config.llm_provider === "astrbot_custom" ? "astrbot_custom" : "astrbot";
  $("#primary-provider").innerHTML = providerOptions(primarySelected);
  if (primarySelected) $("#primary-provider").value = primarySelected;
  $("#primary-provider-field").hidden = config.llm_provider !== "astrbot_custom";
  $("#fallback-enabled").checked = Boolean(config.enable_fallback);
  state.backupOrder = Array.isArray(config.backup_provider_id) ? [...config.backup_provider_id] : [];
  const videoProvider = $("#field-video_summary_provider");
  if (videoProvider) {
    videoProvider.innerHTML = `<option value="">沿用主总结模型</option>${providerOptions(config.video_summary_provider || "")}`;
    videoProvider.value = config.video_summary_provider || "";
  }
  updateModelSource();
  renderBackupEditor();
}

function updateModelSource() {
  const mode = $("#llm-provider")?.value === "astrbot_custom" ? "指定平台" : "当前默认模型";
  const selected = $("#primary-provider")?.value || "";
  $("#primary-provider-field").hidden = mode !== "指定平台";
  $("#model-source-label").textContent = mode === "指定平台" ? providerLabel(selected) : "AstrBot 当前默认模型";
}

function setFieldValue(key, value) {
  const element = document.querySelector(`[data-config="${CSS.escape(key)}"]`);
  if (!element) return;
  if (element.dataset.kind === "switch") {
    element.checked = Boolean(value);
  } else if (element.dataset.list === "true") {
    element.value = Array.isArray(value) ? value.join(", ") : String(value || "");
  } else {
    element.value = Array.isArray(value) ? value.join(", ") : String(value ?? "");
  }
}

function applyConfig(config) {
  for (const definition of [...analysisFields, ...videoFields, ...subscriptionFields]) {
    setFieldValue(definition.key, config[definition.key]);
  }
  $("#detect-enabled").checked = Boolean(config.enable_miniapp_detect);
  const mode = config.video_summary_mode || "subtitle";
  const selected = $(`input[name="video-mode"][value="${CSS.escape(mode)}"]`);
  if (selected) selected.checked = true;
  updateModeHint();
  renderProviderControls(config);
  renderPlatformToggles(config);
}

function renderPlatformToggles(config) {
  const enabled = new Set(Array.isArray(config.enabled_platforms) ? config.enabled_platforms : []);
  $("#platform-toggles").innerHTML = Object.entries(PLATFORM_LABELS).map(([value, label]) => `
    <label class="platform-toggle"><input type="checkbox" data-platform-value="${attr(value)}" ${enabled.has(value) ? "checked" : ""} /><span class="platform-toggle-ui">${esc(label.slice(0, 1))}</span><span>${esc(label)}</span></label>
  `).join("");
}

function modeLabel(mode) {
  return { subtitle: "字幕 / 转写", frames: "字幕与画面", native: "原生视频" }[mode] || mode || "—";
}

function updateModeHint() {
  const mode = $('input[name="video-mode"]:checked')?.value || "subtitle";
  const provider = $("#field-video_summary_provider")?.value || "";
  const details = {
    subtitle: "字幕模式不要求视觉模型。素材没有字幕时会下载音频并调用 BCut 转写。",
    frames: provider
      ? `画面模式使用 ${providerLabel(provider)}。会额外下载视频并产生图片输入 token。`
      : "画面模式沿用主总结模型；若该模型不支持图片，任务会按配置尝试回退。",
    native: provider
      ? `原生视频使用 ${providerLabel(provider)}，要求对应渠道支持 OpenAI video_read 或 Gemini 原生视频接口。`
      : "原生视频沿用主总结模型，但该模型必须是支持 video_read 的 OpenAI 渠道或 Gemini 原生渠道。",
  };
  $("#mode-compatibility").textContent = details[mode];
  $$(".mode-card").forEach((card) => card.classList.toggle("selected", card.dataset.mode === mode));
}

function authKind(status) {
  if (status === "verified") return "success";
  if (status === "failed") return "warning";
  return "neutral";
}

function authLabel(platform) {
  const status = state.data?.status || {};
  if (platform === "bilibili") {
    if (!status.bilibili_saved) return "未保存";
    if (status.bilibili_verified) return "已验证";
    return status.bilibili_auth_state === "failed" ? "验证失败" : "已保存 · 未检测";
  }
  if (platform === "youtube") return status.youtube_cookies ? "已保存 · 未检测" : "未保存";
  return status.detect_enabled ? "识别已开启" : "识别已关闭";
}

function platformCard(platform) {
  const status = state.data?.status || {};
  const config = state.data?.config || {};
  const info = {
    bilibili: { name: "哔哩哔哩", sub: "字幕、视频、动态与订阅", logo: "BV", cls: "bili", kind: authKind(status.bilibili_auth_state) },
    youtube: { name: "YouTube", sub: "浏览器登录凭据", logo: "YT", cls: "youtube", kind: status.youtube_cookies ? "neutral" : "warning" },
    douyin: { name: "抖音", sub: "公开视频与短链", logo: "抖", cls: "douyin", kind: status.detect_enabled ? "success" : "neutral" },
  }[platform];
  const enabled = (config.enabled_platforms || []).includes({ bilibili: "B站", youtube: "YouTube", douyin: "抖音" }[platform]);
  return `
    <article class="platform-card home-platform-card">
      <div class="platform-card-head">
        <div class="platform-brand"><span class="platform-logo ${info.cls}">${info.logo}</span><div><h3>${info.name}</h3><p>${info.sub}</p></div></div>
        ${statusPill(authLabel(platform), info.kind)}
      </div>
      <div class="platform-foot"><span>${enabled ? "平台已启用" : "平台已关闭"}</span><span class="soft-badge">${platform === "bilibili" ? "保存 / 验证分离" : platform === "youtube" ? "仅保存态" : "无需账号"}</span></div>
    </article>`;
}

function renderPlatformStatus() {
  const status = state.data?.status || {};
  $("#runtime-badge").className = `status-pill ${status.scheduler_running ? "success" : "warning"}`;
  $("#runtime-badge").textContent = status.scheduler_running ? "运行中" : "已连接 · 待机";
  const biliKind = authKind(status.bilibili_auth_state);
  $("#bili-status").className = `status-pill ${biliKind}`;
  $("#bili-status").textContent = authLabel("bilibili");
  $("#bili-note").textContent = status.bilibili_verified
    ? `已通过只读接口验证${status.bilibili_checked_at ? ` · ${formatDate(status.bilibili_checked_at)}` : ""}`
    : status.bilibili_saved
      ? "凭据已保存；点击“验证登录”才会检查是否仍可用。"
      : "尚未保存凭据。";
  $("#verify-bili").disabled = !status.bilibili_saved;
  $("#youtube-status").className = `status-pill ${status.youtube_cookies ? "neutral" : "warning"}`;
  $("#youtube-status").textContent = authLabel("youtube");
  $("#douyin-status").className = `status-pill ${status.detect_enabled ? "success" : "neutral"}`;
  $("#douyin-status").textContent = authLabel("douyin");
  $("#douyin-detect-value").textContent = status.detect_enabled ? "已开启" : "已关闭";
  const enabled = state.data?.config?.enabled_platforms || [];
  $("#platform-summary").textContent = `${enabled.length} 个平台启用`;
  $("#home-platforms").innerHTML = ["bilibili", "youtube", "douyin"].map(platformCard).join("");
}

function runSourceLine(run) {
  const parts = [];
  if (run.subtitle_source) parts.push(run.subtitle_source);
  if (run.asr) parts.push("ASR");
  if (run.visual_source && run.visual_source !== "subtitle_or_transcript") parts.push(run.visual_source);
  return parts.join(" · ") || "依据待记录";
}

function runStatusPill(run) {
  const status = run.status || "unknown";
  const kind = status === "failed" ? "warning" : status === "running" ? "neutral" : "success";
  return statusPill(STATUS_LABELS[status] || status, kind);
}

function runCard(run) {
  const title = run.title || run.url || "未命名任务";
  return `
    <button type="button" class="run-card" data-run-id="${attr(run.id)}">
      <span class="run-leading">${esc(KIND_LABELS[run.kind] || run.kind || "任务")}</span>
      <span class="run-main">
        <strong>${esc(title)}</strong>
        <small>${esc(runSourceLine(run))}</small>
      </span>
      <span class="run-meta">${runStatusPill(run)}<small>${formatDuration(run.elapsed_ms)}</small><small>${formatDate(run.started_at)}</small></span>
    </button>`;
}

function filteredRuns() {
  const runs = state.data?.recent_runs || [];
  if (state.runFilter === "all") return runs;
  if (state.runFilter === "failed") return runs.filter((run) => run.status === "failed");
  return runs.filter((run) => run.kind === state.runFilter);
}

function renderRuns() {
  const runs = state.data?.recent_runs || [];
  const filtered = filteredRuns();
  $("#run-count").textContent = `${filtered.length} 条`;
  $("#recent-runs").innerHTML = filtered.length
    ? filtered.map(runCard).join("")
    : `<div class="empty-state">${runs.length ? "当前筛选没有记录。" : "尚无运行记录。完成一次总结或网页测试后会显示在这里。"}</div>`;
  $("#home-recent").innerHTML = runs.length
    ? runs.slice(0, 4).map(runCard).join("")
    : `<div class="empty-state">尚无总结记录。</div>`;
}

function renderMetrics() {
  const status = state.data?.status || {};
  const runs = state.data?.recent_runs || [];
  const platformCount = (state.data?.config?.enabled_platforms || []).length;
  const recentDone = runs.filter((run) => ["completed", "partial"].includes(run.status)).length;
  $("#home-metrics").innerHTML = [
    `<div class="metric-card"><div class="metric-label">已启用平台</div><div class="metric-value">${platformCount}</div><div class="metric-meta">认证与识别分别展示</div></div>`,
    `<div class="metric-card"><div class="metric-label">最近成功任务</div><div class="metric-value">${recentDone}</div><div class="metric-meta">最近 ${runs.length} 条运行记录</div></div>`,
    `<div class="metric-card"><div class="metric-label">订阅目标</div><div class="metric-value">${status.subscription_count || 0}</div><div class="metric-meta">${status.subscription_sessions || 0} 个会话</div></div>`,
    `<div class="metric-card"><div class="metric-label">调度</div><div class="metric-value small">${status.scheduler_running ? "运行中" : "待机"}</div><div class="metric-meta">${formatNextRun(status.scheduler?.next_run_at)}</div></div>`,
  ].join("");
}

function renderSubscription() {
  const status = state.data?.status || {};
  const scheduler = status.scheduler || {};
  const runs = state.data?.recent_runs || [];
  const latest = runs.find((run) => run.kind === "subscription");
  const kind = status.scheduler_running ? "success" : "warning";
  $("#home-subscription-badge").className = `status-pill ${kind}`;
  $("#home-subscription-badge").textContent = status.scheduler_running ? "运行中" : "待机";
  $("#subscription-badge").className = `status-pill ${kind}`;
  $("#subscription-badge").textContent = status.scheduler_running ? "运行中" : "待机";
  $("#home-subscription").innerHTML = `
    <div><span>调度</span><strong>${status.scheduler_running ? "运行中" : "已停止"}</strong></div>
    <div><span>下一次检查</span><strong>${formatNextRun(scheduler.next_run_at)}</strong></div>
    <div><span>订阅目标</span><strong>${status.subscription_count || 0}</strong></div>
    <div><span>最近投递</span><strong>${latest ? DELIVERY_LABELS[latest.delivery] || latest.delivery || "待记录" : "暂无记录"}</strong></div>`;
  $("#subscription-facts").innerHTML = [
    `<div class="metric-card"><div class="metric-label">运行状态</div><div class="metric-value small">${status.scheduler_running ? "运行中" : "待机"}</div><div class="metric-meta">来自正在运行的调度器</div></div>`,
    `<div class="metric-card"><div class="metric-label">订阅目标</div><div class="metric-value">${status.subscription_count || 0}</div><div class="metric-meta">${status.subscription_sessions || 0} 个会话</div></div>`,
    `<div class="metric-card"><div class="metric-label">下一次检查</div><div class="metric-value small">${formatNextRun(scheduler.next_run_at)}</div><div class="metric-meta">间隔 ${Math.round((scheduler.interval_seconds || 0) / 60) || "—"} 分钟</div></div>`,
  ].join("");
  $("#latest-subscription-run").innerHTML = latest ? runInlineDetail(latest) : "暂无订阅运行记录。";
  $("#latest-subscription-run").classList.toggle("empty-state", !latest);
}

function runInlineDetail(run) {
  return `
    <div class="inline-run-head"><div><strong>${esc(run.title || run.url || "订阅任务")}</strong><small>${esc(runSourceLine(run))}</small></div>${runStatusPill(run)}</div>
    <div class="summary-facts compact-facts">
      <div><span>模型</span><strong>${esc(run.model_used || "未记录")}</strong></div>
      <div><span>渲染</span><strong>${esc(STAGE_STATUS_LABELS[run.stages?.render?.status] || "未执行")}</strong></div>
      <div><span>投递</span><strong>${esc(DELIVERY_LABELS[run.delivery] || run.delivery || "未记录")}</strong></div>
    </div>`;
}

function renderRunDetail(run) {
  const stageRows = Object.entries(STAGE_LABELS).map(([key, label]) => {
    const stage = run.stages?.[key] || {};
    const status = stage.status || "pending";
    return `
      <div class="stage-row ${attr(status)}">
        <span class="stage-dot"></span>
        <span><strong>${esc(label)}</strong><small>${esc(stage.detail || "无附加说明")}</small></span>
        <span class="stage-result">${esc(STAGE_STATUS_LABELS[status] || status)}<small>${formatDuration(stage.elapsed_ms)}</small></span>
      </div>`;
  }).join("");
  const attempts = Array.isArray(run.model_attempts) && run.model_attempts.length
    ? run.model_attempts.map((attempt) => `
      <li class="${attr(attempt.status)}">
        <span>${esc(providerLabel(attempt.provider_id) || attempt.provider_id || "未知平台")}</span>
        <strong>${attempt.status === "success" ? "成功" : "失败"}</strong>
        <small>${formatDuration(attempt.elapsed_ms)}${attempt.reason ? ` · ${esc(attempt.reason)}` : ""}</small>
      </li>`).join("")
    : `<li class="empty">未调用模型或使用缓存结果。</li>`;
  $("#run-dialog-title").textContent = run.title || "任务详情";
  $("#run-dialog-content").innerHTML = `
    <div class="dialog-status-row">${runStatusPill(run)}<span class="soft-badge">${esc(KIND_LABELS[run.kind] || run.kind)}</span><span class="soft-badge">${esc(run.platform || "unknown")}</span></div>
    <div class="summary-facts detail-facts">
      <div><span>开始时间</span><strong>${formatDate(run.started_at)}</strong></div>
      <div><span>耗时</span><strong>${formatDuration(run.elapsed_ms)}</strong></div>
      <div><span>下载来源</span><strong>${esc(run.download_source || "未执行 / 未记录")}</strong></div>
      <div><span>字幕 / 转写</span><strong>${esc(run.subtitle_source || "未使用")}</strong></div>
      <div><span>视觉依据</span><strong>${esc(run.visual_source || "未使用")}</strong></div>
      <div><span>实际模型</span><strong>${esc(run.model_used || (run.cache_hit ? "缓存命中" : "未记录"))}</strong></div>
      <div><span>回退</span><strong>${run.fallback_used ? "发生过模型回退" : "无模型回退"}</strong></div>
      <div><span>投递</span><strong>${esc(DELIVERY_LABELS[run.delivery] || run.delivery || "未记录")}</strong></div>
    </div>
    ${run.fallback_reason ? `<div class="inline-notice warning">${esc(run.fallback_reason)}</div>` : ""}
    ${run.error ? `<div class="inline-notice error">${esc(run.error)}</div>` : ""}
    <h4>处理阶段</h4>
    <div class="stage-list">${stageRows}</div>
    <h4>模型调用</h4>
    <ol class="attempt-list">${attempts}</ol>
    ${run.result_preview ? `<h4>结果摘要</h4><pre class="result-preview">${esc(run.result_preview)}</pre>` : ""}
    <p class="privacy-note">记录不包含 Cookie、签名下载地址、本机路径或聊天原文。网页测试的“未投递”不会写成 QQ 已发送。</p>`;
  const dialog = $("#run-dialog");
  if (typeof dialog.showModal === "function") dialog.showModal();
  else dialog.setAttribute("open", "");
}

function renderDynamicSections() {
  renderPlatformStatus();
  renderMetrics();
  renderRuns();
  renderSubscription();
}

function renderDiagnostics(result) {
  $("#diagnostic-summary").className = `soft-badge ${result.ok ? "success" : "warning"}`;
  $("#diagnostic-summary").textContent = result.ok ? "配置可用" : "需要处理";
  $("#diagnostics-list").classList.remove("empty-state");
  $("#diagnostics-list").innerHTML = result.items.map((item) => `
    <div class="diagnostic-row ${attr(item.status)}">
      <span class="diagnostic-mark">${item.status === "ok" ? "✓" : item.status === "warning" ? "!" : "×"}</span>
      <span><strong>${esc(item.label)}</strong><small>${esc(item.detail)}</small></span>
    </div>`).join("");
  showToast(result.notice);
}

function collectSettings() {
  const settings = {};
  for (const element of $$("[data-config]")) {
    const key = element.dataset.config;
    if (!key) continue;
    if (element.dataset.kind === "switch") {
      settings[key] = element.checked;
    } else if (element.dataset.list === "true") {
      settings[key] = element.value.split(/[,，;；\n]+/).map((value) => value.trim()).filter(Boolean);
    } else if (element.dataset.kind === "number") {
      if (element.value !== "") settings[key] = Number(element.value);
    } else if (element.dataset.kind === "select" || element.dataset.kind === "text") {
      if (element.value !== "") settings[key] = element.value;
    }
  }
  settings.video_summary_mode = $('input[name="video-mode"]:checked')?.value || "subtitle";
  settings.llm_provider = $("#llm-provider").value;
  settings.astrbot_provider_id = settings.llm_provider === "astrbot_custom" ? $("#primary-provider").value : "";
  settings.enable_fallback = $("#fallback-enabled").checked;
  settings.backup_provider_id = [...state.backupOrder];
  settings.enable_miniapp_detect = $("#detect-enabled").checked;
  settings.enabled_platforms = $$("#platform-toggles input:checked").map((input) => input.dataset.platformValue);
  return settings;
}

async function saveSettings() {
  const button = $("#save-button");
  button.disabled = true;
  try {
    const result = await bridge.apiPost("settings/save", { settings: collectSettings() });
    await loadState();
    $("#analysis-effective").className = `soft-badge ${result.restart_required ? "warning" : "success"}`;
    $("#analysis-effective").textContent = result.restart_required
      ? "模型改动待插件重载"
      : "设置已即时生效";
    showToast(result.restart_required
      ? `设置已保存；以下字段需重载插件：${(result.restart_required_fields || []).join("、")}`
      : "设置已保存并应用");
  } catch (error) {
    showToast(error.message || "保存失败", true);
  } finally {
    button.disabled = false;
  }
}

async function saveBilibili() {
  const cookies = {
    SESSDATA: $("#bili-sessdata").value.trim(),
    bili_jct: $("#bili-jct").value.trim(),
    DedeUserID: $("#bili-uid").value.trim(),
    DedeUserID__ckMd5: $("#bili-uid-md5").value.trim(),
  };
  if (!cookies.SESSDATA) return showToast("请填写 SESSDATA；留空不会覆盖现有凭据", true);
  try {
    await bridge.apiPost("platform/bilibili/cookies", { cookies });
    ["#bili-sessdata", "#bili-jct", "#bili-uid", "#bili-uid-md5"].forEach((selector) => { $(selector).value = ""; });
    await loadState();
    showToast("B站凭据已保存；尚未执行登录验证");
  } catch (error) {
    showToast(error.message || "B站凭据保存失败", true);
  }
}

async function verifyBilibili() {
  try {
    const result = await bridge.apiPost("platform/bilibili/verify", {});
    await loadState();
    showToast(result.detail || (result.verified ? "B站登录验证通过" : "B站登录验证未通过"), !result.verified);
  } catch (error) {
    showToast(error.message || "B站登录验证失败", true);
  }
}

async function logoutBilibili() {
  if (!confirm("清除 B站登录凭据？订阅、缓存和总结记录不会被删除。")) return;
  try {
    await bridge.apiPost("platform/bilibili/logout", {});
    await loadState();
    showToast("B站凭据已清除");
  } catch (error) {
    showToast(error.message || "清除失败", true);
  }
}

async function saveYouTube() {
  const content = $("#youtube-cookies").value.trim();
  if (!content) return showToast("请粘贴 YouTube cookies", true);
  try {
    const result = await bridge.apiPost("platform/youtube/cookies", { content });
    $("#youtube-cookies").value = "";
    await loadState();
    showToast(`YouTube 凭据已保存（${result.cookie_count || 0} 条）`);
  } catch (error) {
    showToast(error.message || "YouTube 凭据保存失败", true);
  }
}

async function logoutYouTube() {
  if (!confirm("清除 YouTube 登录凭据？")) return;
  try {
    await bridge.apiPost("platform/youtube/logout", {});
    await loadState();
    showToast("YouTube 凭据已清除");
  } catch (error) {
    showToast(error.message || "清除失败", true);
  }
}

async function uploadBackground(file) {
  if (!file) return;
  try {
    await bridge.upload("ui/background/upload", file);
    await loadState();
    showToast("背景图已更新");
  } catch (error) {
    showToast(error.message || "背景图上传失败", true);
  }
}

async function resetBackground() {
  if (!confirm("恢复默认背景？不会删除配置、凭据或任务记录。")) return;
  try {
    await bridge.apiPost("ui/background/reset", {});
    await loadState();
    showToast("已恢复默认背景");
  } catch (error) {
    showToast(error.message || "恢复失败", true);
  }
}

function updateBackground() {
  const background = state.data?.background;
  const pageBackground = $("#page-background");
  const preview = $(".appearance-preview");
  if (!background?.active) {
    pageBackground.classList.remove("active");
    pageBackground.style.backgroundImage = "";
    preview.style.backgroundImage = "";
    $("#preview-label").textContent = "默认背景";
    $("#background-info").textContent = "尚未设置自定义背景";
    return;
  }
  const pluginName = encodeURIComponent(state.context?.pluginName || "astrbot_plugin_bilivideo_custom");
  const url = `${location.origin}/api/v1/plugins/extensions/${pluginName}/ui/background?ts=${background.updated_at || Date.now()}`;
  pageBackground.style.backgroundImage = `url("${url}")`;
  pageBackground.classList.add("active");
  preview.style.backgroundImage = `linear-gradient(180deg, rgba(12,27,52,.12), rgba(12,27,52,.68)), url("${url}")`;
  $("#preview-label").textContent = "自定义背景";
  $("#background-info").textContent = `${background.filename || "背景图"} · ${background.content_type || "image"}`;
}

async function loadState() {
  try {
    state.data = await bridge.apiGet("ui/state");
    applyConfig(state.data.config || {});
    renderDynamicSections();
    updateBackground();
  } catch (error) {
    $("#runtime-badge").textContent = "连接失败";
    showToast(error.message || "无法读取插件状态", true);
  }
}

async function pollRunningState() {
  if (document.hidden) return;
  try {
    state.data = await bridge.apiGet("ui/state");
    renderDynamicSections();
  } catch {
    // The next visibility/refresh event can recover without spamming the page.
  }
}

function schedulePolling() {
  clearInterval(state.pollTimer);
  state.pollTimer = setInterval(async () => {
    const hasRunning = (state.data?.recent_runs || []).some((run) => run.status === "running");
    if (hasRunning) await pollRunningState();
  }, 2500);
}

function setView(target) {
  $$(".nav-item").forEach((item) => item.classList.toggle("active", item.dataset.target === target));
  $$(".view").forEach((view) => view.classList.toggle("active", view.dataset.view === target));
  history.replaceState(null, "", `#${target}`);
  if (target === "diagnostics") runDiagnostics();
}

async function runDiagnostics() {
  try {
    const result = await bridge.apiGet("ui/diagnostics");
    renderDiagnostics(result);
  } catch (error) {
    $("#diagnostic-summary").className = "soft-badge warning";
    $("#diagnostic-summary").textContent = "检查失败";
    $("#diagnostics-list").innerHTML = `<div class="inline-notice error">${esc(error.message || "配置检查失败")}</div>`;
  }
}

async function startMediaTest() {
  const url = $("#test-url").value.trim();
  if (!url) return showToast("请填写公开视频链接", true);
  const button = $("#start-test");
  button.disabled = true;
  try {
    const result = await bridge.apiPost("ui/test", { url });
    $("#test-result").className = "inline-notice warning";
    $("#test-result").textContent = result.notice;
    showToast("网页媒体测试已开始");
    setView("summaries");
    await pollRunningState();
  } catch (error) {
    $("#test-result").className = "inline-notice error";
    $("#test-result").textContent = error.message || "测试启动失败";
    showToast(error.message || "测试启动失败", true);
  } finally {
    button.disabled = false;
  }
}

async function clearRuns() {
  if (!confirm("只清除页面运行记录？插件配置、凭据、订阅、缓存和背景图都会保留。")) return;
  try {
    const result = await bridge.apiPost("ui/runs/clear", {});
    await loadState();
    showToast(`已清除 ${result.cleared || 0} 条运行记录；其他数据未改动`);
  } catch (error) {
    showToast(error.message || "清除运行记录失败", true);
  }
}

function bindEvents() {
  $$(".nav-item").forEach((item) => item.addEventListener("click", () => setView(item.dataset.target)));
  $$("[data-jump]").forEach((item) => item.addEventListener("click", () => setView(item.dataset.jump)));
  $("#refresh-button").addEventListener("click", loadState);
  $("#save-button").addEventListener("click", saveSettings);
  $("#theme-toggle").addEventListener("click", () => {
    state.localTheme = state.localTheme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = state.localTheme;
    $("#theme-toggle").textContent = state.localTheme === "dark" ? "☀" : "☾";
  });
  $("#save-bili").addEventListener("click", saveBilibili);
  $("#verify-bili").addEventListener("click", verifyBilibili);
  $("#logout-bili").addEventListener("click", logoutBilibili);
  $("#save-youtube").addEventListener("click", saveYouTube);
  $("#logout-youtube").addEventListener("click", logoutYouTube);
  $("#llm-provider").addEventListener("change", updateModelSource);
  $("#primary-provider").addEventListener("change", updateModelSource);
  $("#field-video_summary_provider").addEventListener("change", updateModeHint);
  $$('input[name="video-mode"]').forEach((input) => input.addEventListener("change", updateModeHint));
  $("#backup-add").addEventListener("click", () => {
    const providerId = $("#backup-available").value;
    if (providerId && !state.backupOrder.includes(providerId)) {
      state.backupOrder.push(providerId);
      renderBackupEditor();
    }
  });
  $("#backup-order").addEventListener("click", (event) => {
    const button = event.target.closest("[data-backup-action]");
    if (!button) return;
    const providerId = button.dataset.provider;
    const index = state.backupOrder.indexOf(providerId);
    if (index < 0) return;
    if (button.dataset.backupAction === "remove") state.backupOrder.splice(index, 1);
    if (button.dataset.backupAction === "up" && index > 0) [state.backupOrder[index - 1], state.backupOrder[index]] = [state.backupOrder[index], state.backupOrder[index - 1]];
    if (button.dataset.backupAction === "down" && index < state.backupOrder.length - 1) [state.backupOrder[index + 1], state.backupOrder[index]] = [state.backupOrder[index], state.backupOrder[index + 1]];
    renderBackupEditor();
  });
  $("#run-filters").addEventListener("click", (event) => {
    const button = event.target.closest("[data-filter]");
    if (!button) return;
    state.runFilter = button.dataset.filter;
    $$("#run-filters button").forEach((item) => item.classList.toggle("active", item === button));
    renderRuns();
  });
  document.addEventListener("click", (event) => {
    const run = event.target.closest("[data-run-id]");
    if (!run) return;
    const record = (state.data?.recent_runs || []).find((item) => item.id === run.dataset.runId);
    if (record) renderRunDetail(record);
  });
  $("#close-run-dialog").addEventListener("click", () => $("#run-dialog").close());
  $("#run-dialog").addEventListener("click", (event) => {
    if (event.target === $("#run-dialog")) $("#run-dialog").close();
  });
  $("#clear-runs").addEventListener("click", clearRuns);
  $("#run-diagnostics").addEventListener("click", runDiagnostics);
  $("#start-test").addEventListener("click", startMediaTest);
  $("#background-file").addEventListener("change", (event) => uploadBackground(event.target.files?.[0]));
  $("#reset-background").addEventListener("click", resetBackground);
  $("#compact-mode").addEventListener("change", (event) => document.body.classList.toggle("compact-mode", event.target.checked));
  const uploadBox = $(".upload-box");
  uploadBox.addEventListener("dragover", (event) => { event.preventDefault(); uploadBox.classList.add("dragging"); });
  uploadBox.addEventListener("dragleave", () => uploadBox.classList.remove("dragging"));
  uploadBox.addEventListener("drop", (event) => {
    event.preventDefault();
    uploadBox.classList.remove("dragging");
    uploadBackground(event.dataTransfer.files?.[0]);
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) pollRunningState();
  });
}

try {
  state.context = await bridge.ready();
  renderStaticFields();
  bindEvents();
  state.localTheme = state.context.isDark ? "dark" : "light";
  document.documentElement.dataset.theme = state.localTheme;
  $("#theme-toggle").textContent = state.localTheme === "dark" ? "☀" : "☾";
  await loadState();
  const hash = location.hash.replace("#", "");
  if (hash && $(`.view[data-view="${CSS.escape(hash)}"]`)) setView(hash);
  schedulePolling();
  bridge.onContext?.((context) => {
    state.context = context;
  });
} catch (error) {
  showToast(error.message || "页面初始化失败", true);
}
