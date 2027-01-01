#!/usr/bin/env node
/**
 * Zero-dependency static site builder for the editorial preview (Zep-inspired aesthetic).
 */
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const CONTENT_DIR = path.join(__dirname, "content", "use-cases");
const ASSETS_DIR = path.join(__dirname, "assets");
const DIST_DIR = path.join(__dirname, "dist");

function assetHash(filename) {
  const buf = fs.readFileSync(path.join(ASSETS_DIR, filename));
  return crypto.createHash("sha256").update(buf).digest("hex").slice(0, 8);
}

const STYLE_VER = assetHash("style.css");
const DEMO_VER = assetHash("demo.js");

const REPO_URL = "https://github.com/HatsuneMiku3939/hermes-waltz";
const DISCUSSIONS_URL = `${REPO_URL}/discussions/categories/recipes-setups`;
const FAVICON_DATA_URI =
  "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='6' fill='%23161221'/%3E%3Ccircle cx='16' cy='16' r='5' fill='%235b46b8'/%3E%3C/svg%3E";

const ICONS = {
  github: `<svg class="icon icon--sm" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2C6.48 2 2 6.58 2 12.26c0 4.54 2.87 8.39 6.84 9.75.5.09.68-.22.68-.49 0-.24-.01-.88-.01-1.72-2.78.62-3.37-1.37-3.37-1.37-.45-1.18-1.11-1.49-1.11-1.49-.91-.64.07-.63.07-.63 1 .07 1.53 1.06 1.53 1.06.89 1.56 2.34 1.11 2.91.85.09-.66.35-1.11.63-1.37-2.22-.26-4.56-1.14-4.56-5.08 0-1.12.39-2.03 1.03-2.75-.1-.26-.45-1.3.1-2.71 0 0 .84-.28 2.75 1.05A9.3 9.3 0 0 1 12 6.84c.85 0 1.71.12 2.51.35 1.91-1.33 2.75-1.05 2.75-1.05.55 1.41.2 2.45.1 2.71.64.72 1.03 1.63 1.03 2.75 0 3.95-2.34 4.82-4.57 5.07.36.32.68.94.68 1.9 0 1.37-.01 2.48-.01 2.82 0 .27.18.59.69.49A10.26 10.26 0 0 0 22 12.26C22 6.58 17.52 2 12 2Z"/></svg>`,
  bellOff: `<svg class="icon path-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8.7 3A6 6 0 0 1 18 8a21.3 21.3 0 0 0 .6 5"/><path d="M17 17H4a1 1 0 0 1-.8-1.6A9.5 9.5 0 0 0 6 9v-.8"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/><path d="m2 2 20 20"/></svg>`,
  checkCircle: `<svg class="icon path-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m9 12 2 2 4-4"/></svg>`,
  clock: `<svg class="icon path-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>`,
  message: `<svg class="icon path-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>`,
  mailSm: `<svg class="icon icon--sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/></svg>`,
  traceSm: `<svg class="icon icon--sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 17l6-6-6-6"/><path d="M12 19h8"/></svg>`,
  checkSm: `<svg class="icon icon--sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m9 12 2 2 4-4"/></svg>`,
  copySm: `<svg class="icon icon--sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>`,
  shieldSm: `<svg class="icon icon--sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3 5 6v6c0 5 3.5 8 7 9 3.5-1 7-4 7-9V6l-7-3Z"/><path d="M12 8v4"/><path d="M12 16h.01"/></svg>`,
  inboxSm: `<svg class="icon icon--sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 13h5l2 3h4l2-3h5"/><path d="M5.5 5h13L21 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-6L5.5 5Z"/></svg>`,
  wrenchSm: `<svg class="icon icon--sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14.7 6.3a4 4 0 0 0-5.4 5.4l-5.6 5.6a1.5 1.5 0 0 0 2.1 2.1l5.6-5.6a4 4 0 0 0 5.4-5.4l-2.1 2.1-2.1-2.1 2.1-2.1Z"/></svg>`,
};

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function parseFrontmatter(raw) {
  const match = raw.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]*)$/);
  if (!match) throw new Error("Missing YAML frontmatter block");
  const meta = {};
  for (const line of match[1].split(/\r?\n/)) {
    const idx = line.indexOf(":");
    if (idx === -1) continue;
    meta[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
  }
  return { meta, body: match[2].trim() };
}

function renderInline(text) {
  let out = escapeHtml(text);
  out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/\[([^\]]+)\]\(([^)]+)\)/g, '<a href="$2">$1</a>');
  return out;
}

function renderChatPrompt(rawText) {
  const lines = rawText.split(/\r?\n/);
  let ack = "Updated your route configuration. Changes apply on the next poll.";
  const promptLines = [];
  for (const line of lines) {
    if (line.startsWith("ack:")) ack = line.slice(4).trim();
    else promptLines.push(line);
  }
  const promptText = promptLines.join("\n").trim();
  return `
    <div class="transcript">
      <div class="transcript-bar">
        <span class="transcript-title">Send to Hermes in your chat</span>
        <button class="btn btn--outline btn--compact copy-btn" type="button">${ICONS.copySm}<span class="copy-label">Copy prompt</span></button>
      </div>
      <div class="transcript-body">
        <div class="turn-user">
          <span class="turn-role">You</span>
          <div class="turn-text" data-copy-source>${escapeHtml(promptText)}</div>
        </div>
        <div class="turn-user turn-ack">
          <span class="turn-role turn-role--hermes">Hermes</span>
          <div class="turn-text">${escapeHtml(ack)}</div>
        </div>
      </div>
    </div>
  `;
}

function renderChatResults(rawText) {
  const blocks = rawText.split(/\r?\n---\r?\n/).map((b) => b.trim()).filter(Boolean);
  const rendered = blocks.map((block) => {
    const meta = { channel: "#personal", badge: "DELIVERED", tone: "live", mode: "message" };
    const msgLines = [];
    let inMessage = false;
    for (const line of block.split(/\r?\n/)) {
      if (!inMessage && /^[a-z]+:\s*/.test(line)) {
        const idx = line.indexOf(":");
        const k = line.slice(0, idx).trim();
        const v = line.slice(idx + 1).trim();
        if (k === "message") {
          inMessage = true;
          if (v) msgLines.push(v);
        } else {
          meta[k] = v;
        }
      } else {
        inMessage = true;
        msgLines.push(line);
      }
    }
    const statusClass = meta.tone === "live" ? "status-text status-text--live" : "status-text";
    const cleanChannel = meta.channel.replace(/\s*·\s*/g, ", ");
    const cleanBadge = meta.badge.replace(/\s*·\s*/g, ", ");
    const msgHtml = msgLines.map((l) => renderInline(l)).join("<br/>");

    if (meta.mode === "silent") {
      return `
        <div class="transcript">
          <div class="transcript-bar">
            <span class="transcript-title">${escapeHtml(cleanChannel)}</span>
            <span class="${statusClass}">${escapeHtml(cleanBadge)}</span>
          </div>
          <div class="transcript-body">
            <div class="silent-row">
              <span><strong>0 notifications</strong> ${msgHtml}</span>
              <code>${escapeHtml(meta.trace || "TRIAGED_SILENT")}</code>
            </div>
          </div>
        </div>
      `;
    }
    return `
      <div class="transcript">
        <div class="transcript-bar">
          <span class="transcript-title">${escapeHtml(cleanChannel)}</span>
          <span class="${statusClass}">${escapeHtml(cleanBadge)}</span>
        </div>
        <div class="transcript-body">
          <div class="turn-user">
            <span class="turn-role turn-role--hermes">Hermes</span>
            <div class="turn-text">${msgHtml}</div>
          </div>
        </div>
      </div>
    `;
  });
  return `<div class="result-stack">${rendered.join("\n")}</div>`;
}

function renderMarkdown(md) {
  const lines = md.split(/\r?\n/);
  const html = [];
  let inCode = false;
  let codeLang = "";
  let codeLines = [];
  let listType = null;
  let inNestedUl = false;
  let inVerifySection = false;

  const closeNested = () => {
    if (inNestedUl) {
      html.push("</ul></li>");
      inNestedUl = false;
    }
  };
  const closeList = () => {
    closeNested();
    if (listType) {
      html.push(listType === "ol" && inVerifySection ? "</ol></div>" : `</${listType}>`);
      listType = null;
    }
  };

  for (const line of lines) {
    if (line.startsWith("```")) {
      closeList();
      if (!inCode) {
        inCode = true;
        codeLang = line.slice(3).trim();
        codeLines = [];
      } else {
        inCode = false;
        const rawBlock = codeLines.join("\n");
        if (codeLang === "prompt") html.push(renderChatPrompt(rawBlock));
        else if (codeLang === "chat-result") html.push(renderChatResults(rawBlock));
        else html.push(`<div class="code-block"><button class="btn btn--light btn--compact code-copy copy-btn" type="button">${ICONS.copySm}<span class="copy-label">Copy</span></button><pre><code>${escapeHtml(rawBlock)}</code></pre></div>`);
        codeLang = "";
      }
      continue;
    }
    if (inCode) { codeLines.push(line); continue; }
    if (!line.trim()) { closeList(); continue; }
    if (line.startsWith("## ")) {
      closeList();
      const heading = line.slice(3).trim();
      inVerifySection = heading.toLowerCase() === "how to verify";
      html.push(`<h2>${renderInline(heading)}</h2>`);
      continue;
    }
    const nestedBullet = line.match(/^\s{2,}-\s+(.*)$/);
    if (nestedBullet && listType) {
      if (!inNestedUl) {
        const last = html.pop() || "";
        html.push(last.replace(/<\/li>$/, "") + "<ul>");
        inNestedUl = true;
      }
      html.push(`<li>${renderInline(nestedBullet[1])}</li>`);
      continue;
    }
    if (line.startsWith("- ")) {
      closeNested();
      if (listType !== "ul") { closeList(); listType = "ul"; html.push("<ul>"); }
      html.push(`<li>${renderInline(line.slice(2))}</li>`);
      continue;
    }
    if (/^\d+\.\s+/.test(line)) {
      closeNested();
      if (listType !== "ol") {
        closeList();
        listType = "ol";
        html.push(inVerifySection ? '<div class="verify-card"><ol>' : "<ol>");
      }
      html.push(`<li>${renderInline(line.replace(/^\d+\.\s+/, ""))}</li>`);
      continue;
    }
    closeList();
    html.push(`<p>${renderInline(line)}</p>`);
  }
  closeList();
  return html.join("\n");
}

function layout({ title, description, activeNav, rootPrefix, darkHeader = false, body }) {
  const fullTitle = `${title} | Hermes Waltz`;
  const desc = description || "Your inbox, handled without the noise.";
  return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>${escapeHtml(fullTitle)}</title>
  <meta name="description" content="${escapeHtml(desc)}" />
  <meta property="og:type" content="website" />
  <meta property="og:title" content="${escapeHtml(fullTitle)}" />
  <meta property="og:description" content="${escapeHtml(desc)}" />
  <meta name="twitter:card" content="summary" />
  <meta name="twitter:title" content="${escapeHtml(fullTitle)}" />
  <meta name="twitter:description" content="${escapeHtml(desc)}" />
  <link rel="icon" href="${FAVICON_DATA_URI}" />
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&family=Newsreader:opsz,wght@6..72,400;6..72,500&display=swap" rel="stylesheet" />
  <link rel="stylesheet" href="${rootPrefix}assets/style.css?v=${STYLE_VER}" />
</head>
<body>
  <header class="site-header ${darkHeader ? "site-header--dark" : ""}">
    <div class="container header-inner">
      <a class="brand" href="${rootPrefix}index.html">Hermes Waltz</a>
      <nav class="site-nav" aria-label="Main">
        <a href="${rootPrefix}index.html" class="${activeNav === "home" ? "active" : ""}">Home</a>
        <a href="${rootPrefix}use-cases/index.html" class="${activeNav === "use-cases" ? "active" : ""}">Use cases</a>
        <a href="${rootPrefix}quickstart/index.html" class="${activeNav === "quickstart" ? "active" : ""}">Quickstart</a>
        <a href="${REPO_URL}" target="_blank" rel="noreferrer">${ICONS.github}<span>GitHub</span></a>
      </nav>
    </div>
  </header>
  <main>
    ${body}
  </main>
  <footer class="site-footer">
    <div class="container footer-inner">
      <div>Hermes Waltz, MIT License</div>
      <div class="footer-links">
        <a href="${REPO_URL}">Repository</a>
        <a href="${DISCUSSIONS_URL}">GitHub Discussions</a>
      </div>
    </div>
  </footer>
  <script src="${rootPrefix}assets/demo.js?v=${DEMO_VER}"></script>
</body>
</html>
`;
}

function renderIoList(inputSummary, resultSummary) {
  return `
    <div class="io-list">
      <div class="io-item"><span class="io-label">Input</span><span>${escapeHtml(inputSummary)}</span></div>
      <div class="io-item"><span class="io-label">Outcome</span><span>${escapeHtml(resultSummary)}</span></div>
    </div>
  `;
}

function renderCaseCard(uc, rootPrefix, headingTag = "h3") {
  const statusClass = uc.meta.category === "live" ? "status-text status-text--live" : "status-text";
  return `
    <article class="case-card" data-category="${escapeHtml(uc.meta.category)}">
      <span class="${statusClass}">${escapeHtml(uc.meta.badge)}</span>
      <${headingTag} class="case-title"><a href="${rootPrefix}use-cases/${escapeHtml(uc.meta.slug)}/index.html">${escapeHtml(uc.meta.title)}</a></${headingTag}>
      ${renderIoList(uc.meta.input_summary, uc.meta.result_summary)}
      <div class="case-foot">
        <span>Inbox <strong>${escapeHtml(uc.meta.inbox_source)}</strong></span>
        <span>Open recipe</span>
      </div>
    </article>
  `;
}

function buildHome(useCases) {
  const featured = useCases.filter((u) => u.meta.category === "live");
  const body = `
    <section class="painterly-hero" id="hero-band" style="background-image: url('assets/hero-ballroom.jpg');">
      <div class="container">
        <div class="hero-inner">
          <div class="hero-copy">
            <h1>Your inbox, handled without the noise.</h1>
            <p class="lead">Hermes Waltz triages your mail, calendar, and tasks, and wakes your chat only when you need to decide.</p>
            <div class="cta-row">
              <a class="btn btn--accent" href="use-cases/index.html">Explore use cases</a>
              <a class="btn btn--light" href="quickstart/index.html">5-minute Quickstart</a>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section class="band band--light">
      <div class="container">
        <div class="band-head">
          <h2>One calm loop across every source</h2>
          <p>Switch between two sample emails to see how Waltz triages an item and chooses between silent cleanup and a pre-authorized action.</p>
        </div>

        <div class="workbench" id="interactive-demo">
          <div class="workbench-bar">
            <div class="seg-tabs" role="tablist" aria-label="Sample email scenarios">
              <button class="seg-tab" type="button" role="tab" data-scenario="fyi" aria-selected="true">FYI email</button>
              <button class="seg-tab" type="button" role="tab" data-scenario="auto_action" aria-selected="false">Confirmed booking</button>
            </div>
            <span class="workbench-note">Sample inbox workflow</span>
          </div>
          <div class="workbench-cols">
            <div class="wb-col">
              <h3 class="wb-head inline-label">${ICONS.mailSm}<span>Inbox item</span></h3>
              <div class="wb-meta" id="demo-mail-from"></div>
              <div class="wb-subject" id="demo-mail-subject"></div>
              <p class="wb-body" id="demo-mail-body"></p>
            </div>
            <div class="wb-col wb-col--trace">
              <h3 class="wb-head inline-label">${ICONS.traceSm}<span>Triage trace</span></h3>
              <div class="trace-list">
                <div class="trace-row"><span class="trace-k">mode</span><span class="trace-v" id="demo-trace-mode"></span></div>
                <div class="trace-row"><span class="trace-k">rule</span><span class="trace-v trace-v--accent" id="demo-trace-rule"></span></div>
                <div class="trace-row"><span class="trace-k">notify</span><span class="trace-v" id="demo-trace-notify"></span></div>
                <div class="trace-row"><span class="trace-k">decision</span><span class="trace-v trace-v--accent" id="demo-trace-decision"></span></div>
              </div>
              <p class="trace-note" id="demo-trace-reason"></p>
            </div>
            <div class="wb-col wb-col--outcome">
              <h3 class="wb-head inline-label">${ICONS.checkSm}<span>Outcome</span></h3>
              <div class="outcome-status" id="demo-outcome-status"></div>
              <div id="demo-outcome-detail"></div>
            </div>
          </div>
        </div>
      </div>
    </section>

    <section class="band band--warm" id="visual-showcase">
      <div class="container">
        <div class="split-grid">
          <div class="split-copy">
            <div class="shot-copy" data-shot-copy="chat">
              <h2>Quiet by default, helpful when it wakes you</h2>
              <p>When nothing needs you, Waltz stays silent. When something does, it brings context from your mail, calendar, and tasks into one thread.</p>
              <div class="path-list">
                <div class="path-item">
                  ${ICONS.clock}
                  <div>
                    <h3>Cross-check your context</h3>
                    <p>Combine calendar events, confirmation emails, and recent notes before reminding you.</p>
                  </div>
                </div>
                <div class="path-item">
                  ${ICONS.shieldSm}
                  <div>
                    <h3>Flag security alerts safely</h3>
                    <p>Surface unusual logins without clicking links or modifying the original email.</p>
                  </div>
                </div>
                <div class="path-item">
                  ${ICONS.checkCircle}
                  <div>
                    <h3>Log follow-ups automatically</h3>
                    <p>Turn delivery dates and clear deadlines into tasks without extra noise.</p>
                  </div>
                </div>
                <div class="path-item">
                  ${ICONS.message}
                  <div>
                    <h3>Finish with one reply</h3>
                    <p>Tell Hermes what to archive or keep right inside the same chat thread.</p>
                  </div>
                </div>
              </div>
            </div>
            <div class="shot-copy" data-shot-copy="trace" hidden>
              <h2>Four paths per item, full trace on every poll</h2>
              <p>When nothing changes, Waltz runs zero LLM calls and sends zero messages. When something arrives, every decision stays inspectable in the Webapp sidebar.</p>
              <div class="path-list">
                <div class="path-item">
                  ${ICONS.bellOff}
                  <div>
                    <h3>Stay silent</h3>
                    <p>Skip routine noise and keep your chat stream calm.</p>
                  </div>
                </div>
                <div class="path-item">
                  ${ICONS.checkCircle}
                  <div>
                    <h3>Run an auto-action</h3>
                    <p>Trash FYI mail or log confirmed bookings inside your Hermes approval policy.</p>
                  </div>
                </div>
                <div class="path-item">
                  ${ICONS.clock}
                  <div>
                    <h3>Defer until due</h3>
                    <p>Schedule lead-time reminders or durable follow-up timers.</p>
                  </div>
                </div>
                <div class="path-item">
                  ${ICONS.message}
                  <div>
                    <h3>Ask in your chat</h3>
                    <p>Wake your bound Discord, Telegram, mobile app, or whatever channel you use only when a change needs judgment.</p>
                  </div>
                </div>
              </div>
            </div>
          </div>
          <figure class="shot-figure">
            <div class="shot-bar">
              <div class="seg-tabs" role="tablist" aria-label="Product views">
                <button class="seg-tab" type="button" role="tab" data-shot-tab="chat" aria-selected="true">In your chat</button>
                <button class="seg-tab" type="button" role="tab" data-shot-tab="trace" aria-selected="false">Webapp trace</button>
              </div>
              <span class="workbench-note" id="shot-badge">Sample Discord thread</span>
            </div>
            <div class="shot-frame">
              <div class="shot-panel" data-shot-panel="chat">
                <div class="dc-mock" aria-label="Sample Discord thread showing Hermes Waltz reminders, security alerts, and follow-up actions">
                  <div class="dc-header">
                    <span class="dc-channel"># waltz</span>
                    <span class="dc-sep">&rsaquo;</span>
                    <span class="dc-thread">personal</span>
                  </div>
                  <div class="dc-feed">
                    <div class="dc-msg">
                      <div class="dc-avatar dc-avatar--bot" aria-hidden="true">H</div>
                      <div class="dc-content">
                        <div class="dc-meta">
                          <span class="dc-author">Hermes</span>
                          <span class="dc-bot-tag">APP</span>
                          <span class="dc-time">Today at 11:02 AM</span>
                        </div>
                        <div class="dc-text">
                          <p><strong>14:00 Bouldering session reminder.</strong> Your calendar blocks until 15:00, but the gym confirmation email notes a 15:15 finish.</p>
                          <p>You logged a heavy grip session two days ago. How are your fingers and forearms feeling today?</p>
                        </div>
                      </div>
                    </div>

                    <div class="dc-msg">
                      <div class="dc-avatar dc-avatar--user" aria-hidden="true">Y</div>
                      <div class="dc-content">
                        <div class="dc-meta">
                          <span class="dc-author">You</span>
                          <span class="dc-time">Today at 11:19 AM</span>
                        </div>
                        <div class="dc-text">
                          <p>Feeling good, keeping today light with technique drills only.</p>
                        </div>
                        <div class="dc-reactions"><span class="dc-react">&#x2705; 1</span></div>
                      </div>
                    </div>

                    <div class="dc-msg">
                      <div class="dc-avatar dc-avatar--bot" aria-hidden="true">H</div>
                      <div class="dc-content">
                        <div class="dc-reply">@You Feeling good, keeping today light with technique drills only.</div>
                        <div class="dc-meta">
                          <span class="dc-author">Hermes</span>
                          <span class="dc-bot-tag">APP</span>
                          <span class="dc-time">Today at 11:20 AM</span>
                        </div>
                        <div class="dc-text">
                          <p>Got it. Skipping the intense warmup plan for today.</p>
                        </div>
                      </div>
                    </div>

                    <div class="dc-msg">
                      <div class="dc-avatar dc-avatar--bot" aria-hidden="true">H</div>
                      <div class="dc-content">
                        <div class="dc-meta">
                          <span class="dc-author">Hermes</span>
                          <span class="dc-bot-tag">APP</span>
                          <span class="dc-time">Today at 12:13 PM</span>
                        </div>
                        <div class="dc-text">
                          <p><strong>Notion security alert:</strong> New Android login detected. If this wasn't you, check your Notion app directly instead of clicking email links.</p>
                          <ul>
                            <li><strong>Desk lamp order:</strong> Delivery scheduled for Jan 10-13. Added <em>Check package on arrival</em> to Google Tasks.</li>
                          </ul>
                          <p class="dc-subtle">Both emails are still untouched in your inbox.</p>
                        </div>
                        <div class="dc-embed">
                          <div class="dc-embed-title">Google Tasks</div>
                          <div class="dc-embed-desc">Check package on arrival &middot; Due Jan 13</div>
                        </div>
                      </div>
                    </div>

                    <div class="dc-msg">
                      <div class="dc-avatar dc-avatar--user" aria-hidden="true">Y</div>
                      <div class="dc-content">
                        <div class="dc-meta">
                          <span class="dc-author">You</span>
                          <span class="dc-time">Today at 12:18 PM</span>
                        </div>
                        <div class="dc-text">
                          <p>Archive the order email and keep the security alert.</p>
                        </div>
                        <div class="dc-reactions"><span class="dc-react">&#x2705; 1</span></div>
                      </div>
                    </div>

                    <div class="dc-msg">
                      <div class="dc-avatar dc-avatar--bot" aria-hidden="true">H</div>
                      <div class="dc-content">
                        <div class="dc-meta">
                          <span class="dc-author">Hermes</span>
                          <span class="dc-bot-tag">APP</span>
                          <span class="dc-time">Today at 12:18 PM</span>
                        </div>
                        <div class="dc-text">
                          <p>Archived the order confirmation and left the Notion login alert in your inbox.</p>
                        </div>
                      </div>
                    </div>
                  </div>
                  <div class="dc-composer">Message #personal</div>
                </div>
              </div>
              <div class="shot-panel" data-shot-panel="trace" hidden>
                <img
                  src="assets/webapp-run-trace.jpg"
                  alt="Hermes Waltz Webapp sidebar showing route settings and an expanded silent run trace"
                  loading="lazy"
                />
              </div>
            </div>
            <figcaption class="shot-caption" id="shot-caption">
              Synthetic example based on daily Discord use: calendar reminders cross-checked with mail, security alerts, automatic task creation, and one-line follow-up cleanup.
            </figcaption>
          </figure>
        </div>
      </div>
    </section>

    <section class="painterly-cta" id="cta-band" style="background-image: url('assets/hero-ballroom.jpg');">
      <div class="container">
        <div>
          <h2>Let Hermes watch your inbox.</h2>
          <p>Install the plugin in five minutes and verify your first silent Gmail cleanup.</p>
        </div>
        <div class="cta-row">
          <a class="btn btn--accent" href="quickstart/index.html">Start with Quickstart</a>
          <a class="btn btn--light" href="use-cases/index.html">Explore use cases</a>
        </div>
      </div>
    </section>

    <section class="band band--light">
      <div class="container">
        <div class="band-head">
          <h2>Verified in daily use</h2>
          <p>Copy a prompt and send it to Hermes in chat, or adjust the same rules in the Webapp sidebar.</p>
        </div>
        <div class="case-grid">
          ${featured.map((uc) => renderCaseCard(uc, "")).join("\n")}
        </div>
        <div class="cta-row" style="margin-top: 28px;">
          <a class="btn btn--outline" href="use-cases/index.html">View all ${useCases.length} use cases</a>
        </div>
      </div>
    </section>
  `;
  return layout({
    title: "Your inbox, handled without the noise",
    description: "Hermes Waltz triages your mail, calendar, and tasks, and wakes your chat only when you need to decide.",
    activeNav: "home",
    rootPrefix: "",
    darkHeader: true,
    body,
  });
}

function buildQuickstart() {
  const installCmd = `git clone --branch v0.18.0 https://github.com/HatsuneMiku3939/hermes-waltz.git ~/.hermes/plugins/hermes-waltz
mkdir -p ~/.hermes/desktop-plugins/hermes-waltz
cp ~/.hermes/plugins/hermes-waltz/desktop/plugin.js ~/.hermes/desktop-plugins/hermes-waltz/plugin.js
hermes plugins enable hermes-waltz
hermes config set plugins.entries.hermes-waltz.allow_gateway_injection true
hermes plugins doctor hermes-waltz
hermes gateway restart`;

  const bindPrompt = `Bind this channel as my "personal" Waltz route with Gmail and full triage enabled.
ack: Bound route "personal" to this channel and saved your current inbox as a baseline. Existing mail stays untouched; Waltz will handle new mail going forward.`;

  const fyiPrompt = `Add a Gmail rule to my personal route: if an email has [Waltz-FYI-Test] in the subject or is routine promotional FYI mail with no action needed, move it to Trash without notifying me. If it is personal or unclear, leave it untouched and notify me in chat.
ack: Added the FYI Trash cleanup rule to your "personal" route.`;

  const sampleMail = `Subject: [Waltz-FYI-Test] Weekly promo update (no action needed)
Body: Test FYI email for Hermes Waltz Quickstart. No reply or review required.`;

  const quickstartResult = `channel: #personal (your bound channel)
badge: Quiet cleanup, 0 notifications
tone: live
mode: silent
trace: Silent
message: The test email moved to Gmail Trash while your chat stayed silent.`;

  const sandboxPrompt = `Test a draft Gmail rule on my personal route against recent invoice emails without saving it: archive routine SaaS receipts silently, and alert me in chat if a payment fails.
ack: Previewed the draft rule against 2 recent Gmail items from your "personal" route. No settings were saved and no external tools ran.`;

  const sandboxResult = `channel: #personal, Triage Sandbox preview
badge: DRY RUN, 0 writes
tone: live
mode: message
message: **Preview diff:** 1 new Gmail rule (routine SaaS receipts), 0 conflicts with existing rules.
• Stripe receipt (USD 20.00): matches the new archive rule -> would archive silently.
• Card declined notice: hits the stop condition -> would alert \`#personal\` with the invoice details.
Reply "save it" if you want me to turn this rule on.`;

  const body = `
    <section class="sub-hero">
      <div class="container">
        <h1>Install and verify your first Gmail cleanup</h1>
        <p class="lead">Set one FYI rule, email yourself a test message, and confirm it lands in Gmail Trash.</p>
      </div>
    </section>

    <section class="band band--light">
      <div class="container prose">
        <h2>1. Install the plugin</h2>
        <p>Requires Hermes Agent <code>&gt;= 0.22.6</code> and <code>plugins.isolation: in_process</code>. Full options live in the <a href="${REPO_URL}#installation-and-quick-start" target="_blank" rel="noreferrer">install guide</a>.</p>
        <div class="code-block">
          <button class="btn btn--light btn--compact code-copy copy-btn" type="button" data-copy-target="install-cmd">${ICONS.copySm}<span class="copy-label">Copy</span></button>
          <pre id="install-cmd"><code>${escapeHtml(installCmd)}</code></pre>
        </div>

        <h2>2. Supported inbox sources</h2>
        <p>Five built-in integrations work out of the box, and you can connect other tools already available in your Hermes setup.</p>
        <table class="data-table">
          <thead>
            <tr><th>Type</th><th>Sources</th><th>Details</th></tr>
          </thead>
          <tbody>
            <tr>
              <td><span class="status-text status-text--live">Built-in</span></td>
              <td>Gmail, Google Calendar, Google Tasks, Linear, Notion</td>
              <td>Dedicated settings in the Webapp sidebar or via chat</td>
            </tr>
            <tr>
              <td><span class="status-text">Custom</span></td>
              <td>Hosted connectors, MCP servers, or plugin tools</td>
              <td>Connect other tools in your Hermes setup, such as GitHub notifications via MCP</td>
            </tr>
          </tbody>
        </table>

        <h2>3. First Gmail walkthrough</h2>
        <ol>
          <li><strong>Connect Gmail:</strong> Connect your Gmail account in Hermes (ask Hermes to connect Gmail, or enable it in your Hermes Connections settings).</li>
          <li><strong>Bind your channel:</strong> In Discord, Telegram, mobile app, or whatever channel you use, send this prompt to Hermes:</li>
        </ol>
        ${renderChatPrompt(bindPrompt)}
        <ol start="3">
          <li><strong>Add your FYI cleanup rule:</strong> Send this follow-up prompt so Hermes saves the rule for you:</li>
        </ol>
        ${renderChatPrompt(fyiPrompt)}
        <ol start="4">
          <li><strong>Send a test email to yourself:</strong> Copy this sample message and email it to your own Gmail address:</li>
        </ol>
        <div class="code-block">
          <button class="btn btn--light btn--compact code-copy copy-btn" type="button" data-copy-target="sample-mail">${ICONS.copySm}<span class="copy-label">Copy</span></button>
          <pre id="sample-mail"><code>${escapeHtml(sampleMail)}</code></pre>
        </div>
        <ol start="5">
          <li><strong>Verify the outcome:</strong> Wait for the next poll (or click <strong>Wake Now</strong> in the Webapp sidebar), then check Gmail Trash and Run Trace Inspector:</li>
        </ol>
        ${renderChatResults(quickstartResult)}

        <h2>4. Test rules before saving (Triage Sandbox)</h2>
        <p>You do not need to send yourself a test email every time you add or edit a rule. Ask Hermes to preview a draft rule against past emails, a past run, or a sample message you type in chat. You see what would stay silent and what would alert your channel, with nothing saved and no external actions run.</p>
        ${renderChatPrompt(sandboxPrompt)}
        ${renderChatResults(sandboxResult)}
        <div class="cta-row" style="margin-top: 28px;">
          <a class="btn btn--accent" href="../use-cases/index.html">Explore use cases</a>
        </div>
      </div>
    </section>
  `;
  return layout({
    title: "Quickstart",
    description: "Install Hermes Waltz and verify your first Gmail FYI cleanup in 5 minutes.",
    activeNav: "quickstart",
    rootPrefix: "../",
    body,
  });
}

function buildUseCasesIndex(useCases) {
  const liveCount = useCases.filter((u) => u.meta.category === "live").length;
  const recipeCount = useCases.filter((u) => u.meta.category === "recipe").length;

  const body = `
    <section class="sub-hero">
      <div class="container">
        <h1>Pick a setup and run it in Hermes</h1>
        <p class="lead">Copy the prompt to Hermes and tune the stop conditions to match your comfort level.</p>
        <div class="seg-tabs" role="tablist" aria-label="Filter use cases" style="margin-top: 20px;">
          <button class="seg-tab" type="button" data-filter="all" aria-selected="true">All (${useCases.length})</button>
          <button class="seg-tab" type="button" data-filter="live" aria-selected="false">Verified in daily use (${liveCount})</button>
          <button class="seg-tab" type="button" data-filter="recipe" aria-selected="false">Example recipes (${recipeCount})</button>
        </div>
      </div>
    </section>

    <section class="band band--light">
      <div class="container">
        <div class="case-grid">
          ${useCases.map((uc) => renderCaseCard(uc, "../", "h2")).join("\n")}
        </div>
      </div>
    </section>

    <section class="band band--warm">
      <div class="container">
        <div class="band-head" style="margin-bottom: 24px;">
          <h2>More setups on GitHub</h2>
          <p>Share what works, where you hit friction, or what you intentionally kept manual.</p>
        </div>
        <a class="btn btn--outline" href="${DISCUSSIONS_URL}" target="_blank" rel="noreferrer">Open GitHub Discussions</a>
      </div>
    </section>
  `;
  return layout({
    title: "Use cases",
    description: "Verified daily workflows and example recipes for Hermes Waltz with inputs, outcomes, and stop conditions.",
    activeNav: "use-cases",
    rootPrefix: "../",
    body,
  });
}

function buildUseCaseDetail(uc) {
  const statusClass = uc.meta.category === "live" ? "status-text status-text--live" : "status-text";
  const body = `
    <section class="sub-hero">
      <div class="container">
        <a class="back-link" href="../index.html">Back to all use cases</a>
        <div style="margin-bottom: 8px;">
          <span class="${statusClass}">${escapeHtml(uc.meta.badge)}</span>
        </div>
        <h1>${escapeHtml(uc.meta.title)}</h1>
        <div class="detail-summary">
          <div class="detail-io">
            <div class="detail-io-col">
              <div class="detail-io-k inline-label">${ICONS.inboxSm}<span>Input</span></div>
              <div class="detail-io-v">${escapeHtml(uc.meta.input_summary)}</div>
            </div>
            <div class="detail-io-col">
              <div class="detail-io-k inline-label">${ICONS.checkSm}<span>Outcome</span></div>
              <div class="detail-io-v">${escapeHtml(uc.meta.result_summary)}</div>
            </div>
          </div>
          <div class="detail-meta-strip">
            <span class="detail-meta-item">${ICONS.inboxSm}<span>Inbox source</span> <strong>${escapeHtml(uc.meta.inbox_source)}</strong></span>
            <span class="detail-meta-item">${ICONS.wrenchSm}<span>Action tool</span> <strong>${escapeHtml(uc.meta.action_tools)}</strong></span>
          </div>
        </div>
      </div>
    </section>

    <section class="band band--light">
      <div class="container prose">
        ${uc.html}
        <div class="cta-row" style="margin-top: 32px; padding-top: 24px; border-top: 1px solid var(--border);">
          <a class="btn btn--accent" href="../../quickstart/index.html">Start with Quickstart</a>
          <a class="btn btn--outline" href="../index.html">Browse other use cases</a>
        </div>
      </div>
    </section>
  `;
  return layout({
    title: uc.meta.title,
    description: `${uc.meta.input_summary} to ${uc.meta.result_summary}`,
    activeNav: "use-cases",
    rootPrefix: "../../",
    body,
  });
}

function writeOut(relPath, content) {
  const full = path.join(DIST_DIR, relPath);
  fs.mkdirSync(path.dirname(full), { recursive: true });
  fs.writeFileSync(full, content, "utf8");
}

function main() {
  fs.rmSync(DIST_DIR, { recursive: true, force: true });
  fs.mkdirSync(path.join(DIST_DIR, "assets"), { recursive: true });

  for (const file of fs.readdirSync(ASSETS_DIR)) {
    fs.copyFileSync(path.join(ASSETS_DIR, file), path.join(DIST_DIR, "assets", file));
  }

  const files = fs
    .readdirSync(CONTENT_DIR)
    .filter((f) => f.endsWith(".md"))
    .sort();

  const useCases = files
    .map((file) => {
      const raw = fs.readFileSync(path.join(CONTENT_DIR, file), "utf8");
      const { meta, body } = parseFrontmatter(raw);
      return { file, meta, html: renderMarkdown(body) };
    })
    .sort((a, b) => {
      if (a.meta.category !== b.meta.category) return a.meta.category === "live" ? -1 : 1;
      return a.file.localeCompare(b.file);
    });

  writeOut("index.html", buildHome(useCases));
  writeOut("quickstart/index.html", buildQuickstart());
  writeOut("use-cases/index.html", buildUseCasesIndex(useCases));
  for (const uc of useCases) {
    writeOut(`use-cases/${uc.meta.slug}/index.html`, buildUseCaseDetail(uc));
  }

  console.log(`Built ${useCases.length} use cases into ${DIST_DIR}`);
}

main();
