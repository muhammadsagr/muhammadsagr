"use strict";

// =====================================================================
//  Helpers
// =====================================================================
const $ = (sel, root = document) => root.querySelector(sel);

const FILTER_AR = {
  grayscale: "تدرّج رمادي", invert: "عكس الألوان", sepia: "سيبيا", brightness: "السطوع",
  contrast: "التباين", saturation: "التشبّع", gamma: "غاما", threshold: "أبيض وأسود",
  posterize: "تقليل الألوان", blur: "تنعيم", sharpen: "حدّة", edges: "كشف الحواف",
  emboss: "نقش بارز", pixelate: "بكسلة", vignette: "تعتيم الأطراف", flip_h: "قلب أفقي", flip_v: "قلب عمودي",
};
const PRESET_AR = {
  vintage: "قديم", noir: "نوار", comic: "كرتوني", sketch: "رسم بالقلم", dream: "حالم", cinematic: "سينمائي",
};

function debounce(fn, ms) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

let toastTimer;
function toast(message) {
  const el = $("#toast");
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), 5000);
}

async function errorText(response) {
  try { return (await response.json()).error || response.statusText; }
  catch { return `${response.status} ${response.statusText}`; }
}

function stepFor(f) { return f.max - f.min <= 10 ? 0.05 : 1; }
function fmt(v, step) { return step < 1 ? Number(v).toFixed(2).replace(/\.?0+$/, "") : String(Math.round(v)); }

function wireDrop(label, input, onFile) {
  input.addEventListener("change", () => input.files[0] && onFile(input.files[0]));
  ["dragenter", "dragover"].forEach(ev => label.addEventListener(ev, e => { e.preventDefault(); label.classList.add("over"); }));
  ["dragleave", "drop"].forEach(ev => label.addEventListener(ev, e => { e.preventDefault(); label.classList.remove("over"); }));
  label.addEventListener("drop", e => e.dataTransfer.files[0] && onFile(e.dataTransfer.files[0]));
}

// =====================================================================
//  Filter chain editor (one per tab)
// =====================================================================
class ChainEditor {
  constructor(host, info, onChange) {
    this.info = info;
    this.filters = new Map(info.filters.map(f => [f.name, f]));
    this.presets = new Map(info.presets.map(p => [p.name, p]));
    this.steps = [];
    this.onChange = onChange;

    host.append($("#controls-template").content.cloneNode(true));
    this.el = {
      presets: $("[data-presets]", host), chain: $("[data-chain]", host), empty: $("[data-empty]", host),
      add: $("[data-add]", host), addBtn: $("[data-add-btn]", host), text: $("[data-pipeline]", host),
      clear: $("[data-clear]", host),
    };

    for (const p of info.presets) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "chip";
      b.dataset.preset = p.name;
      b.textContent = PRESET_AR[p.name] || p.name;
      b.title = `${p.description}\n${p.pipeline}`;
      b.onclick = () => this.setPipeline(p.pipeline);
      this.el.presets.append(b);
    }
    for (const f of info.filters) this.el.add.append(new Option(`${FILTER_AR[f.name] || f.name} (${f.name})`, f.name));

    this.el.addBtn.onclick = () => {
      const f = this.filters.get(this.el.add.value);
      this.steps.push({ name: f.name, param: f.default });
      this.changed();
    };
    this.el.clear.onclick = () => { this.steps = []; this.changed(); };
    this.el.text.addEventListener("input", () => {
      const parsed = this.parse(this.el.text.value);
      this.el.text.classList.toggle("invalid", !parsed);
      if (parsed) { this.steps = parsed; this.changed(false); }
    });
    this.render();
  }

  get pipeline() {
    return this.steps.map(s => {
      const f = this.filters.get(s.name);
      return f.hasParam ? `${s.name}:${fmt(s.param, stepFor(f))}` : s.name;
    }).join(",");
  }

  setPipeline(text) {
    const parsed = this.parse(text);
    if (parsed) { this.steps = parsed; this.changed(); }
  }

  /** Mirrors the native parser so the chain updates while typing. Returns null if invalid. */
  parse(text) {
    const steps = [];
    for (let token of text.split(/[,|]/)) {
      token = token.trim();
      if (!token) continue;
      if (token.startsWith("@")) {
        const preset = this.presets.get(token.slice(1).toLowerCase());
        if (!preset) return null;
        steps.push(...this.parse(preset.pipeline));
        continue;
      }
      const [rawName, rawValue] = token.split(/[:=]/, 2).map(s => s && s.trim());
      const f = this.filters.get(rawName.toLowerCase());
      if (!f) return null;
      let param = f.default;
      if (rawValue !== undefined && rawValue !== "") {
        if (!f.hasParam || !/^-?\d*\.?\d+$/.test(rawValue)) return null;
        param = Number(rawValue);
        if (param < f.min || param > f.max) return null;
      }
      steps.push({ name: f.name, param });
    }
    return steps;
  }

  changed(updateText = true) {
    if (updateText) {
      this.el.text.value = this.pipeline;
      this.el.text.classList.remove("invalid");
    }
    this.render();
    this.onChange(this.pipeline);
  }

  render() {
    const { chain, empty, presets } = this.el;
    chain.replaceChildren();
    empty.hidden = this.steps.length > 0;
    const current = this.pipeline;
    for (const chip of presets.children) {
      chip.classList.toggle("active", this.parse(this.presets.get(chip.dataset.preset).pipeline)
        .map(s => s.name + s.param).join() === this.steps.map(s => s.name + s.param).join() && current !== "");
    }

    this.steps.forEach((step, i) => {
      const f = this.filters.get(step.name);
      const li = document.createElement("li");
      li.className = "step";
      li.innerHTML = `
        <div class="step-head">
          <span class="step-index">${i + 1}</span>
          <span class="step-label"></span>
          <span class="step-name"></span>
          <span class="step-tools">
            <button class="icon" type="button" data-act="up" title="أعلى" aria-label="نقل لأعلى">↑</button>
            <button class="icon" type="button" data-act="down" title="أسفل" aria-label="نقل لأسفل">↓</button>
            <button class="icon" type="button" data-act="remove" title="حذف" aria-label="حذف">✕</button>
          </span>
        </div>`;
      $(".step-label", li).textContent = FILTER_AR[f.name] || f.name;
      $(".step-name", li).textContent = f.name;
      $(".step-name", li).title = f.description;
      $("[data-act=up]", li).disabled = i === 0;
      $("[data-act=down]", li).disabled = i === this.steps.length - 1;
      li.addEventListener("click", e => {
        const act = e.target.closest("[data-act]")?.dataset.act;
        if (!act) return;
        if (act === "remove") this.steps.splice(i, 1);
        else {
          const j = act === "up" ? i - 1 : i + 1;
          [this.steps[i], this.steps[j]] = [this.steps[j], this.steps[i]];
        }
        this.changed();
      });

      if (f.hasParam) {
        const step_ = stepFor(f);
        const row = document.createElement("div");
        row.className = "slider-row";
        const range = Object.assign(document.createElement("input"), { type: "range", min: f.min, max: f.max, step: step_, value: step.param });
        range.setAttribute("aria-label", FILTER_AR[f.name] || f.name);
        const out = document.createElement("output");
        out.textContent = fmt(step.param, step_);
        range.addEventListener("input", () => {
          step.param = Number(range.value);
          out.textContent = fmt(step.param, step_);
          this.el.text.value = this.pipeline;
          this.onChange(this.pipeline);
        });
        row.append(range, out);
        li.append(row);
      }
      chain.append(li);
    });
  }
}

// =====================================================================
//  Image tab
// =====================================================================
function setupImage(info) {
  const els = {
    drop: $("#img-drop"), file: $("#img-file"), viewer: $("#img-viewer"), name: $("#img-name"),
    status: $("#img-status"), before: $("#img-before"), after: $("#img-after"), split: $("#img-split"),
    compare: $("#img-compare"), busy: $("#img-busy"), download: $("#img-download"), format: $("#img-format"),
    replace: $("#img-replace"), sample: $("#img-sample"),
  };
  for (const f of info.imageFormats) els.format.append(new Option(f.toUpperCase(), f));

  let file = null, resultUrl = null, resultBlob = null, controller = null, originalUrl = null;

  const editor = new ChainEditor($("#image-controls [data-editor]"), info, () => schedule());
  const schedule = debounce(() => run(), 250);

  async function run() {
    if (!file) return;
    controller?.abort();
    if (!editor.pipeline) {
      els.after.src = originalUrl;
      els.download.disabled = true;
      setStatus("أضف فلتراً لترى النتيجة");
      return;
    }
    controller = new AbortController();
    const body = new FormData();
    body.append("file", file);
    body.append("pipeline", editor.pipeline);
    body.append("format", els.format.value);
    els.busy.hidden = false;
    setStatus("جارٍ المعالجة…");
    const started = performance.now();
    try {
      const res = await fetch("/api/image", { method: "POST", body, signal: controller.signal });
      if (!res.ok) throw new Error(await errorText(res));
      resultBlob = await res.blob();
      if (resultUrl) URL.revokeObjectURL(resultUrl);
      resultUrl = URL.createObjectURL(resultBlob);
      els.after.src = resultUrl;
      els.download.disabled = false;
      setStatus(`تمّت في ${Math.round(performance.now() - started)} مللي ثانية · ${(resultBlob.size / 1024).toFixed(0)} كيلوبايت`);
    } catch (e) {
      if (e.name === "AbortError") return;
      setStatus(e.message, true);
    } finally {
      els.busy.hidden = true;
    }
  }

  function setStatus(text, error = false) {
    els.status.textContent = text;
    els.status.classList.toggle("error", error);
  }

  function load(f) {
    if (!f.type.startsWith("image/") && !/\.(ppm|bmp)$/i.test(f.name)) return toast("هذا الملف ليس صورة");
    if (f.size > info.maxImageMb * 1024 * 1024) return toast(`الحدّ الأقصى للصورة ${info.maxImageMb} ميغابايت`);
    file = f;
    if (originalUrl) URL.revokeObjectURL(originalUrl);
    originalUrl = URL.createObjectURL(f);
    els.before.src = els.after.src = originalUrl;
    els.name.textContent = f.name;
    els.drop.hidden = true;
    els.viewer.hidden = false;
    if (!editor.pipeline) editor.setPipeline("@vintage");
    else run();
  }

  wireDrop(els.drop, els.file, load);
  els.replace.onclick = () => els.file.click();
  els.format.onchange = () => run();
  els.split.addEventListener("input", () => els.compare.style.setProperty("--split", els.split.value + "%"));
  els.download.onclick = () => {
    if (!resultBlob) return;
    const a = Object.assign(document.createElement("a"), {
      href: resultUrl,
      download: file.name.replace(/\.[^.]+$/, "") + "-mediastudio." + els.format.value,
    });
    a.click();
  };
  els.sample.onclick = async e => {
    e.preventDefault();
    load(new File([await sampleImage()], "sample.png", { type: "image/png" }));
  };
}

/** Draws a colorful test picture in the browser, so the demo needs no upload. */
function sampleImage() {
  const c = Object.assign(document.createElement("canvas"), { width: 960, height: 640 });
  const g = c.getContext("2d");
  const sky = g.createLinearGradient(0, 0, 0, 640);
  sky.addColorStop(0, "#1e3a8a"); sky.addColorStop(0.55, "#f97316"); sky.addColorStop(1, "#fde68a");
  g.fillStyle = sky; g.fillRect(0, 0, 960, 640);
  g.fillStyle = "#fef3c7"; g.beginPath(); g.arc(480, 380, 90, 0, Math.PI * 2); g.fill();
  const hills = [["#7c2d12", 430, 0.007, 50], ["#431407", 500, 0.011, 40], ["#1c0a04", 560, 0.016, 30]];
  for (const [color, base, freq, amp] of hills) {
    g.fillStyle = color; g.beginPath(); g.moveTo(0, 640);
    for (let x = 0; x <= 960; x += 8) g.lineTo(x, base + Math.sin(x * freq) * amp + Math.cos(x * freq * 2.3) * amp / 3);
    g.lineTo(960, 640); g.fill();
  }
  g.fillStyle = "#fff";
  let seed = 7;
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (let i = 0; i < 70; i++) g.fillRect(rand() * 960, rand() * 230, 2, 2);
  g.font = "bold 54px 'Segoe UI', Tahoma, sans-serif"; g.textAlign = "center"; g.fillStyle = "#ffffffdd";
  g.fillText("MediaStudio", 480, 120);
  return new Promise(r => c.toBlob(r, "image/png"));
}

// =====================================================================
//  Video tab
// =====================================================================
function setupVideo(info) {
  const els = {
    drop: $("#vid-drop"), file: $("#vid-file"), viewer: $("#vid-viewer"), name: $("#vid-name"), status: $("#vid-status"),
    original: $("#vid-original"), preview: $("#vid-preview"), result: $("#vid-result"), caption: $("#vid-result-caption"),
    start: $("#vid-start"), progress: $("#vid-progress"), bar: $("#vid-bar"), progressText: $("#vid-progress-text"),
    cancel: $("#vid-cancel"), download: $("#vid-download"), replace: $("#vid-replace"),
  };
  let file = null, job = null, poll = null, previewController = null, originalUrl = null, previewUrl = null;

  const editor = new ChainEditor($("#video-controls [data-editor]"), info, () => {
    showPreview();
    schedulePreview();
    updateStart();
  });
  const schedulePreview = debounce(() => previewFrame(), 300);

  function setStatus(text, error = false) {
    els.status.textContent = text;
    els.status.classList.toggle("error", error);
  }
  const busy = () => job && (job.state === "uploading" || job.state === "queued" || job.state === "running");
  const updateStart = () => (els.start.disabled = !file || !editor.pipeline || busy());

  function showPreview() {
    if (busy()) return;
    els.result.pause();
    els.result.hidden = true;
    els.preview.hidden = false;
    els.download.hidden = true;
    els.caption.textContent = "معاينة الإطار الحالي";
  }

  /** Grabs the current frame of the original, sends it through the image API. */
  async function previewFrame() {
    if (!file || !editor.pipeline || !els.original.videoWidth) return;
    const scale = Math.min(1, 960 / els.original.videoWidth);
    const c = Object.assign(document.createElement("canvas"), {
      width: Math.round(els.original.videoWidth * scale), height: Math.round(els.original.videoHeight * scale),
    });
    c.getContext("2d").drawImage(els.original, 0, 0, c.width, c.height);
    const blob = await new Promise(r => c.toBlob(r, "image/png"));
    previewController?.abort();
    previewController = new AbortController();
    const body = new FormData();
    body.append("file", blob, "frame.png");
    body.append("pipeline", editor.pipeline);
    body.append("format", "jpg");
    try {
      const res = await fetch("/api/image", { method: "POST", body, signal: previewController.signal });
      if (!res.ok) throw new Error(await errorText(res));
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      previewUrl = URL.createObjectURL(await res.blob());
      els.preview.src = previewUrl;
    } catch (e) {
      if (e.name !== "AbortError") setStatus(e.message, true);
    }
  }

  async function load(f) {
    if (!f.type.startsWith("video/") && !/\.(mkv|avi|m4v)$/i.test(f.name)) return toast("هذا الملف ليس فيديو");
    if (f.size > info.maxVideoMb * 1024 * 1024) return toast(`الحدّ الأقصى للفيديو ${info.maxVideoMb} ميغابايت`);
    await cancelJob();
    file = f;
    if (originalUrl) URL.revokeObjectURL(originalUrl);
    originalUrl = URL.createObjectURL(f);
    els.original.src = originalUrl;
    els.name.textContent = f.name;
    els.drop.hidden = true;
    els.viewer.hidden = false;
    els.progress.hidden = true;
    els.preview.removeAttribute("src");
    setStatus("حرّك الفيديو الأصلي لمعاينة أي إطار");
    if (!editor.pipeline) editor.setPipeline("@cinematic");
    showPreview();
    updateStart();
  }

  function start() {
    if (!file || !editor.pipeline) return;
    const body = new FormData();
    body.append("file", file);
    body.append("pipeline", editor.pipeline);
    job = { state: "uploading" };
    updateStart();
    els.progress.hidden = false;
    els.download.hidden = true;
    progress(0, "جارٍ رفع الفيديو… 0%");

    const xhr = new XMLHttpRequest();
    job.xhr = xhr;
    xhr.open("POST", "/api/video");
    xhr.upload.onprogress = e => e.lengthComputable && progress(e.loaded / e.total, `جارٍ رفع الفيديو… ${Math.round(100 * e.loaded / e.total)}%`);
    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText); } catch { /* not JSON */ }
      if (xhr.status !== 202) return fail(data.error || `خطأ ${xhr.status}`);
      job = { ...data };
      progress(0, "في قائمة الانتظار…");
      poll = setInterval(refresh, 600);
    };
    xhr.onerror = () => fail("انقطع الاتصال أثناء الرفع");
    xhr.onabort = () => { job = null; els.progress.hidden = true; updateStart(); };
    xhr.send(body);
  }

  async function refresh() {
    if (!job?.id) return;
    const res = await fetch(`/api/jobs/${job.id}`);
    if (!res.ok) return fail("ضاعت المهمة على الخادم");
    job = await res.json();
    if (job.state === "running" || job.state === "queued") {
      const pct = job.total ? job.done / job.total : 0;
      progress(pct, job.state === "queued" ? "في قائمة الانتظار…"
        : `الإطار ${job.done} من ${job.total || "؟"} · ${Math.round(pct * 100)}% · ${job.fps} إطار/ث`);
    } else if (job.state === "done") {
      stopPolling();
      progress(1, `اكتمل: ${job.done} إطاراً${job.hasAudio ? " مع الصوت" : ""}`);
      const url = `/api/jobs/${job.id}/result`;
      els.result.src = url;
      els.result.hidden = false;
      els.preview.hidden = true;
      els.caption.textContent = "النتيجة";
      els.download.href = url;
      els.download.download = file.name.replace(/\.[^.]+$/, "") + "-mediastudio.mp4";
      els.download.hidden = false;
      setStatus("");
      updateStart();
    } else if (job.state === "failed") {
      fail(job.error || "فشلت المعالجة");
    } else if (job.state === "cancelled") {
      stopPolling();
      job = null;
      els.progress.hidden = true;
      updateStart();
    }
  }

  function progress(fraction, text) {
    els.cancel.hidden = !busy();
    els.bar.style.width = `${Math.round(fraction * 100)}%`;
    els.progressText.textContent = text;
  }

  function fail(message) {
    stopPolling();
    job = null;
    els.progress.hidden = true;
    setStatus(message, true);
    toast(message);
    updateStart();
  }

  function stopPolling() { clearInterval(poll); poll = null; }

  async function cancelJob() {
    if (!job) return;
    stopPolling();
    if (job.xhr && job.state === "uploading") job.xhr.abort();
    if (job.id) await fetch(`/api/jobs/${job.id}`, { method: "DELETE" }).catch(() => {});
    job = null;
    els.progress.hidden = true;
    updateStart();
  }

  wireDrop(els.drop, els.file, load);
  els.replace.onclick = () => els.file.click();
  els.start.onclick = start;
  els.cancel.onclick = cancelJob;
  els.original.addEventListener("loadeddata", () => {
    // Jump a little in so the preview is not a black first frame.
    if (els.original.duration > 2) els.original.currentTime = Math.min(1.5, els.original.duration / 3);
    else previewFrame();
  });
  els.original.addEventListener("seeked", () => previewFrame());
  els.original.addEventListener("pause", () => previewFrame());
}

// =====================================================================
//  Start
// =====================================================================
function setupTabs() {
  const tabs = document.querySelectorAll(".tab");
  tabs.forEach(tab => tab.addEventListener("click", () => {
    tabs.forEach(t => t.setAttribute("aria-selected", String(t === tab)));
    $("#panel-image").hidden = tab.dataset.tab !== "image";
    $("#panel-video").hidden = tab.dataset.tab !== "video";
  }));
}

(async function main() {
  setupTabs();
  try {
    const res = await fetch("/api/info");
    if (!res.ok) throw new Error(await errorText(res));
    const info = await res.json();
    $("#version").textContent = `mediacore ${info.version}`;
    setupImage(info);
    setupVideo(info);
  } catch (e) {
    toast("تعذّر الاتصال بالخادم: " + e.message);
  }
})();
