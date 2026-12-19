async () => {
  // job-scan: read publishTime, originalUrl and the match score for many JobRight cards in one
  // evaluate_script call, so the 30 KB __NEXT_DATA__ blocks never enter the conversation.
  // Use: pass this whole file as evaluate_script's `function`, run in the JobRight feed tab, after
  // replacing the /*IDS*/ placeholder below with a JSON list of job ids, e.g. ["68f0...", "68f1..."].
  // Fetches /jobs/info/<id> one at a time, 1 to 2 seconds apart, same session. At most 60 ids per call.
  // Returns [{id, publishTime, originalUrl, match_score, match_label, error}] and nothing else.
  // parseNextData mirrors jobright_meta.py next_data(); tests/test_jobright_meta.py checks they agree.
  const ids = [/*IDS*/].flat();
  const MAX = 60;

  // parse:start
  function parseNextData(html) {
    const out = { publish_time: "", original_url: "", match_score: null, match_label: "" };
    const m = /<script[^>]*id=["']__NEXT_DATA__["'][^>]*>([\s\S]*?)<\/script>/.exec(html || "");
    const raw = m ? m[1] : (html || "").trim();
    if (!raw.startsWith("{")) return out;
    // Same as _find_key: first scalar value under `key`, depth first, in key order.
    // ponytail: JS lists integer-like keys first, Python keeps file order; JobRight keys are not numeric.
    const findKey = (obj, key) => {
      if (obj && typeof obj === "object") {
        if (!Array.isArray(obj) && key in obj && ["string", "number", "boolean"].includes(typeof obj[key])) return obj[key];
        for (const v of Object.values(obj)) {
          const got = findKey(v, key);
          if (got !== undefined) return got;
        }
      }
      return undefined;
    };
    // Python's round(x, 1): exact ties (x.25, x.75) go to even, the rest round correctly.
    const round1 = (x) => {
      if (Number.isInteger(x * 4) && !Number.isInteger(x * 2)) {
        const f = Math.floor(x * 10);
        return (f % 2 === 0 ? f : f + 1) / 10;
      }
      return Number(x.toFixed(1));
    };
    const isDict = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
    let data;
    try {
      data = JSON.parse(raw);
    } catch (e) {
      data = undefined;
    }
    if (data !== undefined) {
      out.publish_time = String(findKey(data, "publishTime") || "");
      out.original_url = String(findKey(data, "originalUrl") || "");
      const props = isDict(data) ? data.props || {} : {};
      const page = isDict(props) ? props.pageProps || {} : {};
      const src = isDict(page) ? page.dataSource || {} : {};
      const score = isDict(src) ? src.displayScore : undefined;
      if (typeof score === "number" || typeof score === "boolean") {
        out.match_score = round1(Number(score));
        out.match_label = String(src.rankDesc || "");
      }
    } else {
      for (const [key, field] of [["publishTime", "publish_time"], ["originalUrl", "original_url"]]) {
        const g = new RegExp('"' + key + '"\\s*:\\s*"([^"]*)"').exec(raw);
        if (g) out[field] = g[1];
      }
      const g = /"displayScore"\s*:\s*([0-9.]+)/.exec(raw);
      if (g) out.match_score = round1(parseFloat(g[1]));
    }
    out.original_url = out.original_url.split("\\u0026").join("&").split("\\/").join("/");
    return out;
  }
  // parse:end

  if (ids.length > MAX) {
    return [{ id: null, publishTime: "", originalUrl: "", match_score: null, match_label: "",
              error: `too many ids (${ids.length}): run in chunks of ${MAX}` }];
  }
  const results = [];
  for (let i = 0; i < ids.length; i++) {
    const id = String(ids[i]);
    const row = { id, publishTime: "", originalUrl: "", match_score: null, match_label: "", error: null };
    try {
      const res = await fetch(`/jobs/info/${encodeURIComponent(id)}`, { credentials: "include" });
      if (res.status === 401 || res.status === 403 || (res.redirected && /login|sign-?in|signin/i.test(res.url))) {
        row.error = `sign-in wall (status ${res.status}, ${res.url}): stopped`;
        results.push(row);
        return results;
      }
      if (!res.ok) {
        row.error = `status ${res.status}`;
      } else {
        const got = parseNextData(await res.text());
        row.publishTime = got.publish_time;
        row.originalUrl = got.original_url;
        row.match_score = got.match_score;
        row.match_label = got.match_label;
        if (!got.publish_time && !got.original_url) row.error = "no __NEXT_DATA__ fields found";
      }
    } catch (e) {
      row.error = String(e && e.message || e);
    }
    results.push(row);
    if (i < ids.length - 1) await new Promise((r) => setTimeout(r, 1000 + Math.random() * 1000));
  }
  return results;
}
