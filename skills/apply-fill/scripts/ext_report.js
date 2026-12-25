() => {
  // apply-fill: read-only look for AutoInternship's Fill button and its report. Use: pass this whole
  // file as evaluate_script's `function`, on a tab whose URL you just confirmed. It never clicks
  // (the button ignores script clicks anyway: click it with the MCP `click` tool) or writes.
  // Returns {url, button: "ready" | "filling" | null, report, open_frame?}.
  // The extension's bridge.js puts the button in the frame's <body> and the report's text in the open
  // shadow root of #autointernship-report-text. Walks same-origin iframes.
  // The helper between pure:start and pure:end uses no DOM; tests/test_ext_report.py runs it in node.

  // pure:start
  function parseReport(text) {
    const lines = String(text || "").split("\n");
    const head = /^AutoInternship report: filled (\d+), left (\d+)/.exec(lines[0]);
    if (!head) {
      if (/still filling/.test(lines[0])) return null;
      return lines[0] ? { error: lines[0].slice(0, 300) } : null;
    }
    const saved = /Profile: (\d+) saved answers/.exec(lines[0]);
    const r = { filled: Number(head[1]), left: [], check: [], already: [], tidied: [], saved_answers: saved ? Number(saved[1]) : null };
    let list = null;
    for (const line of lines.slice(1)) {
      if (line.startsWith("- ")) { if (list) list.push(line.slice(2)); }
      else if (line.startsWith("Left for")) list = r.left;
      else if (line.startsWith("Check:")) list = r.check;
      else if (line.startsWith("Tidied")) list = r.tidied;
      else if (line.startsWith("Already filled: ")) r.already = line.slice(16).split(" · ");
    }
    return r;
  }
  // pure:end

  // Application hosts the extension runs on (its manifest.json). A frame from one of these that this
  // page cannot read holds a form with its own button, out of reach until opened on its own page.
  const ATS = /(^|\.)(greenhouse\.io|lever\.co|ashbyhq\.com|myworkday(jobs|site)?\.com|smartrecruiters\.com|workable\.com|icims\.com|jobvite\.com|bamboohr\.com|oraclecloud\.com|successfactors\.(com|eu)|sapsf\.(com|eu)|ns2cloud\.com|applytojob\.com|paylocity\.com|dayforcehcm\.com|taleo\.net|dover\.(com|io)|eightfold\.ai|rippling\.com|avature\.net|paycomonline\.net)$/;

  const out = { url: location.href, button: null, report: null };
  const openFrames = [];
  const walk = (doc) => {
    const button = doc.querySelector("#autointernship-fill-button");
    if (button) {
      const panel = doc.querySelector("#autointernship-report");
      const text = doc.querySelector("#autointernship-report-text");
      const shown = panel && panel.style.display !== "none" && text && text.shadowRoot;
      const report = shown ? parseReport(text.shadowRoot.textContent) : null;
      if (!out.button || report || button.disabled) {
        out.button = button.disabled ? "filling" : "ready";
        out.report = report;
      }
    }
    // iCIMS: the extension's own link to a framed form.
    const link = doc.querySelector("#autointernship-open-frame");
    if (link) openFrames.push(link.href);
    for (const frame of doc.querySelectorAll("iframe, frame")) {
      let inner = null;
      try { inner = frame.contentDocument; } catch (e) { /* cross-origin */ }
      if (inner && inner.documentElement) walk(inner);
      else if (frame.src && frame.offsetHeight > 100) {
        try { if (ATS.test(new URL(frame.src).hostname)) openFrames.push(frame.src); } catch (e) { /* not a URL */ }
      }
    }
  };
  walk(document);
  if (openFrames.length) out.open_frame = [...new Set(openFrames)];
  return out;
}
