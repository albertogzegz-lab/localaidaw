(() => {
  const el = (id) => document.getElementById(id);

  let state = null;
  let pendingMixPlan = null;
  let pendingAiPlan = null;
  let audioCtx = null;
  let activeSource = null;

  function setStatus(msg) {
    el("statusText").textContent = msg;
  }

  async function api(path, options = {}) {
    const resp = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const data = await resp.json();
    if (!resp.ok || data.ok === false) {
      throw new Error(data.error || `HTTP ${resp.status}`);
    }
    return data;
  }

  function renderTimeline(project) {
    const canvas = el("timelineCanvas");
    const ctx = canvas.getContext("2d");
    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    ctx.fillStyle = "#06090f";
    ctx.fillRect(0, 0, w, h);

    const tracks = project.tracks || [];
    if (tracks.length === 0) {
      ctx.fillStyle = "#6b7f9e";
      ctx.font = "14px ui-monospace, monospace";
      ctx.fillText("Empty session. Click 'Seed 4-Bar Session' to compose a Tier-0 arrangement.", 24, 48);
      return;
    }

    const totalBeats = Math.max(16, ...tracks.flatMap((t) => t.clips.map((c) => c.start_beat + c.length_beats)));
    const leftPad = 140;
    const rowH = Math.max(42, Math.floor((h - 20) / tracks.length));
    const beatW = (w - leftPad - 16) / totalBeats;

    // Beat grid lines
    ctx.strokeStyle = "#162033";
    ctx.lineWidth = 1;
    for (let b = 0; b <= totalBeats; b += 1) {
      const x = leftPad + b * beatW;
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, h);
      ctx.stroke();
    }

    const colors = ["#4f8cff", "#2dd4bf", "#a78bfa", "#f59e0b", "#fb7185"];
    tracks.forEach((track, idx) => {
      const y = 10 + idx * rowH;
      ctx.fillStyle = "#0f1522";
      ctx.fillRect(0, y, leftPad - 6, rowH - 6);
      ctx.fillStyle = track.mute ? "#64748b" : "#e2e8f0";
      ctx.font = "12px system-ui, sans-serif";
      ctx.fillText(`${track.name} (${track.instrument})`, 10, y + 22);

      const color = colors[idx % colors.length];
      (track.clips || []).forEach((clip) => {
        const cx = leftPad + clip.start_beat * beatW;
        const cw = Math.max(6, clip.length_beats * beatW);
        ctx.fillStyle = "rgba(37, 50, 77, 0.7)";
        ctx.fillRect(cx, y + 2, cw, rowH - 10);
        ctx.strokeStyle = color;
        ctx.strokeRect(cx, y + 2, cw, rowH - 10);

        const notes = clip.notes || [];
        notes.forEach((n) => {
          const nx = leftPad + (clip.start_beat + n.start_beat) * beatW;
          const nw = Math.max(2, n.duration_beats * beatW);
          const normPitch = Math.max(0, Math.min(1, (n.pitch - 24) / 72));
          const ny = y + rowH - 12 - normPitch * (rowH - 20);
          ctx.fillStyle = color;
          ctx.fillRect(nx, ny, nw, 3);
        });
      });
    });
  }

  function renderMixer(project) {
    const container = el("mixerList");
    container.innerHTML = "";
    const tracks = project.tracks || [];
    if (tracks.length === 0) {
      container.innerHTML = '<div class="meta">No tracks loaded.</div>';
      return;
    }

    tracks.forEach((track) => {
      const strip = document.createElement("div");
      strip.className = "mixer-strip";

      const title = document.createElement("div");
      title.textContent = `${track.name} (${track.volume_db.toFixed(1)} dB)`;

      const slider = document.createElement("input");
      slider.type = "range";
      slider.min = "-36";
      slider.max = "6";
      slider.step = "0.5";
      slider.value = String(track.volume_db);
      slider.addEventListener("change", async () => {
        try {
          const data = await api("/api/commands/mix", {
            method: "POST",
            body: JSON.stringify({ track_id: track.id, volume_db: parseFloat(slider.value) }),
          });
          applyState(data);
          setStatus(`Updated ${track.name} gain to ${slider.value} dB`);
        } catch (err) {
          setStatus(`Error: ${err.message}`);
        }
      });

      const muteBtn = document.createElement("button");
      muteBtn.className = `btn${track.mute ? " btn-primary" : ""}`;
      muteBtn.textContent = track.mute ? "Muted" : "Mute";
      muteBtn.addEventListener("click", async () => {
        const data = await api("/api/commands/mix", {
          method: "POST",
          body: JSON.stringify({ track_id: track.id, mute: !track.mute }),
        });
        applyState(data);
      });

      const soloBtn = document.createElement("button");
      soloBtn.className = `btn${track.solo ? " btn-accent" : ""}`;
      soloBtn.textContent = track.solo ? "Soloed" : "Solo";
      soloBtn.addEventListener("click", async () => {
        const data = await api("/api/commands/mix", {
          method: "POST",
          body: JSON.stringify({ track_id: track.id, solo: !track.solo }),
        });
        applyState(data);
      });

      strip.append(title, slider, muteBtn, soloBtn);
      container.appendChild(strip);
    });
  }

  function applyState(data) {
    state = data;
    const project = data.project;
    el("projectMeta").textContent =
      `${project.name} · ${project.bpm.toFixed(1)} BPM · ${project.key_root} ${project.scale} · ${project.tracks.length} tracks`;
    el("btnUndo").disabled = !data.can_undo;
    el("btnRedo").disabled = !data.can_redo;
    el("historyText").textContent = `History: ${(data.history || []).length} commands`;
    renderTimeline(project);
    renderMixer(project);
  }

  async function refresh() {
    const data = await api("/api/project");
    applyState(data);
  }

  el("btnSeed").addEventListener("click", async () => {
    try {
      setStatus("Composing Tier-0 seed arrangement...");
      const data = await api("/api/commands/seed", {
        method: "POST",
        body: JSON.stringify({ style: el("seedStyle").value, bars: 4 }),
      });
      applyState(data);
      setStatus(`Executed: ${data.executed}`);
    } catch (err) {
      setStatus(`Error: ${err.message}`);
    }
  });

  el("btnUndo").addEventListener("click", async () => {
    const data = await api("/api/undo", { method: "POST", body: "{}" });
    applyState(data);
    setStatus("Undid last command");
  });

  el("btnRedo").addEventListener("click", async () => {
    const data = await api("/api/redo", { method: "POST", body: "{}" });
    applyState(data);
    setStatus("Redid command");
  });

  el("btnPlay").addEventListener("click", async () => {
    try {
      setStatus("Rendering WAV on server...");
      if (activeSource) {
        activeSource.stop();
        activeSource = null;
      }
      if (!audioCtx) {
        audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      }
      if (audioCtx.state === "suspended") {
        await audioCtx.resume();
      }
      const resp = await fetch("/api/render.wav");
      const arrBuf = await resp.arrayBuffer();
      const decoded = await audioCtx.decodeAudioData(arrBuf);
      const src = audioCtx.createBufferSource();
      src.buffer = decoded;
      src.connect(audioCtx.destination);
      src.start(0);
      activeSource = src;
      setStatus("Playing rendered master buffer");
      src.onended = () => {
        if (activeSource === src) activeSource = null;
        setStatus("Playback finished");
      };
    } catch (err) {
      setStatus(`Playback error: ${err.message}`);
    }
  });

  el("btnStop").addEventListener("click", () => {
    if (activeSource) {
      activeSource.stop();
      activeSource = null;
      setStatus("Playback stopped");
    }
  });

  el("btnAnalyze").addEventListener("click", async () => {
    try {
      setStatus("Running Tier-0 spectral/dynamics mix analysis...");
      const data = await api("/api/analyze", { method: "POST", body: "{}" });
      pendingMixPlan = data.suggested_plan;
      el("btnAutoFix").disabled = !pendingMixPlan;
      el("diagnosticsBox").textContent = JSON.stringify(data.report, null, 2);
      setStatus(`Analysis complete (${data.report.diagnostics.length} flags)`);
    } catch (err) {
      setStatus(`Analyze error: ${err.message}`);
    }
  });

  el("btnAutoFix").addEventListener("click", async () => {
    if (!pendingMixPlan) return;
    try {
      const data = await api("/api/commands/apply-plan", {
        method: "POST",
        body: JSON.stringify({ plan: pendingMixPlan }),
      });
      applyState(data);
      setStatus(`Applied Tier-0 mix fixes: ${data.executed}`);
    } catch (err) {
      setStatus(`Apply fix error: ${err.message}`);
    }
  });

  el("btnPlan").addEventListener("click", async () => {
    const prompt = el("copilotPrompt").value.trim();
    if (!prompt) return;
    try {
      setStatus("Querying localAi (127.0.0.1:8765)...");
      const data = await api("/api/copilot/plan", {
        method: "POST",
        body: JSON.stringify({ prompt, include_mix: true }),
      });
      pendingAiPlan = data.plan;
      el("btnApplyPlan").disabled = !pendingAiPlan;
      el("planPreview").textContent = JSON.stringify(pendingAiPlan, null, 2);
      setStatus("AI plan ready for preview/apply");
    } catch (err) {
      el("planPreview").textContent = `Copilot error: ${err.message}`;
      setStatus(`Copilot error: ${err.message}`);
    }
  });

  el("btnApplyPlan").addEventListener("click", async () => {
    if (!pendingAiPlan) return;
    try {
      const data = await api("/api/commands/apply-plan", {
        method: "POST",
        body: JSON.stringify({ plan: pendingAiPlan }),
      });
      applyState(data);
      setStatus(`Applied AI plan: ${data.executed}`);
    } catch (err) {
      setStatus(`Apply plan error: ${err.message}`);
    }
  });

  refresh().catch((err) => setStatus(`Init error: ${err.message}`));
})();
