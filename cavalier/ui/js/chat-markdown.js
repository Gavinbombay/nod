/*
 * Cavalier Chat Markdown (v31, REQ-20)
 *
 * Small, safe markdown renderer for chat bubbles:
 *   - Fenced code blocks (```lang ... ```) in frosted dark-glass frames with a language badge
 *     and a 1-click Copy button (delegated on #chat-log via bindCodeCopy).
 *   - An unclosed fence (a reply still streaming) renders as a code block to the end.
 *   - Inline `code` pills, [label](https://...) links, bare https links, **bold**, *bold*, _italic_,
 *     bullet lists and paragraphs.
 *
 * Zero XSS: every piece of user/model text is HTML-escaped BEFORE any markup is added. Only
 * http(s) links are ever emitted. Copy reads the rendered code's textContent, never HTML.
 */

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

const LANG_ALIASES = {
  sh: "bash", shell: "bash", zsh: "bash", bash: "bash", console: "bash", shellsession: "bash", terminal: "bash",
  py: "python", python: "python", python3: "python",
  rs: "rust", rust: "rust",
  json: "json", jsonc: "json", json5: "json",
  js: "javascript", javascript: "javascript", mjs: "javascript",
  ts: "typescript", typescript: "typescript",
  yml: "yaml", yaml: "yaml", toml: "toml", ini: "ini",
  html: "html", css: "css", sql: "sql", diff: "diff", patch: "diff",
  go: "go", c: "c", cpp: "cpp", "c++": "cpp", txt: "text", text: "text", plaintext: "text",
};

export function normalizeLang(raw) {
  const l = String(raw || "").trim().toLowerCase();
  if (!l) return "code";
  if (LANG_ALIASES[l]) return LANG_ALIASES[l];
  return /^[a-z0-9][a-z0-9+#._-]{0,15}$/.test(l) ? l : "code";
}

export function codeBlockHtml(body, lang) {
  const name = normalizeLang(lang);
  const code = String(body ?? "").replace(/\n$/, "");
  const lines = code ? code.split("\n").length : 0;
  return `<div class="chat-code" data-lang="${esc(name)}">`
    + `<div class="chat-code-head"><span class="chat-code-lang mono">${esc(name)}</span>`
    + `${lines > 1 ? `<span class="chat-code-lines mono">${lines} lines</span>` : ""}`
    + `<button type="button" class="chat-code-copy mono" data-code-copy aria-label="Copy ${name === "code" ? "" : esc(name) + " "}code">Copy</button></div>`
    + `<pre class="chat-code-pre" tabindex="0"><code>${esc(code)}</code></pre></div>`;
}

function formatInline(s) {
  // Pull inline code spans out first so their contents never get bold/link treatment.
  const spans = [];
  let out = esc(s).replace(/`([^`\n]+)`/g, (_, c) => {
    spans.push(`<code class="chat-inline-code">${c}</code>`);
    return `\u0000${spans.length - 1}\u0000`;
  });
  // Markdown links [label](https://...) only (javascript: and friends never match).
  out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  // Bare https:// links
  out = out.replace(/(^|[\s(])(https?:\/\/[^\s)<]+)/g, '$1<a href="$2" target="_blank" rel="noopener noreferrer">$2</a>');
  // Bold (**text** and phone-paste *text*)
  out = out.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/(^|[\s(>])\*([^\s*][^*\n]*?[^\s*]|[^\s*])\*(?=[\s.,!?;:)<]|$)/g, "$1<strong>$2</strong>");
  // Italic (_text_)
  out = out.replace(/(^|[\s(>])_([^\s_][^_\n]*?[^\s_]|[^\s_])_(?=[\s.,!?;:)<]|$)/g, "$1<em>$2</em>");
  return out.replace(/\u0000(\d+)\u0000/g, (_, i) => spans[Number(i)] || "");
}

function proseHtml(text) {
  return String(text || "").split(/\n{2,}/).map((blk) => {
    const t = blk.trim();
    if (!t) return "";
    const lines = t.split("\n");
    const allList = lines.every((ln) => /^[-*•]\s+/.test(ln.trim()));
    if (allList) {
      return `<ul>${lines.map((ln) => `<li>${formatInline(ln.trim().replace(/^[-*•]\s+/, ""))}</li>`).join("")}</ul>`;
    }
    return `<p>${lines.map((ln) => formatInline(ln)).join("<br>")}</p>`;
  }).filter(Boolean).join("");
}

/* Split source into prose and fenced-code segments. Fences open at a line start. */
function segments(src) {
  const out = [];
  const re = /(^|\n)[ \t]*```([^\n`]*)\n?([\s\S]*?)(?:\n[ \t]*```[ \t]*(?=\n|$)|```|$)/g;
  let last = 0;
  let m;
  while ((m = re.exec(src)) !== null) {
    const start = m.index + m[1].length;
    if (start > last) out.push({ kind: "text", body: src.slice(last, start) });
    out.push({ kind: "code", lang: m[2].trim().split(/\s+/)[0] || "", body: m[3] });
    last = re.lastIndex;
    if (m[0].length === 0) re.lastIndex++;
  }
  if (last < src.length) out.push({ kind: "text", body: src.slice(last) });
  return out;
}

export function renderChatMarkdown(raw) {
  const src = String(raw || "").replace(/\r\n/g, "\n");
  if (!src.trim()) return "";
  const html = segments(src).map((seg) => (seg.kind === "code" ? codeBlockHtml(seg.body, seg.lang) : proseHtml(seg.body))).join("");
  return html || `<p>${esc(src)}</p>`;
}

/* Delegated Copy handler. copyFn(text) -> Promise<boolean>. Flips to "Copied" for 1.2s. */
export function bindCodeCopy(root, copyFn) {
  if (!root || root.__cavalierCodeCopy) return;
  root.__cavalierCodeCopy = true;
  root.addEventListener("click", async (e) => {
    const btn = e.target && e.target.closest ? e.target.closest("[data-code-copy]") : null;
    if (!btn || !root.contains(btn)) return;
    e.preventDefault();
    const frame = btn.closest(".chat-code");
    const codeEl = frame && frame.querySelector("pre code");
    if (!codeEl) return;
    let ok = false;
    try { ok = await copyFn(codeEl.textContent || ""); } catch (_) { ok = false; }
    clearTimeout(btn.__copyTimer);
    btn.textContent = ok ? "Copied" : "Copy failed";
    btn.classList.toggle("is-copied", ok);
    btn.classList.toggle("is-failed", !ok);
    btn.__copyTimer = setTimeout(() => {
      btn.textContent = "Copy";
      btn.classList.remove("is-copied", "is-failed");
    }, 1200);
  });
}

/* v36: plain-text form of a reply for the bubble Copy pill. Same segments() split as the renderer,
 * so code blocks keep their exact text and prose loses only its markdown punctuation. */
export function chatPlainText(raw) {
  const src = String(raw || "").replace(/\r\n/g, "\n");
  if (!src.trim()) return "";
  return segments(src).map((seg) => {
    if (seg.kind === "code") return String(seg.body || "").replace(/\n$/, "");
    return String(seg.body || "")
      .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, "$1 ($2)")
      .replace(/`([^`\n]+)`/g, "$1")
      .replace(/\*\*([^*\n]+)\*\*/g, "$1")
      .replace(/__([^_\n]+)__/g, "$1")
      .replace(/(^|[\s(])\*([^\s*][^*\n]*?[^\s*]|[^\s*])\*(?=[\s.,!?;:)]|$)/gm, "$1$2")
      .replace(/(^|[\s(])_([^\s_][^_\n]*?[^\s_]|[^\s_])_(?=[\s.,!?;:)]|$)/gm, "$1$2")
      .replace(/^[ \t]*#{1,6}[ \t]+/gm, "")
      .replace(/^[ \t]*[*•][ \t]+/gm, "- ")
      .trim();
  }).filter(Boolean).join("\n\n").trim();
}

/* v36: delegated handler for the corner Copy pill on Cavalier bubbles.
 * getText(idx) -> string. Flashes green "Copied" for 1.4s like the code-block Copy. */
export function bindBubbleCopy(root, copyFn, getText) {
  if (!root || root.__cavalierBubbleCopy) return;
  root.__cavalierBubbleCopy = true;
  root.addEventListener("click", async (e) => {
    const btn = e.target && e.target.closest ? e.target.closest("[data-bubble-copy]") : null;
    if (!btn || !root.contains(btn)) return;
    e.preventDefault();
    e.stopPropagation();
    const text = getText(Number(btn.getAttribute("data-bubble-copy")));
    let ok = false;
    if (text) { try { ok = await copyFn(text); } catch (_) { ok = false; } }
    const label = btn.querySelector(".cbc-label");
    clearTimeout(btn.__copyTimer);
    if (label) label.textContent = ok ? "Copied" : "Copy failed";
    btn.classList.toggle("is-copied", ok);
    btn.classList.toggle("is-failed", !ok);
    btn.__copyTimer = setTimeout(() => {
      if (label) label.textContent = "Copy";
      btn.classList.remove("is-copied", "is-failed");
    }, 1400);
  });
}
