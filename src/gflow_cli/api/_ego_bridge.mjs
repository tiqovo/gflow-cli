/* Persistent NDJSON-RPC bridge running inside `ego-browser nodejs`.
 *
 * Host wrapper injects:
 *   const __BRIDGE_SOCK = "...";
 *   const __BRIDGE_SPACE = "...";
 */

const net = await import("node:net");
const rlMod = await import("node:readline");
const fs = await import("node:fs/promises");

const task = await taskSpace(__BRIDGE_SPACE);
const pages = new Map(); // pageId -> PageState
const activeFetchIntercepts = new Map(); // fetchRequestId -> { pageId, settled }
let nextPageSeq = 1;
let closing = false;
let sockRef = null;

function sendJson(obj) {
  if (!sockRef || sockRef.destroyed) return;
  try {
    sockRef.write(JSON.stringify(obj) + "\n");
  } catch {
    // Socket closed during teardown.
  }
}

function emitEvent(event, payload) {
  sendJson({ event, ...payload });
}

function serializeError(err) {
  const name = err?.name || err?.constructor?.name || "Error";
  const message = err?.message ? String(err.message) : String(err);
  return { error: message, errorType: name };
}

function wrapEvaluateExpr(expr, hasArg, arg) {
  const argCode = hasArg ? JSON.stringify(arg) : "";
  return `(() => {
    const __v = (${expr});
    return typeof __v === "function" ? __v(${argCode}) : __v;
  })()`;
}

async function initPageState(label, page) {
  let currentUrl = "about:blank";
  try {
    currentUrl = await page.url();
  } catch {
    currentUrl = "about:blank";
  }
  const state = {
    id: label,
    page,
    url: currentUrl,
    closed: false,
    navigating: false,
    pumping: false,
    fetchEnabled: false,
    metaByReqId: new Map(),
    pumpTimer: null,
  };
  pages.set(label, state);
  await page.cdp("Network.enable", {}).catch(() => {});
  await page.cdp("Page.enable", {}).catch(() => {});
  state.pumpTimer = setInterval(() => {
    void pumpPageEvents(state);
  }, 40);
  return state;
}

async function drainAndEmitEvents(state) {
  if (closing || state.closed) return;
  let evs;
  try {
    evs = await state.page.events();
  } catch {
    return;
  }
  if (!Array.isArray(evs) || evs.length === 0) return;

  for (const ev of evs) {
    const method = ev?.method;
    const p = ev?.params || {};
    if (method === "Network.requestWillBeSent") {
      emitEvent("request", {
        pageId: state.id,
        requestId: p.requestId || "",
        url: p.request?.url || "",
        method: p.request?.method || "GET",
        postData: p.request?.postData ?? null,
        headers: p.request?.headers || {},
        resourceType: p.type || "",
      });
    } else if (method === "Network.responseReceived") {
      if (p.requestId) {
        state.metaByReqId.set(p.requestId, p.response || {});
      }
    } else if (method === "Network.loadingFinished") {
      const meta = state.metaByReqId.get(p.requestId);
      if (meta) {
        state.metaByReqId.delete(p.requestId);
        emitEvent("response", {
          pageId: state.id,
          requestId: p.requestId,
          url: meta.url || "",
          status: meta.status ?? 0,
          statusText: meta.statusText || "",
          headers: meta.headers || {},
        });
      }
    } else if (method === "Network.loadingFailed") {
      if (p.requestId) {
        state.metaByReqId.delete(p.requestId);
      }
      emitEvent("requestfailed", {
        pageId: state.id,
        requestId: p.requestId || "",
        errorText: p.errorText || "net::ERR_FAILED",
      });
    } else if (method === "Page.frameNavigated") {
      if (p.frame && !p.frame.parentId && p.frame.url) {
        state.url = p.frame.url;
        emitEvent("navigated", {
          pageId: state.id,
          url: p.frame.url,
        });
      }
    } else if (method === "Fetch.requestPaused") {
      const fetchRequestId = p.requestId;
      if (!state.fetchEnabled || closing) {
        await state.page.cdp("Fetch.continueRequest", { requestId: fetchRequestId }).catch(() => {});
      } else {
        activeFetchIntercepts.set(fetchRequestId, { pageId: state.id, settled: false });
        emitEvent("route_paused", {
          pageId: state.id,
          fetchRequestId,
          networkId: p.networkId || null,
          url: p.request?.url || "",
          method: p.request?.method || "GET",
          postData: p.request?.postData ?? null,
          headers: p.request?.headers || {},
          resourceType: p.resourceType || "",
        });
      }
    }
  }
}

async function pumpPageEvents(state) {
  if (closing || state.closed || state.navigating || state.pumping) return;
  state.pumping = true;
  try {
    await drainAndEmitEvents(state);
  } finally {
    state.pumping = false;
  }
}

async function cleanupTaskSpace() {
  if (closing) return;
  closing = true;
  for (const state of pages.values()) {
    if (state.pumpTimer) clearInterval(state.pumpTimer);
    state.pumpTimer = null;
  }
  for (const [fetchRequestId, info] of activeFetchIntercepts.entries()) {
    if (!info.settled) {
      info.settled = true;
      const state = pages.get(info.pageId);
      if (state && !state.closed) {
        await state.page.cdp("Fetch.continueRequest", { requestId: fetchRequestId }).catch(() => {});
      }
    }
  }
  activeFetchIntercepts.clear();
  for (const state of pages.values()) {
    if (!state.closed && state.fetchEnabled) {
      await state.page.cdp("Fetch.disable", {}).catch(() => {});
      state.fetchEnabled = false;
    }
  }
  await Promise.race([
    task.finish({ keep: [] }).catch(() => {}),
    new Promise((r) => setTimeout(r, 8000)),
  ]);
}

function getPageState(pageId) {
  const st = pages.get(pageId);
  if (!st || st.closed) throw new Error(`Page ${pageId} is closed`);
  return st;
}

/* In-page Playwright-compatible locator resolver + DOM helper executed via page.evaluate. */
function inPageLocatorExec({ chain, op, arg }) {
  function splitTop(str, sepChar) {
    const out = [];
    let cur = "";
    let p = 0;
    let b = 0;
    let q = null;
    for (let i = 0; i < str.length; i++) {
      const ch = str[i];
      if (q) {
        cur += ch;
        if (ch === "\\" && i + 1 < str.length) {
          cur += str[++i];
        } else if (ch === q) {
          q = null;
        }
        continue;
      }
      if (ch === "'" || ch === '"') {
        q = ch;
        cur += ch;
      } else if (ch === "(") {
        p++;
        cur += ch;
      } else if (ch === ")") {
        if (p > 0) p--;
        cur += ch;
      } else if (ch === "[") {
        b++;
        cur += ch;
      } else if (ch === "]") {
        if (b > 0) b--;
        cur += ch;
      } else if (p === 0 && b === 0 && ch === sepChar) {
        out.push(cur.trim());
        cur = "";
      } else {
        cur += ch;
      }
    }
    if (cur.trim()) out.push(cur.trim());
    return out;
  }

  function splitEnginePipeline(sel) {
    const out = [];
    let cur = "";
    let p = 0;
    let b = 0;
    let q = null;
    for (let i = 0; i < sel.length; i++) {
      const ch = sel[i];
      if (q) {
        cur += ch;
        if (ch === "\\" && i + 1 < sel.length) cur += sel[++i];
        else if (ch === q) q = null;
        continue;
      }
      if (ch === "'" || ch === '"') {
        q = ch;
        cur += ch;
      } else if (ch === "(") {
        p++;
        cur += ch;
      } else if (ch === ")") {
        if (p > 0) p--;
        cur += ch;
      } else if (ch === "[") {
        b++;
        cur += ch;
      } else if (ch === "]") {
        if (b > 0) b--;
        cur += ch;
      } else if (p === 0 && b === 0 && sel.slice(i, i + 4) === " >> ") {
        out.push(cur.trim());
        cur = "";
        i += 3;
      } else {
        cur += ch;
      }
    }
    if (cur.trim()) out.push(cur.trim());
    return out;
    function strNext(s, idx) { return s[idx]; }
  }

  function unquote(s) {
    s = s.trim();
    if ((s.startsWith("'") && s.endsWith("'")) || (s.startsWith('"') && s.endsWith('"'))) {
      return s.slice(1, -1).replace(/\\(['"\\])/g, "$1");
    }
    return s;
  }

  function normText(el) {
    return (el.innerText !== undefined && el.innerText !== null ? el.innerText : el.textContent || "");
  }

  function isVisible(el) {
    if (!el || el.nodeType !== 1) return false;
    if (!el.isConnected) return false;
    const style = window.getComputedStyle(el);
    if (!style || style.display === "none" || style.visibility === "hidden") return false;
    if (el.hasAttribute("hidden")) return false;
    const rects = el.getClientRects();
    if (rects.length === 0) return false;
    for (const r of rects) {
      if (r.width > 0 && r.height > 0) return true;
    }
    return false;
  }

  function hasPlaywrightPseudo(sel) {
    return /:(?:has-text|text-is|text|visible)\b/.test(sel);
  }

  function parseCompound(compound) {
    let base = "";
    const preds = [];
    let i = 0;
    let q = null;
    let bracket = 0;
    while (i < compound.length) {
      const ch = compound[i];
      if (q) {
        base += ch;
        if (ch === "\\" && i + 1 < compound.length) base += compound[++i];
        else if (ch === q) q = null;
        i++;
        continue;
      }
      if (ch === "'" || ch === '"') {
        q = ch;
        base += ch;
        i++;
        continue;
      }
      if (ch === "[") {
        bracket++;
        base += ch;
        i++;
        continue;
      }
      if (ch === "]") {
        if (bracket > 0) bracket--;
        base += ch;
        i++;
        continue;
      }
      if (bracket === 0 && ch === ":") {
        const rest = compound.slice(i);
        const mVis = rest.match(/^:visible\b/);
        if (mVis) {
          preds.push({ kind: "visible" });
          i += mVis[0].length;
          continue;
        }
        const mFn = rest.match(/^:(has-text|text-is|text|has|not)\(/);
        if (mFn) {
          const name = mFn[1];
          let j = i + mFn[0].length;
          let depth = 1;
          let iq = null;
          while (j < compound.length && depth > 0) {
            const c2 = compound[j];
            if (iq) {
              if (c2 === "\\" && j + 1 < compound.length) j++;
              else if (c2 === iq) iq = null;
            } else if (c2 === "'" || c2 === '"') {
              iq = c2;
            } else if (c2 === "(") {
              depth++;
            } else if (c2 === ")") {
              depth--;
            }
            j++;
          }
          const inner = compound.slice(i + mFn[0].length, j - 1);
          if ((name === "has" || name === "not") && !hasPlaywrightPseudo(inner)) {
            base += compound.slice(i, j);
          } else {
            preds.push({ kind: name, arg: inner });
          }
          i = j;
          continue;
        }
      }
      base += ch;
      i++;
    }
    return { base: base.trim(), preds };
  }

  function tokenizeBranch(branch) {
    const tokens = [];
    let cur = "";
    let p = 0;
    let b = 0;
    let q = null;
    let pendingComb = null;
    const pushCompound = () => {
      if (cur.trim()) {
        tokens.push({ comb: pendingComb, ...parseCompound(cur.trim()) });
        cur = "";
        pendingComb = null;
      }
    };
    for (let i = 0; i < branch.length; i++) {
      const ch = branch[i];
      if (q) {
        cur += ch;
        if (ch === "\\" && i + 1 < branch.length) cur += branch[++i];
        else if (ch === q) q = null;
        continue;
      }
      if (ch === "'" || ch === '"') {
        q = ch;
        cur += ch;
      } else if (ch === "(") {
        p++;
        cur += ch;
      } else if (ch === ")") {
        if (p > 0) p--;
        cur += ch;
      } else if (ch === "[") {
        b++;
        cur += ch;
      } else if (ch === "]") {
        if (b > 0) b--;
        cur += ch;
      } else if (p === 0 && b === 0 && (ch === ">" || ch === "+" || ch === "~")) {
        pushCompound();
        pendingComb = ch;
      } else if (p === 0 && b === 0 && /\s/.test(ch)) {
        if (cur.trim()) {
          pushCompound();
          pendingComb = " ";
        }
      } else {
        if (pendingComb === null && tokens.length > 0 && !cur) pendingComb = " ";
        cur += ch;
      }
    }
    pushCompound();
    return tokens;
  }

  function matchesCompound(el, parsed, docRoot) {
    if (!el || el.nodeType !== 1) return false;
    if (parsed.base) {
      try {
        if (!el.matches(parsed.base)) return false;
      } catch {
        return false;
      }
    }
    for (const pred of parsed.preds) {
      if (pred.kind === "visible") {
        if (!isVisible(el)) return false;
      } else if (pred.kind === "has-text" || pred.kind === "text") {
        const want = unquote(pred.arg).toLowerCase();
        if (!normText(el).toLowerCase().includes(want)) return false;
      } else if (pred.kind === "text-is") {
        const want = unquote(pred.arg).trim();
        if (normText(el).trim() !== want) return false;
      } else if (pred.kind === "has") {
        if (queryCss(el, pred.arg).length === 0) return false;
      } else if (pred.kind === "not") {
        if (matchesComplex(el, pred.arg, docRoot)) return false;
      }
    }
    return true;
  }

  function matchesTokenSeq(el, tokens, idx, docRoot) {
    const tok = tokens[idx];
    if (!matchesCompound(el, tok, docRoot)) return false;
    if (idx === 0) {
      if (!docRoot || docRoot === document) return true;
      return docRoot.contains(el) && docRoot !== el;
    }
    const comb = tok.comb || " ";
    if (comb === ">") {
      return el.parentElement ? matchesTokenSeq(el.parentElement, tokens, idx - 1, docRoot) : false;
    }
    if (comb === " ") {
      let cur = el.parentElement;
      while (cur && (!docRoot || docRoot === document || (docRoot.contains(cur) && cur !== docRoot))) {
        if (matchesTokenSeq(cur, tokens, idx - 1, docRoot)) return true;
        cur = cur.parentElement;
      }
      return false;
    }
    if (comb === "+") {
      return el.previousElementSibling ? matchesTokenSeq(el.previousElementSibling, tokens, idx - 1, docRoot) : false;
    }
    if (comb === "~") {
      let cur = el.previousElementSibling;
      while (cur) {
        if (matchesTokenSeq(cur, tokens, idx - 1, docRoot)) return true;
        cur = cur.previousElementSibling;
      }
      return false;
    }
    return false;
  }

  function matchesComplex(el, sel, docRoot) {
    const branches = splitTop(sel, ",");
    for (const br of branches) {
      const tokens = tokenizeBranch(br);
      if (tokens.length > 0 && matchesTokenSeq(el, tokens, tokens.length - 1, docRoot)) {
        return true;
      }
    }
    return false;
  }

  function dedupDomOrder(list) {
    const uniq = Array.from(new Set(list));
    uniq.sort((a, b) => {
      if (a === b) return 0;
      const pos = a.compareDocumentPosition(b);
      if (pos & Node.DOCUMENT_POSITION_FOLLOWING) return -1;
      if (pos & Node.DOCUMENT_POSITION_PRECEDING) return 1;
      return 0;
    });
    return uniq;
  }

  function queryCssBranch(root, branch) {
    if (!hasPlaywrightPseudo(branch)) {
      try {
        return Array.from(root.querySelectorAll(branch));
      } catch {
        // Fall through to custom parser for non-standard selectors.
      }
    }
    const tokens = tokenizeBranch(branch);
    if (tokens.length === 0) return [];
    const last = tokens[tokens.length - 1];
    let rawLast = "*";
    if (last.base) rawLast = last.base;
    let cands;
    try {
      cands = Array.from(root.querySelectorAll(rawLast));
    } catch {
      cands = Array.from(root.querySelectorAll("*"));
    }
    const docRoot = root === document ? document : root;
    return cands.filter((el) => matchesTokenSeq(el, tokens, tokens.length - 1, docRoot));
  }

  function queryCss(root, selector) {
    const stages = splitEnginePipeline(selector);
    let current = [root];
    for (const stage of stages) {
      const next = [];
      for (const r of current) {
        if (stage.startsWith("xpath=")) {
          let xp = stage.slice(6);
          if (r !== document && xp.startsWith("//")) xp = "." + xp;
          const snap = (r.ownerDocument || document).evaluate(
            xp, r, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null
          );
          for (let k = 0; k < snap.snapshotLength; k++) {
            const item = snap.snapshotItem(k);
            if (item && item.nodeType === 1) next.push(item);
          }
        } else if (stage.startsWith("text=")) {
          const raw = stage.slice(5);
          const exact = (raw.startsWith('"') && raw.endsWith('"')) || (raw.startsWith("'") && raw.endsWith("'"));
          const needle = exact ? unquote(raw) : raw.toLowerCase();
          for (const el of r.querySelectorAll("*")) {
            const txt = normText(el).trim();
            if (exact ? txt === needle : txt.toLowerCase().includes(needle)) next.push(el);
          }
        } else if (stage.startsWith("nth=")) {
          const n = parseInt(stage.slice(4), 10);
          if (!Number.isNaN(n)) {
            const idx = n < 0 ? current.length + n : n;
            if (idx >= 0 && idx < current.length) next.push(current[idx]);
          }
          current = dedupDomOrder(next);
          break;
        } else {
          const cleanStage = stage.startsWith("css=") ? stage.slice(4) : stage;
          for (const br of splitTop(cleanStage, ",")) {
            next.push(...queryCssBranch(r, br));
          }
        }
      }
      if (!stage.startsWith("nth=")) current = dedupDomOrder(next);
    }
    return current;
  }

  function matchTextSpec(actual, spec) {
    if (spec && typeof spec === "object" && spec.regex !== undefined) {
      const re = new RegExp(spec.regex, spec.flags || "");
      return re.test(actual);
    }
    const needle = String(spec || "");
    if (spec && typeof spec === "object" && spec.exact) {
      return actual.trim() === String(spec.text || "").trim();
    }
    return actual.toLowerCase().includes(needle.toLowerCase());
  }

  function accessibleName(el) {
    const aria = el.getAttribute("aria-label");
    if (aria) return aria;
    const labelled = el.getAttribute("aria-labelledby");
    if (labelled) {
      const doc = el.ownerDocument || document;
      const parts = labelled.split(/\s+/).map((id) => doc.getElementById(id)?.textContent || "").filter(Boolean);
      if (parts.length) return parts.join(" ");
    }
    return normText(el) || el.getAttribute("title") || el.getAttribute("alt") || el.value || "";
  }

  function queryRole(root, role, nameSpec) {
    const tagMap = {
      button: "button, input[type='button'], input[type='submit'], input[type='reset']",
      link: "a[href]",
      textbox: "input:not([type='hidden']):not([type='checkbox']):not([type='radio']):not([type='button']):not([type='submit']), textarea, [contenteditable='true']",
      checkbox: "input[type='checkbox']",
      radio: "input[type='radio']",
    };
    const sel = tagMap[role] ? `[role='${role}'], ${tagMap[role]}` : `[role='${role}']`;
    let list = Array.from(root.querySelectorAll(sel));
    if (nameSpec !== undefined && nameSpec !== null) {
      list = list.filter((el) => matchTextSpec(accessibleName(el), nameSpec));
    }
    return list;
  }

  function resolveStep(roots, step) {
    if (step.kind === "or") {
      const a = resolveSteps(roots, step.a);
      if (a.length > 0) return a;
      return resolveSteps(roots, step.b);
    }
    if (step.kind === "nth") {
      const idx = step.index < 0 ? roots.length + step.index : step.index;
      return idx >= 0 && idx < roots.length ? [roots[idx]] : [];
    }
    if (step.kind === "filter") {
      return roots.filter((el) => {
        if (step.hasText !== undefined && step.hasText !== null) {
          if (!matchTextSpec(normText(el), step.hasText)) return false;
        }
        if (step.hasChain) {
          if (resolveSteps([el], step.hasChain).length === 0) return false;
        }
        return true;
      });
    }
    if (step.kind === "frame") {
      const frames = resolveSteps(roots, step.chain);
      const docs = [];
      for (const fr of frames) {
        try {
          if (fr.contentDocument) docs.push(fr.contentDocument);
        } catch {
          // Cross-origin iframe inaccessible.
        }
      }
      return docs;
    }
    const out = [];
    for (const r of roots) {
      if (step.kind === "locator") {
        out.push(...queryCss(r, step.selector));
      } else if (step.kind === "role") {
        out.push(...queryRole(r, step.role, step.name));
      } else if (step.kind === "text") {
        const els = Array.from(r.querySelectorAll("*")).filter((el) => {
          const own = normText(el);
          if (!matchTextSpec(own, step.text)) return false;
          // Prefer leaf-most matches unless exact parent holds combined text.
          for (const child of el.children) {
            if (matchTextSpec(normText(child), step.text)) return false;
          }
          return true;
        });
        out.push(...els);
      } else if (step.kind === "alt_text") {
        const els = Array.from(r.querySelectorAll("[alt]")).filter((el) =>
          matchTextSpec(el.getAttribute("alt") || "", step.text)
        );
        out.push(...els);
      }
    }
    return dedupDomOrder(out);
  }

  function resolveSteps(roots, steps) {
    let cur = roots;
    for (const s of steps) {
      cur = resolveStep(cur, s);
      if (cur.length === 0) return [];
    }
    return cur;
  }

  function isDisabled(el) {
    return Boolean(el.disabled) || el.getAttribute("aria-disabled") === "true";
  }

  const matched = resolveSteps([document], chain);
  if (op === "count") return { count: matched.length };
  if (op === "all_text_contents") return { texts: matched.map((el) => el.textContent || "") };
  if (op === "all_inner_texts") return { texts: matched.map((el) => el.innerText || "") };
  if (op === "state") {
    const el = matched[0];
    if (!el) return { attached: false, visible: false, enabled: false, checked: false };
    return {
      attached: true,
      visible: isVisible(el),
      enabled: !isDisabled(el),
      checked: Boolean(el.checked) || el.getAttribute("aria-checked") === "true",
    };
  }

  const el = matched[0];
  if (!el) return { missing: true, count: 0 };

  if (op === "inner_text") return { value: el.innerText || "" };
  if (op === "text_content") return { value: el.textContent };
  if (op === "input_value") return { value: el.value !== undefined ? String(el.value) : "" };
  if (op === "get_attribute") return { value: el.getAttribute(arg.name) };
  if (op === "bounding_box" || op === "rect") {
    const r = el.getBoundingClientRect();
    return {
      rect: { x: r.x, y: r.y, width: r.width, height: r.height },
      visible: isVisible(el),
      disabled: isDisabled(el),
    };
  }
  if (op === "scroll_and_rect") {
    el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    const r = el.getBoundingClientRect();
    return {
      rect: { x: r.x, y: r.y, width: r.width, height: r.height },
      visible: isVisible(el),
      disabled: isDisabled(el),
    };
  }
  if (op === "focus") {
    el.focus();
    return { ok: true };
  }
  if (op === "tag_for_files") {
    el.setAttribute("data-gflow-ego-file", arg.token);
    return { ok: true };
  }
  if (op === "untag_for_files") {
    el.removeAttribute("data-gflow-ego-file");
    return { ok: true };
  }
  if (op === "prepare_fill") {
    el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
    el.focus();
    const r = el.getBoundingClientRect();
    const rect = { x: r.x, y: r.y, width: r.width, height: r.height };
    if (el.isContentEditable) {
      const sel = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(el);
      sel.removeAllRanges();
      sel.addRange(range);
      return { contentEditable: true, rect };
    }
    if (typeof el.select === "function") el.select();
    return { contentEditable: false, rect };
  }
  if (op === "set_input_direct") {
    el.focus();
    if (el.isContentEditable) {
      el.textContent = arg.value;
      el.dispatchEvent(new InputEvent("input", { bubbles: true, data: arg.value, inputType: "insertText" }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    } else {
      const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const desc = Object.getOwnPropertyDescriptor(proto, "value");
      if (desc && desc.set) desc.set.call(el, arg.value);
      else el.value = arg.value;
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    }
    return { ok: true };
  }
  if (op === "evaluate") {
    const fn = eval("(" + arg.expression + ")");
    const res = typeof fn === "function"
      ? (arg.hasArg ? fn(el, arg.arg) : fn(el))
      : fn;
    return { result: res };
  }
  return { error: `Unknown locator op: ${op}` };
}

async function execLocatorOp(state, chain, op, arg = {}) {
  return await state.page.evaluate(inPageLocatorExec, { chain, op, arg });
}

async function waitForLocatorCondition(state, chain, mode, timeoutMs) {
  const deadline = Date.now() + (timeoutMs ?? 30000);
  while (true) {
    const st = await execLocatorOp(state, chain, "state");
    if (mode === "attached" && st.attached) return st;
    if (mode === "detached" && !st.attached) return st;
    if (mode === "visible" && st.visible) return st;
    if (mode === "hidden" && !st.visible) return st;
    if (mode === "enabled" && st.visible && st.enabled) return st;
    if (Date.now() >= deadline) {
      const err = new Error(`Timeout ${timeoutMs ?? 30000}ms waiting for selector (${mode})`);
      err.name = "TimeoutError";
      throw err;
    }
    await new Promise((r) => setTimeout(r, 80));
  }
}

async function stableScrollAndRect(state, chain, timeoutMs) {
  let info = await execLocatorOp(state, chain, "scroll_and_rect");
  if (info.missing) return info;
  let prev = info.rect;
  const deadline = Date.now() + Math.min(timeoutMs ?? 30000, 1500);
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 50));
    const cur = await execLocatorOp(state, chain, "rect");
    if (cur.missing) return cur;
    info = cur;
    const r = cur.rect;
    if (
      r.width > 0 &&
      r.height > 0 &&
      Math.abs(r.x - prev.x) < 0.5 &&
      Math.abs(r.y - prev.y) < 0.5 &&
      Math.abs(r.width - prev.width) < 0.5 &&
      Math.abs(r.height - prev.height) < 0.5
    ) {
      return cur;
    }
    prev = r;
  }
  return info;
}

async function handleRpc(op, params) {
  if (op === "init") {
    const p1 = task.page("p1");
    await initPageState("p1", p1);
    return { spaceId: task.spaceId, pageIds: ["p1"] };
  }

  if (op === "close") {
    await cleanupTaskSpace();
    return { closed: true };
  }

  if (op === "new_page") {
    const page = await task.newPage();
    const label = page.label || `p${++nextPageSeq}`;
    await initPageState(label, page);
    return { pageId: label };
  }

  if (op === "close_page") {
    const st = pages.get(params.pageId);
    if (st && !st.closed) {
      st.closed = true;
      if (st.pumpTimer) clearInterval(st.pumpTimer);
      st.pumpTimer = null;
      await st.page.close().catch(() => {});
    }
    return { ok: true };
  }

  if (op === "fetch_continue") {
    const info = activeFetchIntercepts.get(params.fetchRequestId);
    if (info && !info.settled) {
      info.settled = true;
      activeFetchIntercepts.delete(params.fetchRequestId);
      const st = pages.get(params.pageId || info.pageId);
      if (st && !st.closed) {
        const cdpParams = { requestId: params.fetchRequestId };
        if (params.postData !== undefined && params.postData !== null) {
          cdpParams.postData = Buffer.from(String(params.postData), "utf8").toString("base64");
        }
        if (params.headers) {
          cdpParams.headers = Object.entries(params.headers).map(([name, value]) => ({
            name,
            value: String(value),
          }));
        }
        await st.page.cdp("Fetch.continueRequest", cdpParams).catch(() => {});
      }
    }
    return { ok: true };
  }

  if (op === "fetch_fail") {
    const info = activeFetchIntercepts.get(params.fetchRequestId);
    if (info && !info.settled) {
      info.settled = true;
      activeFetchIntercepts.delete(params.fetchRequestId);
      const st = pages.get(params.pageId || info.pageId);
      if (st && !st.closed) {
        await st.page
          .cdp("Fetch.failRequest", {
            requestId: params.fetchRequestId,
            errorReason: params.errorReason || "Aborted",
          })
          .catch(() => {});
      }
    }
    return { ok: true };
  }

  const state = getPageState(params.pageId);
  const page = state.page;

  switch (op) {
    case "goto": {
      state.navigating = true;
      try {
        const opts = { timeout: params.timeout ?? 30000 };
        if (params.waitUntil) opts.waitUntil = params.waitUntil;
        if (params.referer) opts.referer = params.referer;
        await page.goto(params.url, opts);
        state.url = await page.url().catch(() => params.url);
      } finally {
        state.navigating = false;
      }
      await pumpPageEvents(state);
      return { url: state.url };
    }
    case "reload": {
      state.navigating = true;
      try {
        const opts = { timeout: params.timeout ?? 30000 };
        if (params.waitUntil) opts.waitUntil = params.waitUntil;
        await page.reload(opts);
        state.url = await page.url().catch(() => state.url);
      } finally {
        state.navigating = false;
      }
      await pumpPageEvents(state);
      return { url: state.url };
    }
    case "url": {
      const live = await page.url().catch(() => state.url);
      state.url = live;
      return { url: live };
    }
    case "title": {
      return { title: await page.title() };
    }
    case "content": {
      const html = await page.evaluate("document.documentElement ? document.documentElement.outerHTML : ''");
      return { content: html };
    }
    case "bring_to_front": {
      await page.cdp("Page.bringToFront", {}).catch(() => {});
      return { ok: true };
    }
    case "evaluate": {
      const wrapped = wrapEvaluateExpr(params.expression, Boolean(params.hasArg), params.arg);
      return { result: await page.evaluate(wrapped) };
    }
    case "eval_on_selector_all": {
      const wrapped = `(() => {
        const __els = Array.from(document.querySelectorAll(${JSON.stringify(params.selector)}));
        const __fn = (${params.expression});
        return typeof __fn === "function"
          ? (${params.hasArg ? `__fn(__els, ${JSON.stringify(params.arg)})` : `__fn(__els)`})
          : __fn;
      })()`;
      return { result: await page.evaluate(wrapped) };
    }
    case "wait_for_load_state": {
      const opts = { timeout: params.timeout ?? 30000 };
      await page.waitForLoadState(params.state || "load", opts);
      return { ok: true };
    }
    case "wait_for_function": {
      const deadline = Date.now() + (params.timeout ?? 30000);
      const wrapped = wrapEvaluateExpr(params.expression, Boolean(params.hasArg), params.arg);
      while (true) {
        const val = await page.evaluate(wrapped).catch(() => null);
        if (val) return { ok: true };
        if (Date.now() >= deadline) {
          const err = new Error(`Timeout ${params.timeout ?? 30000}ms waiting for function`);
          err.name = "TimeoutError";
          throw err;
        }
        await new Promise((r) => setTimeout(r, params.polling ?? 100));
      }
    }
    case "screenshot": {
      const opts = {};
      if (params.path) opts.path = params.path;
      if (params.fullPage) opts.fullPage = true;
      const saved = await page.screenshot(opts);
      return { path: saved };
    }
    case "add_init_script": {
      await page.cdp("Page.addScriptToEvaluateOnNewDocument", { source: params.source });
      return { ok: true };
    }
    case "get_response_body": {
      for (let attempt = 0; attempt < 6; attempt++) {
        try {
          const res = await page.cdp("Network.getResponseBody", { requestId: params.requestId });
          return { body: res.body || "", base64Encoded: Boolean(res.base64Encoded) };
        } catch (err) {
          if (attempt === 5) throw err;
          await new Promise((r) => setTimeout(r, 80));
        }
      }
      return { body: "", base64Encoded: false };
    }
    case "set_fetch_interception": {
      state.fetchEnabled = Boolean(params.enabled);
      if (state.fetchEnabled) {
        const patterns = params.patterns?.length
          ? params.patterns
          : [
              { urlPattern: "*", resourceType: "XHR" },
              { urlPattern: "*", resourceType: "Fetch" },
            ];
        await page.cdp("Fetch.enable", { patterns });
      } else {
        await page.cdp("Fetch.disable", {}).catch(() => {});
      }
      return { ok: true };
    }
    case "keyboard": {
      const kind = params.action;
      if (kind === "press") await page.keyboard.press(params.key, params.delay ? { delay: params.delay } : undefined);
      else if (kind === "type") await page.keyboard.type(params.text, params.delay ? { delay: params.delay } : undefined);
      else if (kind === "insert_text") await page.keyboard.insertText(params.text);
      else if (kind === "down") await page.keyboard.down(params.key);
      else if (kind === "up") await page.keyboard.up(params.key);
      return { ok: true };
    }
    case "mouse": {
      const kind = params.action;
      if (kind === "click") await page.mouse.click(params.x, params.y, params.options || {});
      else if (kind === "move") await page.mouse.move(params.x, params.y, params.options || {});
      else if (kind === "wheel") await page.mouse.wheel(params.deltaX, params.deltaY, params.options || {});
      return { ok: true };
    }
    case "locator_query": {
      return await execLocatorOp(state, params.chain, params.query, params.arg || {});
    }
    case "locator_wait_for": {
      return await waitForLocatorCondition(state, params.chain, params.state || "visible", params.timeout ?? 30000);
    }
    case "locator_click": {
      const timeout = params.timeout ?? 30000;
      await waitForLocatorCondition(state, params.chain, params.force ? "attached" : "enabled", timeout);
      const info = params.force
        ? await execLocatorOp(state, params.chain, "scroll_and_rect")
        : await stableScrollAndRect(state, params.chain, timeout);
      if (info.missing) throw new Error("Locator matched no elements");
      const r = info.rect;
      const cx = r.x + r.width / 2;
      const cy = r.y + r.height / 2;
      await page.mouse.click(cx, cy, { button: params.button || "left", clickCount: params.clickCount || 1 });
      await pumpPageEvents(state);
      return { ok: true };
    }
    case "locator_hover": {
      const timeout = params.timeout ?? 30000;
      await waitForLocatorCondition(state, params.chain, "visible", timeout);
      const info = await execLocatorOp(state, params.chain, "scroll_and_rect");
      if (info.missing) throw new Error("Locator matched no elements");
      const r = info.rect;
      await page.mouse.move(r.x + r.width / 2, r.y + r.height / 2);
      return { ok: true };
    }
    case "locator_fill": {
      const timeout = params.timeout ?? 30000;
      await waitForLocatorCondition(state, params.chain, "visible", timeout);
      const prep = await execLocatorOp(state, params.chain, "prepare_fill");
      if (prep.missing) throw new Error("Locator matched no elements");
      const val = String(params.value ?? "");
      if (prep.contentEditable) {
        await page.keyboard.press("Backspace");
        if (val) await page.keyboard.insertText(val);
      } else {
        if (prep.rect && prep.rect.width > 0 && prep.rect.height > 0) {
          await page.mouse.click(prep.rect.x + prep.rect.width / 2, prep.rect.y + prep.rect.height / 2);
        }
        await execLocatorOp(state, params.chain, "prepare_fill");
        await page.keyboard.press("Backspace");
        if (val) await page.keyboard.insertText(val);
        const cur = await execLocatorOp(state, params.chain, "input_value");
        if (cur.value !== val) {
          await execLocatorOp(state, params.chain, "set_input_direct", { value: val });
        }
      }
      return { ok: true };
    }
    case "locator_type": {
      const timeout = params.timeout ?? 30000;
      await waitForLocatorCondition(state, params.chain, "visible", timeout);
      await execLocatorOp(state, params.chain, "focus");
      await page.keyboard.type(String(params.text ?? ""), params.delay ? { delay: params.delay } : undefined);
      return { ok: true };
    }
    case "locator_press": {
      const timeout = params.timeout ?? 30000;
      await waitForLocatorCondition(state, params.chain, "visible", timeout);
      await execLocatorOp(state, params.chain, "focus");
      await page.keyboard.press(params.key);
      await pumpPageEvents(state);
      return { ok: true };
    }
    case "locator_check": {
      const st = await waitForLocatorCondition(state, params.chain, "enabled", params.timeout ?? 30000);
      if (!st.checked) {
        const info = await execLocatorOp(state, params.chain, "scroll_and_rect");
        await page.mouse.click(info.rect.x + info.rect.width / 2, info.rect.y + info.rect.height / 2);
      }
      return { ok: true };
    }
    case "locator_set_input_files": {
      await waitForLocatorCondition(state, params.chain, "attached", params.timeout ?? 30000);
      const token = `ego-file-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
      await execLocatorOp(state, params.chain, "tag_for_files", { token });
      try {
        await page.setInputFiles(`[data-gflow-ego-file="${token}"]`, params.files);
      } finally {
        await execLocatorOp(state, params.chain, "untag_for_files", {}).catch(() => {});
      }
      return { ok: true };
    }
    case "click_with_file_chooser": {
      const timeout = params.timeout ?? 15000;
      await waitForLocatorCondition(state, params.chain, "enabled", timeout);
      const info = await execLocatorOp(state, params.chain, "scroll_and_rect");
      if (info.missing) throw new Error("Locator matched no elements");
      const chooserPromise = page.waitForFileChooser({ timeout });
      await page.mouse.click(info.rect.x + info.rect.width / 2, info.rect.y + info.rect.height / 2);
      const chooser = await chooserPromise;
      const cid = `fc-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
      state.choosers = state.choosers || new Map();
      state.choosers.set(cid, chooser);
      return { chooserId: cid };
    }
    case "file_chooser_set_files": {
      const chooser = state.choosers?.get(params.chooserId);
      if (!chooser) throw new Error(`FileChooser ${params.chooserId} not found`);
      state.choosers.delete(params.chooserId);
      await chooser.setFiles(params.files);
      return { ok: true };
    }
    case "request_fetch": {
      const targetUrl = String(params.url);
      const method = String(params.method || "GET").toUpperCase();
      const timeout = params.timeout ?? 30000;
      const maxRedirects = params.maxRedirects;
      let sameOrigin = false;
      try {
        const pageOrigin = new URL(state.url || "https://flow.google.com/").origin;
        const parsed = new URL(targetUrl, pageOrigin);
        sameOrigin = parsed.origin === pageOrigin;
      } catch {
        sameOrigin = targetUrl.startsWith("/");
      }
      if (sameOrigin && method !== "GET") {
        const res = await page.fetch(targetUrl, {
          method,
          headers: params.headers || {},
          body: params.body ?? undefined,
          timeout,
        });
        const hdrs = {};
        if (res.headers && typeof res.headers === "object") {
          for (const [k, v] of Object.entries(res.headers)) hdrs[String(k).toLowerCase()] = String(v);
        }
        return {
          status: res.status,
          statusText: res.statusText || "",
          url: res.url || targetUrl,
          headers: hdrs,
          bodyBase64: Buffer.from(String(res.body ?? ""), "utf8").toString("base64"),
        };
      }
      if (sameOrigin && method === "GET" && (maxRedirects === undefined || maxRedirects > 0)) {
        const tmpFile = `${params.tmpDir}/fetch-${Date.now()}-${Math.random().toString(16).slice(2, 8)}.bin`;
        const res = await page.fetch(targetUrl, {
          method: "GET",
          headers: params.headers || {},
          timeout,
          saveAs: tmpFile,
        });
        let raw = Buffer.alloc(0);
        try {
          raw = await fs.readFile(tmpFile);
        } finally {
          await fs.unlink(tmpFile).catch(() => {});
        }
        const hdrs = {};
        if (res.headers && typeof res.headers === "object") {
          for (const [k, v] of Object.entries(res.headers)) hdrs[String(k).toLowerCase()] = String(v);
        }
        return {
          status: res.status,
          statusText: res.statusText || "",
          url: res.url || targetUrl,
          headers: hdrs,
          bodyBase64: raw.toString("base64"),
        };
      }
      const ctrl = new AbortController();
      const t = setTimeout(() => ctrl.abort(), timeout);
      try {
        const res = await fetch(targetUrl, {
          method,
          headers: params.headers || {},
          body: params.body ?? undefined,
          redirect: maxRedirects === 0 ? "manual" : "follow",
          signal: ctrl.signal,
        });
        const ab = await res.arrayBuffer();
        const hdrs = {};
        res.headers.forEach((v, k) => { hdrs[k.toLowerCase()] = v; });
        return {
          status: res.status,
          statusText: res.statusText || "",
          url: res.url || targetUrl,
          headers: hdrs,
          bodyBase64: Buffer.from(ab).toString("base64"),
        };
      } finally {
        clearTimeout(t);
      }
    }
    default:
      throw new Error(`Unknown bridge op: ${op}`);
  }
}

await new Promise((resolve) => {
  const sock = net.createConnection(__BRIDGE_SOCK);
  sockRef = sock;
  sock.on("error", () => {
    void cleanupTaskSpace().finally(resolve);
  });
  sock.on("close", () => {
    void cleanupTaskSpace().finally(resolve);
  });
  const rl = rlMod.createInterface({ input: sock });
  rl.on("line", (line) => {
    if (!line.trim()) return;
    let msg;
    try {
      msg = JSON.parse(line);
    } catch {
      return;
    }
    const { id, op, params } = msg;
    void (async () => {
      try {
        const result = await handleRpc(op, params || {});
        sendJson({ id, ok: true, result });
        if (op === "close") {
          sock.end();
          resolve();
        }
      } catch (err) {
        const info = serializeError(err);
        sendJson({ id, ok: false, ...info });
      }
    })();
  });
});
