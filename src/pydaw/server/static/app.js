(() => {
  const el = (id) => document.getElementById(id);

  const SCALE_INTERVALS = {
    major: [0, 2, 4, 5, 7, 9, 11],
    natural_minor: [0, 2, 3, 5, 7, 8, 10],
    harmonic_minor: [0, 2, 3, 5, 7, 8, 11],
    dorian: [0, 2, 3, 5, 7, 9, 10],
    phrygian: [0, 1, 3, 5, 7, 8, 10],
    lydian: [0, 2, 4, 6, 7, 9, 11],
    mixolydian: [0, 2, 4, 5, 7, 9, 10],
    pentatonic_minor: [0, 3, 5, 7, 10],
    blues: [0, 3, 5, 6, 7, 10],
  };

  const ROOT_TO_SEMITONE = {
    C: 0,
    "B#": 0,
    "C#": 1,
    DB: 1,
    D: 2,
    "D#": 3,
    EB: 3,
    E: 4,
    FB: 4,
    F: 5,
    "F#": 6,
    GB: 6,
    G: 7,
    "G#": 8,
    AB: 8,
    A: 9,
    "A#": 10,
    BB: 10,
    B: 11,
  };

  const FX_PARAM_META = {
    highpass: {
      cutoff_hz: { label: "Cutoff Hz", min: 20, max: 2000, step: 5, unit: "Hz" },
    },
    lowpass: {
      cutoff_hz: { label: "Cutoff Hz", min: 200, max: 18000, step: 50, unit: "Hz" },
    },
    compressor: {
      threshold_db: { label: "Thresh", min: -40, max: 0, step: 0.5, unit: "dB" },
      ratio: { label: "Ratio", min: 1, max: 12, step: 0.25, unit: ":1" },
      attack_ms: { label: "Attack", min: 1, max: 100, step: 1, unit: "ms" },
      release_ms: { label: "Release", min: 10, max: 500, step: 5, unit: "ms" },
    },
    reverb: {
      room_size: { label: "Room", min: 0.05, max: 1.0, step: 0.02, unit: "" },
      damping: { label: "Damping", min: 0.0, max: 1.0, step: 0.02, unit: "" },
      wet_level: { label: "Wet", min: 0.0, max: 1.0, step: 0.02, unit: "" },
      dry_level: { label: "Dry", min: 0.0, max: 1.0, step: 0.02, unit: "" },
    },
    delay: {
      delay_seconds: { label: "Time", min: 0.02, max: 1.0, step: 0.01, unit: "s" },
      feedback: { label: "Feedback", min: 0.0, max: 0.9, step: 0.02, unit: "" },
      mix: { label: "Mix", min: 0.0, max: 1.0, step: 0.02, unit: "" },
    },
    gain: {
      gain_db: { label: "Gain", min: -24, max: 12, step: 0.5, unit: "dB" },
    },
    limiter: {
      threshold_db: { label: "Ceiling", min: -12, max: 0, step: 0.2, unit: "dB" },
      release_ms: { label: "Release", min: 10, max: 300, step: 5, unit: "ms" },
    },
    soft_clip: {
      drive: { label: "Drive", min: 0.5, max: 5.0, step: 0.1, unit: "x" },
    },
  };

  let state = null;
  let capabilities = {
    instruments: ["drums", "pluck_square", "poly_saw", "sine_keys", "sub_bass", "warm_pad"],
    effect_types: ["highpass", "lowpass", "compressor", "reverb", "delay", "gain", "limiter", "soft_clip"],
    default_effect_params: {},
    scales: Object.keys(SCALE_INTERVALS),
    roots: ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"],
  };
  let selectedTrackId = null;
  let selectedClipId = null;
  let pendingMixPlan = null;
  let pendingAiPlan = null;

  let audioCtx = null;
  let activeSource = null;
  let playbackStartCtxTime = 0;
  let playbackDurationSec = 0;
  let playheadBeat = null;
  let rafId = null;

  const timelineHitTargets = [];

  function setStatus(msg) {
    el("statusText").textContent = msg;
  }

  function ensureAudioContext() {
    if (!audioCtx) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return null;
      audioCtx = new Ctx();
    }
    return audioCtx;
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

  const pianoRoll = new window.PianoRollEditor({
    canvas: el("pianoRollCanvas"),
    getAudioContext: ensureAudioContext,
    onHoverInfo: ({ pitchLabel, beatLabel, selectedCount }) => {
      el("prHoverInfo").textContent = `Pitch: ${pitchLabel} · Beat: ${beatLabel} · Selected: ${selectedCount}`;
    },
    onCommitNotes: async (notes) => {
      if (!selectedTrackId || !selectedClipId) return;
      try {
        const data = await api("/api/commands/clips/notes", {
          method: "POST",
          body: JSON.stringify({
            track_id: selectedTrackId,
            clip_id: selectedClipId,
            notes,
          }),
        });
        applyState(data);
        setStatus(`Updated ${notes.length} note(s) in ${selectedClipId}`);
      } catch (err) {
        setStatus(`Note edit error: ${err.message}`);
        refresh().catch(() => {});
      }
    },
  });

  function getSelectedTrack(project) {
    const tracks = (project && project.tracks) || [];
    if (tracks.length === 0) return null;
    return tracks.find((t) => t.id === selectedTrackId) || tracks[0];
  }

  function getSelectedClip(track) {
    if (!track) return null;
    const clips = track.clips || [];
    if (clips.length === 0) return null;
    return clips.find((c) => c.id === selectedClipId) || clips[0];
  }

  function populateSelectOptions(selectEl, values, current) {
    selectEl.innerHTML = "";
    values.forEach((v) => {
      const opt = document.createElement("option");
      opt.value = v;
      opt.textContent = v;
      if (v === current) opt.selected = true;
      selectEl.appendChild(opt);
    });
  }

  function syncCapabilityControls() {
    populateSelectOptions(el("newTrackInstrument"), capabilities.instruments, "poly_saw");
    populateSelectOptions(el("fxTypeSelect"), capabilities.effect_types, "highpass");
    populateSelectOptions(el("keyRootSelect"), capabilities.roots, "A");
    populateSelectOptions(el("scaleSelect"), capabilities.scales, "natural_minor");
  }

  function syncProjectControls(project) {
    el("bpmInput").value = Number(project.bpm).toFixed(1).replace(/\.0$/, "");
    if (!capabilities.roots.includes(project.key_root)) {
      populateSelectOptions(el("keyRootSelect"), [project.key_root, ...capabilities.roots], project.key_root);
    } else {
      el("keyRootSelect").value = project.key_root;
    }
    el("scaleSelect").value = project.scale;
    el("masterVolSlider").value = String(project.master_volume_db);
    el("masterVolValue").textContent = `${Number(project.master_volume_db).toFixed(1)} dB`;
  }

  function renderTimeline(project) {
    const canvas = el("timelineCanvas");
    const parent = canvas.parentElement;
    if (parent) {
      const rect = parent.getBoundingClientRect();
      const targetW = Math.max(480, Math.floor(rect.width));
      const targetH = Math.max(180, Math.floor(rect.height || 200));
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.floor(targetW * dpr);
      canvas.height = Math.floor(targetH * dpr);
      const ctx = canvas.getContext("2d");
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      drawTimeline(ctx, targetW, targetH, project);
    }
  }

  function drawTimeline(ctx, w, h, project) {
    timelineHitTargets.length = 0;
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = "#070b11";
    ctx.fillRect(0, 0, w, h);

    const tracks = project.tracks || [];
    if (tracks.length === 0) {
      ctx.fillStyle = "#8ca0bd";
      ctx.font = "13px ui-monospace, monospace";
      ctx.fillText("Empty session. Seed a 4-bar arrangement or click '+ Add Track' below.", 20, 44);
      return;
    }

    const totalBeats = Math.max(
      16,
      ...tracks.flatMap((t) => t.clips.map((c) => c.start_beat + c.length_beats))
    );
    const leftPad = 160;
    const topPad = 20;
    const rowH = Math.max(32, Math.floor((h - topPad - 8) / tracks.length));
    const beatW = (w - leftPad - 14) / totalBeats;

    // Bar/beat grid & ruler ticks
    const beatsPerBar = (project.time_signature && project.time_signature[0]) || 4;
    for (let b = 0; b <= totalBeats; b += 1) {
      const x = Math.round(leftPad + b * beatW) + 0.5;
      const isBar = b % beatsPerBar === 0;
      ctx.strokeStyle = isBar ? "#24344d" : "#121b29";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, h);
      ctx.stroke();
      if (isBar && b < totalBeats) {
        ctx.fillStyle = "#8ca0bd";
        ctx.font = "10px ui-monospace, monospace";
        ctx.fillText(`Bar ${Math.floor(b / beatsPerBar) + 1}`, x + 4, 13);
      }
    }

    const colors = ["#3b82f6", "#14b8a6", "#f59e0b", "#38bdf8", "#fb7185"];
    tracks.forEach((track, idx) => {
      const y = topPad + idx * rowH;
      const isSelectedTrack = track.id === selectedTrackId;

      ctx.fillStyle = isSelectedTrack ? "#162436" : "#0f1724";
      ctx.fillRect(0, y, leftPad - 6, rowH - 4);
      if (isSelectedTrack) {
        ctx.fillStyle = "#14b8a6";
        ctx.fillRect(0, y, 3, rowH - 4);
      }

      ctx.fillStyle = track.mute ? "#64748b" : "#e8eef8";
      ctx.font = "12px system-ui, sans-serif";
      ctx.fillText(`${track.name}`, 10, y + 16);
      ctx.fillStyle = "#8ca0bd";
      ctx.font = "10px ui-monospace, monospace";
      ctx.fillText(`${track.instrument}`, 10, y + 29);

      timelineHitTargets.push({
        type: "track",
        trackId: track.id,
        clipId: track.clips[0] ? track.clips[0].id : null,
        x: 0,
        y,
        w: leftPad - 6,
        h: rowH - 4,
      });

      const color = colors[idx % colors.length];
      (track.clips || []).forEach((clip) => {
        const cx = leftPad + clip.start_beat * beatW;
        const cw = Math.max(8, clip.length_beats * beatW);
        const cy = y + 2;
        const ch = Math.max(16, rowH - 8);
        const isSelectedClip = isSelectedTrack && clip.id === selectedClipId;

        ctx.fillStyle = isSelectedClip ? "rgba(20, 184, 166, 0.22)" : "rgba(36, 50, 71, 0.65)";
        ctx.fillRect(cx, cy, cw, ch);
        ctx.strokeStyle = isSelectedClip ? "#2dd4bf" : color;
        ctx.lineWidth = isSelectedClip ? 1.5 : 1;
        ctx.strokeRect(cx, cy, cw, ch);

        timelineHitTargets.push({
          type: "clip",
          trackId: track.id,
          clipId: clip.id,
          x: cx,
          y: cy,
          w: cw,
          h: ch,
        });

        (clip.notes || []).forEach((n) => {
          const nx = leftPad + (clip.start_beat + n.start_beat) * beatW;
          const nw = Math.max(2, n.duration_beats * beatW);
          const normPitch = Math.max(0, Math.min(1, (n.pitch - 24) / 72));
          const ny = cy + ch - 5 - normPitch * Math.max(4, ch - 8);
          ctx.fillStyle = isSelectedClip ? "#99f6e4" : color;
          ctx.fillRect(nx, ny, nw, 2.5);
        });
      });
    });

    if (playheadBeat !== null && playheadBeat >= 0 && playheadBeat <= totalBeats) {
      const px = Math.round(leftPad + playheadBeat * beatW) + 0.5;
      ctx.strokeStyle = "#f59e0b";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(px, 0);
      ctx.lineTo(px, h);
      ctx.stroke();
    }
  }

  function renderMixer(project) {
    const container = el("mixerList");
    container.innerHTML = "";
    const tracks = project.tracks || [];
    if (tracks.length === 0) {
      container.innerHTML = '<div class="meta">No tracks loaded. Use "+ Add Track" or "Seed 4-Bar Session".</div>';
      return;
    }

    tracks.forEach((track) => {
      const isSelected = track.id === selectedTrackId;
      const strip = document.createElement("div");
      strip.className = `mixer-strip${isSelected ? " selected" : ""}`;
      strip.dataset.trackId = track.id;

      const topRow = document.createElement("div");
      topRow.className = "track-row-top";

      const identity = document.createElement("div");
      identity.className = "track-identity";

      const nameInput = document.createElement("input");
      nameInput.type = "text";
      nameInput.className = "input-compact track-name-input";
      nameInput.value = track.name;
      nameInput.setAttribute("aria-label", `Track name for ${track.id}`);
      nameInput.addEventListener("change", async () => {
        const nextName = nameInput.value.trim();
        if (!nextName || nextName === track.name) {
          nameInput.value = track.name;
          return;
        }
        try {
          const data = await api("/api/commands/tracks/update", {
            method: "POST",
            body: JSON.stringify({ track_id: track.id, name: nextName }),
          });
          applyState(data);
          setStatus(`Renamed track to ${nextName}`);
        } catch (err) {
          nameInput.value = track.name;
          setStatus(`Rename error: ${err.message}`);
        }
      });

      const instSelect = document.createElement("select");
      instSelect.className = "input-compact";
      instSelect.setAttribute("aria-label", `Instrument for ${track.name}`);
      const instChoices = capabilities.instruments.includes(track.instrument)
        ? capabilities.instruments
        : [track.instrument, ...capabilities.instruments];
      populateSelectOptions(instSelect, instChoices, track.instrument);
      instSelect.addEventListener("change", async () => {
        try {
          const data = await api("/api/commands/tracks/update", {
            method: "POST",
            body: JSON.stringify({ track_id: track.id, instrument: instSelect.value }),
          });
          applyState(data);
          setStatus(`Set ${track.name} instrument to ${instSelect.value}`);
        } catch (err) {
          instSelect.value = track.instrument;
          setStatus(`Instrument error: ${err.message}`);
        }
      });

      identity.append(nameInput, instSelect);

      const btns = document.createElement("div");
      btns.className = "track-btns";

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = `btn btn-compact${isSelected ? " btn-accent" : ""}`;
      editBtn.textContent = isSelected ? "Editing" : "Edit";
      editBtn.addEventListener("click", () => {
        selectedTrackId = track.id;
        selectedClipId = track.clips[0] ? track.clips[0].id : null;
        if (state) applyState(state);
      });

      const muteBtn = document.createElement("button");
      muteBtn.type = "button";
      muteBtn.className = `btn btn-compact${track.mute ? " btn-primary" : ""}`;
      muteBtn.textContent = track.mute ? "Muted" : "Mute";
      muteBtn.addEventListener("click", async () => {
        try {
          const data = await api("/api/commands/mix", {
            method: "POST",
            body: JSON.stringify({ track_id: track.id, mute: !track.mute }),
          });
          applyState(data);
        } catch (err) {
          setStatus(`Mute error: ${err.message}`);
        }
      });

      const soloBtn = document.createElement("button");
      soloBtn.type = "button";
      soloBtn.className = `btn btn-compact${track.solo ? " btn-warn" : ""}`;
      soloBtn.textContent = track.solo ? "Soloed" : "Solo";
      soloBtn.addEventListener("click", async () => {
        try {
          const data = await api("/api/commands/mix", {
            method: "POST",
            body: JSON.stringify({ track_id: track.id, solo: !track.solo }),
          });
          applyState(data);
        } catch (err) {
          setStatus(`Solo error: ${err.message}`);
        }
      });

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "btn btn-compact btn-danger";
      removeBtn.textContent = "Del";
      removeBtn.title = `Remove ${track.name}`;
      removeBtn.addEventListener("click", async () => {
        try {
          const data = await api("/api/commands/tracks/remove", {
            method: "POST",
            body: JSON.stringify({ track_id: track.id }),
          });
          applyState(data);
          setStatus(`Removed track ${track.name}`);
        } catch (err) {
          setStatus(`Remove track error: ${err.message}`);
        }
      });

      btns.append(editBtn, muteBtn, soloBtn, removeBtn);
      topRow.append(identity, btns);

      const controlsRow = document.createElement("div");
      controlsRow.className = "track-row-controls";

      const volWrap = document.createElement("div");
      volWrap.className = "slider-field";
      const volLbl = document.createElement("span");
      volLbl.className = "slider-label";
      volLbl.textContent = "VOL";
      const volSlider = document.createElement("input");
      volSlider.type = "range";
      volSlider.min = "-36";
      volSlider.max = "6";
      volSlider.step = "0.5";
      volSlider.value = String(track.volume_db);
      const volVal = document.createElement("span");
      volVal.className = "mono-val";
      volVal.textContent = `${track.volume_db.toFixed(1)} dB`;
      volSlider.addEventListener("input", () => {
        volVal.textContent = `${parseFloat(volSlider.value).toFixed(1)} dB`;
      });
      volSlider.addEventListener("change", async () => {
        try {
          const data = await api("/api/commands/mix", {
            method: "POST",
            body: JSON.stringify({ track_id: track.id, volume_db: parseFloat(volSlider.value) }),
          });
          applyState(data);
          setStatus(`Updated ${track.name} gain to ${volSlider.value} dB`);
        } catch (err) {
          setStatus(`Mix error: ${err.message}`);
        }
      });
      volWrap.append(volLbl, volSlider, volVal);

      const panWrap = document.createElement("div");
      panWrap.className = "slider-field";
      const panLbl = document.createElement("span");
      panLbl.className = "slider-label";
      panLbl.textContent = "PAN";
      const panSlider = document.createElement("input");
      panSlider.type = "range";
      panSlider.min = "-1";
      panSlider.max = "1";
      panSlider.step = "0.05";
      panSlider.value = String(track.pan);
      const panVal = document.createElement("span");
      panVal.className = "mono-val";
      const fmtPan = (p) => (Math.abs(p) < 0.02 ? "C" : p < 0 ? `L${Math.round(-p * 100)}` : `R${Math.round(p * 100)}`);
      panVal.textContent = fmtPan(track.pan);
      panSlider.addEventListener("input", () => {
        panVal.textContent = fmtPan(parseFloat(panSlider.value));
      });
      panSlider.addEventListener("change", async () => {
        try {
          const data = await api("/api/commands/mix", {
            method: "POST",
            body: JSON.stringify({ track_id: track.id, pan: parseFloat(panSlider.value) }),
          });
          applyState(data);
          setStatus(`Updated ${track.name} pan to ${panVal.textContent}`);
        } catch (err) {
          setStatus(`Pan error: ${err.message}`);
        }
      });
      panWrap.append(panLbl, panSlider, panVal);

      const fxBadge = document.createElement("span");
      fxBadge.className = "meta";
      fxBadge.textContent = `${track.fx_chain.length} FX · ${track.clips.length} clip(s)`;

      controlsRow.append(volWrap, panWrap, fxBadge);
      strip.append(topRow, controlsRow);
      container.appendChild(strip);
    });
  }

  function renderFxRack(track) {
    const label = el("fxTrackLabel");
    const list = el("fxList");
    const addBtn = el("btnAddFx");
    list.innerHTML = "";

    if (!track) {
      label.textContent = "No track selected";
      addBtn.disabled = true;
      list.innerHTML = '<div class="meta">Add or select a track to configure insert FX.</div>';
      return;
    }

    label.textContent = `${track.name} (${track.instrument})`;
    addBtn.disabled = false;

    const chain = track.fx_chain || [];
    if (chain.length === 0) {
      list.innerHTML = '<div class="meta">No insert effects on this track. Pick one above and click "+ Add FX".</div>';
      return;
    }

    chain.forEach((fx, fxIndex) => {
      const card = document.createElement("div");
      card.className = `fx-card${fx.bypass ? " bypassed" : ""}`;
      card.dataset.fxIndex = String(fxIndex);

      const head = document.createElement("div");
      head.className = "fx-card-head";

      const title = document.createElement("span");
      title.className = "fx-title";
      title.textContent = `${fxIndex + 1}. ${fx.effect_type}${fx.bypass ? " (BYPASSED)" : ""}`;

      const actions = document.createElement("div");
      actions.className = "track-btns";

      const bypassBtn = document.createElement("button");
      bypassBtn.type = "button";
      bypassBtn.className = `btn btn-compact${fx.bypass ? "" : " btn-toggle active"}`;
      bypassBtn.textContent = fx.bypass ? "Bypassed" : "Active";
      bypassBtn.addEventListener("click", async () => {
        try {
          const data = await api("/api/commands/fx/update", {
            method: "POST",
            body: JSON.stringify({ track_id: track.id, fx_index: fxIndex, bypass: !fx.bypass }),
          });
          applyState(data);
        } catch (err) {
          setStatus(`FX bypass error: ${err.message}`);
        }
      });

      const upBtn = document.createElement("button");
      upBtn.type = "button";
      upBtn.className = "btn btn-compact";
      upBtn.textContent = "↑";
      upBtn.disabled = fxIndex === 0;
      upBtn.addEventListener("click", async () => {
        try {
          const data = await api("/api/commands/fx/move", {
            method: "POST",
            body: JSON.stringify({ track_id: track.id, from_index: fxIndex, to_index: fxIndex - 1 }),
          });
          applyState(data);
        } catch (err) {
          setStatus(`FX move error: ${err.message}`);
        }
      });

      const downBtn = document.createElement("button");
      downBtn.type = "button";
      downBtn.className = "btn btn-compact";
      downBtn.textContent = "↓";
      downBtn.disabled = fxIndex === chain.length - 1;
      downBtn.addEventListener("click", async () => {
        try {
          const data = await api("/api/commands/fx/move", {
            method: "POST",
            body: JSON.stringify({ track_id: track.id, from_index: fxIndex, to_index: fxIndex + 1 }),
          });
          applyState(data);
        } catch (err) {
          setStatus(`FX move error: ${err.message}`);
        }
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-compact btn-danger";
      delBtn.textContent = "×";
      delBtn.title = "Remove effect";
      delBtn.addEventListener("click", async () => {
        try {
          const data = await api("/api/commands/fx/remove", {
            method: "POST",
            body: JSON.stringify({ track_id: track.id, fx_index: fxIndex }),
          });
          applyState(data);
          setStatus(`Removed ${fx.effect_type} from ${track.name}`);
        } catch (err) {
          setStatus(`FX remove error: ${err.message}`);
        }
      });

      actions.append(bypassBtn, upBtn, downBtn, delBtn);
      head.append(title, actions);
      card.appendChild(head);

      const metaMap = FX_PARAM_META[fx.effect_type] || {};
      const defaults = capabilities.default_effect_params[fx.effect_type] || {};
      const paramKeys = Array.from(new Set([...Object.keys(defaults), ...Object.keys(fx.params || {})]));

      if (paramKeys.length > 0) {
        const paramsGrid = document.createElement("div");
        paramsGrid.className = "fx-params-grid";

        paramKeys.forEach((key) => {
          const rawVal = fx.params && fx.params[key] !== undefined ? fx.params[key] : defaults[key] || 0;
          const spec = metaMap[key] || {
            label: key,
            min: Math.min(0, rawVal - 10),
            max: Math.max(10, rawVal + 10),
            step: 0.1,
            unit: "",
          };

          const row = document.createElement("div");
          row.className = "fx-param-row";

          const lbl = document.createElement("label");
          lbl.textContent = spec.label;

          const slider = document.createElement("input");
          slider.type = "range";
          slider.min = String(spec.min);
          slider.max = String(spec.max);
          slider.step = String(spec.step);
          slider.value = String(rawVal);

          const readout = document.createElement("span");
          readout.className = "mono-val";
          const fmtVal = (v) => `${Number(v).toFixed(spec.step >= 1 ? 0 : 2)}${spec.unit ? ` ${spec.unit}` : ""}`;
          readout.textContent = fmtVal(rawVal);

          slider.addEventListener("input", () => {
            readout.textContent = fmtVal(parseFloat(slider.value));
          });
          slider.addEventListener("change", async () => {
            try {
              const data = await api("/api/commands/fx/update", {
                method: "POST",
                body: JSON.stringify({
                  track_id: track.id,
                  fx_index: fxIndex,
                  params: { [key]: parseFloat(slider.value) },
                }),
              });
              applyState(data);
              setStatus(`Updated ${fx.effect_type}.${key} = ${slider.value}`);
            } catch (err) {
              setStatus(`FX param error: ${err.message}`);
            }
          });

          row.append(lbl, slider, readout);
          paramsGrid.appendChild(row);
        });
        card.appendChild(paramsGrid);
      }

      list.appendChild(card);
    });
  }

  function syncPianoRollControls(project, track, clip) {
    const trSel = el("prTrackSelect");
    const clSel = el("prClipSelect");
    trSel.innerHTML = "";
    clSel.innerHTML = "";

    const tracks = project.tracks || [];
    if (tracks.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No tracks";
      trSel.appendChild(opt);
      trSel.disabled = true;
    } else {
      trSel.disabled = false;
      tracks.forEach((t) => {
        const opt = document.createElement("option");
        opt.value = t.id;
        opt.textContent = `${t.name} (${t.instrument})`;
        if (track && t.id === track.id) opt.selected = true;
        trSel.appendChild(opt);
      });
    }

    const clips = track ? track.clips || [] : [];
    if (clips.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No clips";
      clSel.appendChild(opt);
      clSel.disabled = true;
    } else {
      clSel.disabled = false;
      clips.forEach((c) => {
        const opt = document.createElement("option");
        opt.value = c.id;
        opt.textContent = `${c.name} (${c.notes.length}n)`;
        if (clip && c.id === clip.id) opt.selected = true;
        clSel.appendChild(opt);
      });
    }

    const hasTrack = Boolean(track);
    const hasClip = Boolean(clip);
    el("btnAddClip").disabled = !hasTrack;
    el("btnRemoveClip").disabled = !hasClip;
    el("prClipLength").disabled = !hasClip;
    el("btnQuantize").disabled = !hasClip;
    el("btnHumanize").disabled = !hasClip;
    el("btnOctaveDown").disabled = !hasClip;
    el("btnOctaveUp").disabled = !hasClip;
    el("btnClearNotes").disabled = !hasClip;

    if (clip) {
      const lenStr = String(clip.length_beats);
      const lenSel = el("prClipLength");
      if (!Array.from(lenSel.options).some((o) => o.value === lenStr)) {
        const customOpt = document.createElement("option");
        customOpt.value = lenStr;
        customOpt.textContent = `${clip.length_beats} beats`;
        lenSel.appendChild(customOpt);
      }
      lenSel.value = lenStr;
    }

    const rootKey = String(project.key_root || "A").trim().toUpperCase();
    const rootSemitone = ROOT_TO_SEMITONE[rootKey] ?? 9;
    const scaleIntervals = SCALE_INTERVALS[project.scale] || SCALE_INTERVALS.natural_minor;

    pianoRoll.setContext({
      project,
      track,
      clip,
      scaleIntervals,
      rootSemitone,
    });
  }

  function applyState(data) {
    state = data;
    const project = data.project;

    const track = getSelectedTrack(project);
    selectedTrackId = track ? track.id : null;
    const clip = getSelectedClip(track);
    selectedClipId = clip ? clip.id : null;

    el("projectMeta").textContent =
      `${project.name} · ${project.bpm.toFixed(1)} BPM · ${project.key_root} ${project.scale} · ${project.tracks.length} tracks`;
    el("btnUndo").disabled = !data.can_undo;
    el("btnRedo").disabled = !data.can_redo;
    el("historyText").textContent = `History: ${(data.history || []).length} commands`;

    syncProjectControls(project);
    renderTimeline(project);
    renderMixer(project);
    renderFxRack(track);
    syncPianoRollControls(project, track, clip);
  }

  async function refresh() {
    try {
      const caps = await api("/api/capabilities");
      capabilities = caps;
      syncCapabilityControls();
    } catch {
      syncCapabilityControls();
    }
    const data = await api("/api/project");
    applyState(data);
  }

  async function applyTempo(bpmVal) {
    const parsed = parseFloat(bpmVal);
    if (!Number.isFinite(parsed)) return;
    const clamped = Math.max(20, Math.min(300, parsed));
    try {
      const data = await api("/api/commands/tempo", {
        method: "POST",
        body: JSON.stringify({ bpm: clamped }),
      });
      applyState(data);
      setStatus(`Tempo set to ${clamped.toFixed(1)} BPM`);
    } catch (err) {
      setStatus(`Tempo error: ${err.message}`);
    }
  }

  function stopPlayheadLoop() {
    if (rafId !== null) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }
    playheadBeat = null;
    pianoRoll.setPlayheadBeat(null);
    if (state) renderTimeline(state.project);
  }

  function startPlayheadLoop(bpm) {
    if (rafId !== null) cancelAnimationFrame(rafId);
    const tick = () => {
      if (!activeSource || !audioCtx) {
        stopPlayheadLoop();
        return;
      }
      const elapsed = Math.max(0, audioCtx.currentTime - playbackStartCtxTime);
      if (elapsed > playbackDurationSec + 0.05) {
        stopPlayheadLoop();
        return;
      }
      playheadBeat = elapsed * (bpm / 60.0);
      pianoRoll.setPlayheadBeat(playheadBeat);
      if (state) renderTimeline(state.project);
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
  }

  // Timeline click selection
  el("timelineCanvas").addEventListener("click", (evt) => {
    if (!state || !state.project) return;
    const rect = el("timelineCanvas").getBoundingClientRect();
    const x = evt.clientX - rect.left;
    const y = evt.clientY - rect.top;
    const clipHit = timelineHitTargets.find(
      (t) => t.type === "clip" && x >= t.x && x <= t.x + t.w && y >= t.y && y <= t.y + t.h
    );
    const hit =
      clipHit ||
      timelineHitTargets.find((t) => x >= t.x && x <= t.x + t.w && y >= t.y && y <= t.y + t.h);
    if (hit) {
      selectedTrackId = hit.trackId;
      selectedClipId = hit.clipId;
      applyState(state);
      setStatus(`Selected track ${hit.trackId}${hit.clipId ? ` / ${hit.clipId}` : ""}`);
    }
  });

  // Topbar project/tempo listeners
  el("bpmInput").addEventListener("change", () => applyTempo(el("bpmInput").value));
  el("bpmInput").addEventListener("keydown", (evt) => {
    if (evt.key === "Enter") {
      applyTempo(el("bpmInput").value);
      el("bpmInput").blur();
    }
  });
  el("btnBpmDown").addEventListener("click", () => {
    const next = Math.max(20, (state ? state.project.bpm : 120) - 1);
    applyTempo(next);
  });
  el("btnBpmUp").addEventListener("click", () => {
    const next = Math.min(300, (state ? state.project.bpm : 120) + 1);
    applyTempo(next);
  });

  el("keyRootSelect").addEventListener("change", async () => {
    try {
      const data = await api("/api/commands/project", {
        method: "POST",
        body: JSON.stringify({ key_root: el("keyRootSelect").value }),
      });
      applyState(data);
      setStatus(`Key root set to ${el("keyRootSelect").value}`);
    } catch (err) {
      setStatus(`Key update error: ${err.message}`);
    }
  });

  el("scaleSelect").addEventListener("change", async () => {
    try {
      const data = await api("/api/commands/project", {
        method: "POST",
        body: JSON.stringify({ scale: el("scaleSelect").value }),
      });
      applyState(data);
      setStatus(`Scale set to ${el("scaleSelect").value}`);
    } catch (err) {
      setStatus(`Scale update error: ${err.message}`);
    }
  });

  el("masterVolSlider").addEventListener("input", () => {
    el("masterVolValue").textContent = `${parseFloat(el("masterVolSlider").value).toFixed(1)} dB`;
  });
  el("masterVolSlider").addEventListener("change", async () => {
    try {
      const val = parseFloat(el("masterVolSlider").value);
      const data = await api("/api/commands/project", {
        method: "POST",
        body: JSON.stringify({ master_volume_db: val }),
      });
      applyState(data);
      setStatus(`Master volume set to ${val.toFixed(1)} dB`);
    } catch (err) {
      setStatus(`Master gain error: ${err.message}`);
    }
  });

  // Track & FX creation
  el("btnAddTrack").addEventListener("click", async () => {
    const nameInput = el("newTrackName");
    const name = nameInput.value.trim() || `Track ${(state ? state.project.tracks.length : 0) + 1}`;
    const instrument = el("newTrackInstrument").value || "poly_saw";
    try {
      const data = await api("/api/commands/tracks/add", {
        method: "POST",
        body: JSON.stringify({
          name,
          instrument,
          create_default_clip: true,
          clip_length_beats: 16,
        }),
      });
      selectedTrackId = data.track_id;
      const newTrack = (data.project.tracks || []).find((t) => t.id === selectedTrackId);
      selectedClipId = newTrack && newTrack.clips[0] ? newTrack.clips[0].id : null;
      nameInput.value = "";
      applyState(data);
      setStatus(`Added track ${name} (${instrument})`);
    } catch (err) {
      setStatus(`Add track error: ${err.message}`);
    }
  });

  el("btnAddFx").addEventListener("click", async () => {
    if (!selectedTrackId) return;
    const effectType = el("fxTypeSelect").value;
    try {
      const data = await api("/api/commands/fx/add", {
        method: "POST",
        body: JSON.stringify({ track_id: selectedTrackId, effect_type: effectType }),
      });
      applyState(data);
      setStatus(`Added ${effectType} to ${selectedTrackId}`);
    } catch (err) {
      setStatus(`Add FX error: ${err.message}`);
    }
  });

  // Piano Roll toolbar controls
  el("prTrackSelect").addEventListener("change", () => {
    selectedTrackId = el("prTrackSelect").value || null;
    const track = state ? getSelectedTrack(state.project) : null;
    selectedClipId = track && track.clips[0] ? track.clips[0].id : null;
    if (state) applyState(state);
  });

  el("prClipSelect").addEventListener("change", () => {
    selectedClipId = el("prClipSelect").value || null;
    if (state) applyState(state);
  });

  el("btnAddClip").addEventListener("click", async () => {
    if (!selectedTrackId || !state) return;
    const track = getSelectedTrack(state.project);
    const startBeat = (track && track.clips.length > 0)
      ? Math.max(...track.clips.map((c) => c.start_beat + c.length_beats))
      : 0;
    const lenBeats = parseFloat(el("prClipLength").value) || 16;
    try {
      const data = await api("/api/commands/clips/add", {
        method: "POST",
        body: JSON.stringify({
          track_id: selectedTrackId,
          start_beat: startBeat,
          length_beats: lenBeats,
        }),
      });
      selectedClipId = data.clip_id;
      applyState(data);
      setStatus(`Added clip ${data.clip_id}`);
    } catch (err) {
      setStatus(`Add clip error: ${err.message}`);
    }
  });

  el("btnRemoveClip").addEventListener("click", async () => {
    if (!selectedTrackId || !selectedClipId) return;
    try {
      const data = await api("/api/commands/clips/remove", {
        method: "POST",
        body: JSON.stringify({ track_id: selectedTrackId, clip_id: selectedClipId }),
      });
      selectedClipId = null;
      applyState(data);
      setStatus(`Removed clip`);
    } catch (err) {
      setStatus(`Remove clip error: ${err.message}`);
    }
  });

  el("prClipLength").addEventListener("change", async () => {
    if (!selectedTrackId || !selectedClipId) return;
    const lengthBeats = parseFloat(el("prClipLength").value);
    try {
      const data = await api("/api/commands/clips/update", {
        method: "POST",
        body: JSON.stringify({
          track_id: selectedTrackId,
          clip_id: selectedClipId,
          length_beats: lengthBeats,
        }),
      });
      applyState(data);
      setStatus(`Clip length set to ${lengthBeats} beats`);
    } catch (err) {
      setStatus(`Clip length error: ${err.message}`);
    }
  });

  el("prSnapSelect").addEventListener("change", () => {
    pianoRoll.setSnap(parseFloat(el("prSnapSelect").value));
  });

  el("prDurSelect").addEventListener("change", () => {
    pianoRoll.setDefaultDuration(el("prDurSelect").value);
  });

  el("btnScaleGuide").addEventListener("click", () => {
    const active = el("btnScaleGuide").classList.toggle("active");
    pianoRoll.setScaleGuide(active);
  });

  el("btnAudition").addEventListener("click", () => {
    const active = el("btnAudition").classList.toggle("active");
    pianoRoll.setAudition(active);
  });

  el("btnZoomOutX").addEventListener("click", () => pianoRoll.zoomX(0.8));
  el("btnZoomInX").addEventListener("click", () => pianoRoll.zoomX(1.25));
  el("btnZoomOutY").addEventListener("click", () => pianoRoll.zoomY(0.85));
  el("btnZoomInY").addEventListener("click", () => pianoRoll.zoomY(1.18));

  async function runClipTransform(payload, label) {
    if (!selectedTrackId || !selectedClipId) return;
    try {
      const data = await api("/api/commands/clips/transform", {
        method: "POST",
        body: JSON.stringify({ track_id: selectedTrackId, clip_id: selectedClipId, ...payload }),
      });
      applyState(data);
      setStatus(`${label}: ${data.executed}`);
    } catch (err) {
      setStatus(`${label} error: ${err.message}`);
    }
  }

  el("btnQuantize").addEventListener("click", () => {
    const grid = parseFloat(el("prSnapSelect").value) || 0.25;
    runClipTransform({ operation: "quantize", grid_beats: grid }, "Quantized");
  });

  el("btnHumanize").addEventListener("click", () => {
    runClipTransform({ operation: "humanize" }, "Humanized");
  });

  el("btnOctaveDown").addEventListener("click", () => {
    runClipTransform({ operation: "transpose", semitones: -12 }, "Transposed -12");
  });

  el("btnOctaveUp").addEventListener("click", () => {
    runClipTransform({ operation: "transpose", semitones: 12 }, "Transposed +12");
  });

  el("btnClearNotes").addEventListener("click", async () => {
    if (!selectedTrackId || !selectedClipId) return;
    try {
      const data = await api("/api/commands/clips/notes", {
        method: "POST",
        body: JSON.stringify({ track_id: selectedTrackId, clip_id: selectedClipId, notes: [] }),
      });
      applyState(data);
      setStatus(`Cleared notes in ${selectedClipId}`);
    } catch (err) {
      setStatus(`Clear notes error: ${err.message}`);
    }
  });

  // Seed / Undo / Redo / Transport / Analyze / Copilot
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

  async function doUndo() {
    try {
      const data = await api("/api/undo", { method: "POST", body: "{}" });
      applyState(data);
      setStatus(data.changed ? "Undid last command" : "Nothing to undo");
    } catch (err) {
      setStatus(`Undo error: ${err.message}`);
    }
  }

  async function doRedo() {
    try {
      const data = await api("/api/redo", { method: "POST", body: "{}" });
      applyState(data);
      setStatus(data.changed ? "Redid command" : "Nothing to redo");
    } catch (err) {
      setStatus(`Redo error: ${err.message}`);
    }
  }

  el("btnUndo").addEventListener("click", doUndo);
  el("btnRedo").addEventListener("click", doRedo);

  el("btnPlay").addEventListener("click", async () => {
    try {
      setStatus("Rendering WAV on server...");
      if (activeSource) {
        activeSource.stop();
        activeSource = null;
      }
      const ctx = ensureAudioContext();
      if (!ctx) throw new Error("Web Audio API not supported");
      if (ctx.state === "suspended") {
        await ctx.resume();
      }
      const resp = await fetch("/api/render.wav");
      const arrBuf = await resp.arrayBuffer();
      const decoded = await ctx.decodeAudioData(arrBuf);
      const src = ctx.createBufferSource();
      src.buffer = decoded;
      src.connect(ctx.destination);
      playbackStartCtxTime = ctx.currentTime;
      playbackDurationSec = decoded.duration;
      src.start(0);
      activeSource = src;
      startPlayheadLoop(state ? state.project.bpm : 120);
      setStatus("Playing rendered master buffer");
      src.onended = () => {
        if (activeSource === src) {
          activeSource = null;
          stopPlayheadLoop();
          setStatus("Playback finished");
        }
      };
    } catch (err) {
      stopPlayheadLoop();
      setStatus(`Playback error: ${err.message}`);
    }
  });

  el("btnStop").addEventListener("click", () => {
    if (activeSource) {
      activeSource.stop();
      activeSource = null;
      stopPlayheadLoop();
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

  // Global keyboard shortcuts (ignored inside text/form inputs)
  window.addEventListener("keydown", (evt) => {
    const tag = evt.target && evt.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
      return;
    }
    const mod = evt.ctrlKey || evt.metaKey;
    if (mod && evt.key.toLowerCase() === "z" && !evt.shiftKey) {
      evt.preventDefault();
      doUndo();
      return;
    }
    if ((mod && evt.key.toLowerCase() === "y") || (mod && evt.shiftKey && evt.key.toLowerCase() === "z")) {
      evt.preventDefault();
      doRedo();
      return;
    }
    if (evt.key === "Delete" || evt.key === "Backspace") {
      if (pianoRoll.getSelectedCount() > 0) {
        evt.preventDefault();
        pianoRoll.deleteSelectedNotes();
      }
      return;
    }
    if (pianoRoll.getSelectedCount() > 0) {
      if (evt.key === "ArrowUp") {
        evt.preventDefault();
        pianoRoll.nudgeSelected(evt.shiftKey ? 12 : 1, 0);
      } else if (evt.key === "ArrowDown") {
        evt.preventDefault();
        pianoRoll.nudgeSelected(evt.shiftKey ? -12 : -1, 0);
      } else if (evt.key === "ArrowLeft") {
        evt.preventDefault();
        const snap = parseFloat(el("prSnapSelect").value) || 0.25;
        pianoRoll.nudgeSelected(0, -snap);
      } else if (evt.key === "ArrowRight") {
        evt.preventDefault();
        const snap = parseFloat(el("prSnapSelect").value) || 0.25;
        pianoRoll.nudgeSelected(0, snap);
      }
    }
  });

  window.addEventListener("resize", () => {
    if (state) renderTimeline(state.project);
  });

  refresh().catch((err) => setStatus(`Init error: ${err.message}`));
})();
