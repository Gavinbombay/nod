import { esc } from "./util.js";

function tokenize(text) {
  return String(text ?? "").match(/\s+|[^\s]+/g) || [];
}

export function diffTokens(aText, bText) {
  const a = tokenize(aText);
  const b = tokenize(bText);
  const m = a.length;
  const n = b.length;
  const dp = Array.from({ length: m + 1 }, () => new Uint16Array(n + 1));

  for (let i = m - 1; i >= 0; i--) {
    for (let j = n - 1; j >= 0; j--) {
      if (a[i] === b[j]) dp[i][j] = dp[i + 1][j + 1] + 1;
      else dp[i][j] = Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }

  const out = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    if (a[i] === b[j]) { out.push({ kind: "eq", val: a[i] }); i++; j++; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) { out.push({ kind: "del", val: a[i++] }); }
    else { out.push({ kind: "add", val: b[j++] }); }
  }
  while (i < m) out.push({ kind: "del", val: a[i++] });
  while (j < n) out.push({ kind: "add", val: b[j++] });
  return out;
}

export function renderDiffComparator(container, { draftA = "", draftB = "", onApply }) {
  let a = String(draftA);
  let b = String(draftB);

  const renderDiffHtml = () => {
    const tokens = diffTokens(a, b);
    return tokens.map((t) => {
      if (t.kind === "add") return `<span class="diff-add">${esc(t.val)}</span>`;
      if (t.kind === "del") return `<span class="diff-del">${esc(t.val)}</span>`;
      return esc(t.val);
    }).join("") || "<span class='muted'>Enter both drafts to inspect word-level differences.</span>";
  };

  container.innerHTML = `
    <div class="stack-sm">
      <div class="grid-2">
        <div>
          <label class="field-label">Draft A</label>
          <textarea class="textarea mono" data-diff-a rows="4">${esc(a)}</textarea>
        </div>
        <div>
          <label class="field-label">Draft B</label>
          <textarea class="textarea mono" data-diff-b rows="4">${esc(b)}</textarea>
        </div>
      </div>
      <div class="diff-view" aria-label="Word diff">${renderDiffHtml()}</div>
      <div class="row">
        <button type="button" class="btn btn-sm" data-diff-keep="a">Keep A</button>
        <button type="button" class="btn btn-sm" data-diff-keep="b">Keep B</button>
        <button type="button" class="btn btn-sm btn-primary" data-diff-keep="merge">Merge Unique</button>
      </div>
    </div>
  `;

  container.querySelector("[data-diff-a]")?.addEventListener("input", (e) => {
    a = e.target.value;
    const v = container.querySelector(".diff-view");
    if (v) v.innerHTML = renderDiffHtml();
  });
  container.querySelector("[data-diff-b]")?.addEventListener("input", (e) => {
    b = e.target.value;
    const v = container.querySelector(".diff-view");
    if (v) v.innerHTML = renderDiffHtml();
  });
  container.querySelectorAll("[data-diff-keep]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.getAttribute("data-diff-keep");
      if (mode === "a") onApply?.(a);
      else if (mode === "b") onApply?.(b);
      else onApply?.(`${a.trim()}\n\n${b.trim()}`.trim());
    });
  });
}
