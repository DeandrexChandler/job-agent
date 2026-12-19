() => {
  // apply-fill: one compact, read-only audit of the form in this tab, in place of field-by-field
  // snapshots. Use: pass this whole file as evaluate_script's `function`, on a tab whose URL you
  // just confirmed. It never clicks, focuses, scrolls or writes: it only reads the DOM.
  // Returns {url, title, fields, radio_groups, files, errors, final_controls, confirmation_hint}.
  // Walks open shadow roots and same-origin iframes. Hidden inputs are skipped; lists are capped.
  // The helpers between pure:start and pure:end use no DOM; tests/test_form_audit.py runs them in node.
  const MAX_FIELDS = 150;

  // pure:start
  function clean(s) {
    return String(s == null ? "" : s).replace(/\s+/g, " ").trim();
  }
  function truncate(s, n = 80) {
    const t = clean(s);
    return t.length > n ? t.slice(0, n - 3) + "..." : t;
  }
  const FINAL_RE = /\b(submit|apply|send|finish|next|continue|review)\b/i;
  function isFinalLabel(label) {
    const t = clean(label);
    return t.length > 0 && t.length <= 60 && FINAL_RE.test(t);
  }
  // A hint only: EEO and survey pages also say "thank you", so the URL must change too (apply-fill rule 6).
  const DONE_URL_RE = /(thank|confirm|submitted|success|application[-_]?received|\/complete(d)?\b|\/done\b)/i;
  const DONE_TEXT_RE = new RegExp(
    "thank you for (applying|your application|submitting)|thanks for applying|" +
      "(application|submission) (has been |was )?(received|submitted|complete)|" +
      "(we've|we have) received your application|successfully (submitted|applied)|you('ve| have) (successfully )?applied",
    "i"
  );
  function looksLikeConfirmation(text, url) {
    const path = String(url || "").split("?")[0];
    return DONE_URL_RE.test(path) || DONE_TEXT_RE.test(clean(text).slice(0, 5000));
  }
  const ERROR_MSG_RE = /\b(is required|are required|required field|please (enter|select|complete|fill|provide|choose|upload|attach)|must (agree|accept|be|select)|needs corrections|is invalid|not valid)\b/i;
  function looksLikeError(text) {
    const t = clean(text);
    return t.length > 0 && t.length <= 200 && ERROR_MSG_RE.test(t);
  }
  function isRequiredLabel(label) {
    const t = clean(label);
    if (/\boptional\b/i.test(t)) return false;
    return /\*|\(required\)|\brequired\b/i.test(t);
  }
  const FILE_NAME_RE = /[\w\-.()]+(?: [\w\-.()]+)*\.(pdf|docx?|rtf|odt|txt|pages)\b/gi;
  function fileNames(text) {
    return [...new Set((clean(text).match(FILE_NAME_RE) || []).map((s) => s.trim()))].slice(0, 5);
  }
  // pure:end

  // ---- DOM helpers (read only)
  const roots = [];
  const addRoot = (r) => {
    if (roots.length > 300) return;
    roots.push(r);
    for (const el of r.querySelectorAll("*")) {
      if (el.shadowRoot) addRoot(el.shadowRoot);
      if (el.tagName === "IFRAME" || el.tagName === "FRAME") {
        try {
          const d = el.contentDocument;
          if (d && d.documentElement) addRoot(d);
        } catch (e) {
          // cross-origin frame: not readable, skip it
        }
      }
    }
  };
  addRoot(document);
  const qsa = (sel) => roots.flatMap((r) => [...r.querySelectorAll(sel)]);

  const styleOf = (el) => (el.ownerDocument.defaultView || window).getComputedStyle(el);
  const visible = (el) => {
    if (!el || !el.getClientRects || el.getClientRects().length === 0) return false;
    const s = styleOf(el);
    return s.visibility !== "hidden" && s.visibility !== "collapse";
  };
  const SKIP_TEXT = new Set(["SELECT", "OPTION", "TEXTAREA", "SCRIPT", "STYLE", "NOSCRIPT", "SVG"]);
  const textOf = (node) => {
    if (!node) return "";
    let out = "";
    for (const c of node.childNodes) {
      if (c.nodeType === 3) out += c.nodeValue + " ";
      else if (c.nodeType === 1 && !SKIP_TEXT.has(c.tagName.toUpperCase()) && styleOf(c).display !== "none") out += textOf(c) + " ";
    }
    return clean(out);
  };
  const byIds = (el, ids) => {
    const root = el.getRootNode();
    return clean(
      String(ids || "")
        .split(/\s+/)
        .map((id) => (id && root.getElementById ? textOf(root.getElementById(id)) : ""))
        .join(" ")
    );
  };
  const LABELISH = "label, legend, h1, h2, h3, h4, h5, h6, [class*='label' i], [class*='question' i], [class*='title' i]";
  const labelText = (cand) => (cand.querySelector("input, select, textarea") ? "" : textOf(cand));
  // The closest label-like element before `el`, looking up to `levels` ancestors out.
  const nearbyLabel = (el, levels = 4) => {
    let p = el.parentElement;
    for (let i = 0; p && i < levels; i++, p = p.parentElement) {
      const before = [...p.querySelectorAll(LABELISH)].filter(
        (c) => !c.contains(el) && el.compareDocumentPosition(c) & Node.DOCUMENT_POSITION_PRECEDING
      );
      for (const cand of before.reverse()) {
        const t = labelText(cand);
        if (t) return t;
      }
    }
    return "";
  };
  const labelOf = (el) => {
    let t = byIds(el, el.getAttribute("aria-labelledby"));
    if (!t) t = clean(el.getAttribute("aria-label"));
    if (!t && el.labels && el.labels.length) t = textOf(el.labels[0]);
    if (!t && el.id) {
      const root = el.getRootNode();
      const lab = root.querySelector && root.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lab) t = textOf(lab);
    }
    if (!t) {
      const wrap = el.closest("label");
      if (wrap) t = textOf(wrap);
    }
    if (!t) {
      const fs = el.closest("fieldset");
      const lg = fs && fs.querySelector("legend");
      if (lg) t = textOf(lg);
    }
    if (!t) t = nearbyLabel(el);
    if (!t) t = clean(el.getAttribute("placeholder") || el.getAttribute("title") || el.name || el.id);
    return t;
  };
  // aria-label on a react-select input often drops the "*", so the <label for> is checked too.
  const isRequired = (el, label) =>
    !!el.required || el.getAttribute("aria-required") === "true" || isRequiredLabel(label) ||
    !!(el.labels && [...el.labels].some((l) => isRequiredLabel(textOf(l))));
  // react-select and similar: the chosen option is shown as text next to an empty input.
  const shownChoice = (el) => {
    let p = el.parentElement;
    for (let i = 0; p && i < 4; i++, p = p.parentElement) {
      const vals = [...p.querySelectorAll(
        "[class*='single-value' i], [class*='singleValue' i], [class*='multi-value__label' i], [class*='chip' i], [data-automation-id='selectedItem']"
      )].map(textOf).filter(Boolean);
      if (vals.length) return [...new Set(vals)].slice(0, 10).map((v) => truncate(v, 80));
      const h = p.querySelector("input[type=hidden]");
      if (h && p.matches("[class*='select' i], [class*='container' i]")) return h.value ? [truncate(h.value, 80)] : [];
    }
    return [];
  };

  // ---- fields
  const SKIP_TYPES = new Set(["hidden", "submit", "button", "reset", "image", "file", "radio"]);
  const fields = [];
  let fieldCount = 0;
  const seen = new Set();
  for (const el of qsa(
    "input, select, textarea, [role=combobox], [role=textbox], [contenteditable=''], [contenteditable='true'], [role=checkbox], button[aria-haspopup=listbox]"
  )) {
    if (seen.has(el)) continue;
    seen.add(el);
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute("type") || "").toLowerCase();
    if (tag === "input" && SKIP_TYPES.has(type)) continue;
    if (el.closest("[role=listbox], [role=menu]") || el.disabled) continue;
    const isCheck = type === "checkbox" || el.getAttribute("role") === "checkbox";
    // Custom checkboxes hide the real input and show a label instead.
    if (!visible(el) && !(isCheck && el.labels && [...el.labels].some(visible))) continue;
    fieldCount++;
    if (fields.length >= MAX_FIELDS) continue;
    const label = labelOf(el);
    const f = { label: truncate(label, 120), type: "", name: truncate(el.name || el.id || "", 60), required: isRequired(el, label), empty: true };
    if (isCheck) {
      f.type = "checkbox";
      f.checked = tag === "input" ? el.checked : el.getAttribute("aria-checked") === "true";
      f.empty = !f.checked;
    } else if (tag === "select") {
      f.type = el.multiple ? "select-multiple" : "select";
      const sel = [...el.selectedOptions].filter((o) => o.value !== "" || (o.index > 0 && clean(o.text)));
      f.options_selected = sel.map((o) => truncate(o.text, 80));
      f.empty = sel.length === 0;
    } else if (el.getAttribute("role") === "combobox" || tag === "button") {
      f.type = "combobox";
      const own = tag === "input" ? el.value : textOf(el);
      f.options_selected = shownChoice(el);
      if (!f.options_selected.length && tag !== "input" && own && !/^(select|choose)\b/i.test(own)) f.options_selected = [truncate(own, 80)];
      f.empty = f.options_selected.length === 0;
      if (tag === "input" && clean(own)) f.value = truncate(own, 80);
    } else if (tag === "input" || tag === "textarea") {
      f.type = tag === "textarea" ? "textarea" : type || "text";
      f.empty = !clean(el.value);
      f.value = type === "password" ? (el.value ? "set" : "empty") : truncate(el.value, 80);
      if (tag === "textarea" || el.maxLength > 0) f.length = el.value.length;
    } else {
      f.type = "richtext";
      const t = textOf(el);
      f.empty = !t;
      f.value = truncate(t, 80);
      f.length = t.length;
    }
    fields.push(f);
  }

  // ---- radio groups (native by name, ARIA by radiogroup)
  // Native radios group by (form or root, name); ARIA radios by their radiogroup.
  const byOwner = new Map();
  for (const el of qsa("input[type=radio], [role=radio]")) {
    if (!visible(el) && !(el.labels && [...el.labels].some(visible))) continue;
    const named = el.tagName === "INPUT" && el.name;
    const owner = named ? el.form || el.getRootNode() : el.closest("[role=radiogroup]") || el.parentElement;
    if (!byOwner.has(owner)) byOwner.set(owner, new Map());
    const inner = byOwner.get(owner);
    const name = named ? el.name : "";
    if (!inner.has(name)) inner.set(name, []);
    inner.get(name).push(el);
  }
  const radio_groups = [];
  for (const radios of [...byOwner.values()].flatMap((m) => [...m.values()])) {
    if (radios.length > 50 || radio_groups.length >= 60) continue;
    const first = radios[0];
    const rg = first.closest("[role=radiogroup]");
    const fs = first.closest("fieldset");
    let label = rg ? byIds(rg, rg.getAttribute("aria-labelledby")) || clean(rg.getAttribute("aria-label")) : "";
    if (!label && fs && fs.querySelector("legend")) label = textOf(fs.querySelector("legend"));
    if (!label) {
      let box = first.parentElement;
      while (box && !radios.every((r) => box.contains(r))) box = box.parentElement;
      if (box && radios.length === 1) box = box.parentElement;
      if (box) label = [...box.querySelectorAll(LABELISH)].map(labelText).find(Boolean) || nearbyLabel(box, 3);
    }
    const on = radios.find((r) => (r.tagName === "INPUT" ? r.checked : r.getAttribute("aria-checked") === "true"));
    const optionText = (r) =>
      r.tagName !== "INPUT" ? clean(r.getAttribute("aria-label")) || textOf(r)
        : (r.labels && r.labels.length ? textOf(r.labels[0]) : "") || clean(r.getAttribute("aria-label")) || r.value;
    radio_groups.push({
      name: truncate(first.name || "", 60),
      label: truncate(label, 120),
      required: radios.some((r) => r.required || r.getAttribute("aria-required") === "true") ||
        !!(rg && rg.getAttribute("aria-required") === "true") || isRequiredLabel(label),
      chosen: on ? truncate(optionText(on), 80) : null,
    });
  }

  // ---- files: inputs (often hidden) and the file names shown near them
  const files = [];
  for (const el of qsa("input[type=file]")) {
    if (files.length >= 10) break;
    let names = [...(el.files || [])].map((x) => x.name);
    let p = el.parentElement;
    for (let i = 0; p && i < 5 && !names.length; i++, p = p.parentElement) {
      const t = p.innerText || "";
      if (t.length < 3000) names = fileNames(t);
    }
    files.push({ label: truncate(labelOf(el), 80), shown_names: names.slice(0, 5) });
  }
  const pageNames = fileNames(
    qsa("[class*='file-name' i], [class*='filename' i], [class*='attachment' i], [data-automation-id*='file' i]")
      .filter(visible).map(textOf).join(" ")
  ).filter((n) => !files.some((f) => f.shown_names.includes(n)));
  if (pageNames.length) files.push({ label: "(shown on page)", shown_names: pageNames });

  // ---- errors
  const errors = [];
  const addError = (t) => {
    t = truncate(t, 120);
    if (t && errors.length < 30 && !errors.some((e) => e.includes(t) || t.includes(e))) errors.push(t);
  };
  for (const el of qsa("[aria-invalid='true']")) {
    if (!visible(el)) continue;
    const msg = byIds(el, el.getAttribute("aria-errormessage") || el.getAttribute("aria-describedby"));
    addError(truncate(labelOf(el), 60) + ": " + (msg || "invalid"));
  }
  for (const el of qsa("[role=alert], [aria-live=assertive], .error, .errors, [class*='error' i], [class*='invalid' i], [id*='error' i]")) {
    if (el.closest("[role=listbox]") || !visible(el)) continue;
    const t = textOf(el);
    if (t && t.length <= 300) addError(t);
  }
  for (const el of qsa("span, div, p, small, li, strong")) {
    if (el.childElementCount > 1 || errors.length >= 30) continue;
    const t = textOf(el);
    if (looksLikeError(t) && !el.closest("label") && visible(el)) addError(t);
  }

  // ---- final controls
  const final_controls = [];
  for (const el of qsa("button, input[type=submit], input[type=button], [role=button], a[role=button]")) {
    if (!visible(el) || final_controls.length >= 10) continue;
    const t = clean(textOf(el) || el.value || el.getAttribute("aria-label"));
    const label = truncate(el.disabled || el.getAttribute("aria-disabled") === "true" ? t + " (disabled)" : t, 60);
    if (isFinalLabel(t) && !final_controls.includes(label)) final_controls.push(label);
  }

  const out = {
    url: location.href,
    title: truncate(document.title, 120),
    fields,
    radio_groups,
    files,
    errors,
    final_controls,
    confirmation_hint: looksLikeConfirmation(document.body ? document.body.innerText : "", location.href),
  };
  if (fieldCount > fields.length) out.fields_cut = fieldCount - fields.length;
  return out;
}
