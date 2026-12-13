(() => {
  const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
  const BLACK_PC = new Set([1, 3, 6, 8, 10]);
  const DRUM_LABELS = {
    35: "35 Kick 2",
    36: "36 Kick",
    37: "37 Rim",
    38: "38 Snare",
    39: "39 Clap",
    40: "40 E-Snare",
    41: "41 Low Tom",
    42: "42 C-Hat",
    43: "43 Tom",
    44: "44 P-Hat",
    46: "46 O-Hat",
    49: "49 Crash",
    51: "51 Ride",
  };

  function roundBeat(val) {
    return Math.round(val * 10000) / 10000;
  }

  function formatNoteName(pitch) {
    const p = Math.max(0, Math.min(127, Math.round(pitch)));
    const oct = Math.floor(p / 12) - 1;
    return `${NOTE_NAMES[p % 12]}${oct}`;
  }

  function midiToHz(pitch) {
    return 440.0 * Math.pow(2.0, (pitch - 69.0) / 12.0);
  }

  class PianoRollEditor {
    constructor(options) {
      this.canvas = options.canvas;
      this.ctx = this.canvas.getContext("2d");
      this.onCommitNotes = options.onCommitNotes || (() => {});
      this.onHoverInfo = options.onHoverInfo || (() => {});
      this.getAudioContext = options.getAudioContext || (() => null);

      this.RULER_H = 26;
      this.KEYS_W = 72;
      this.VEL_H = 68;

      this.project = null;
      this.track = null;
      this.clip = null;
      this.notes = [];
      this.scaleSet = new Set([0, 2, 3, 5, 7, 8, 10]);
      this.rootSemitone = 9;

      this.minPitch = 24;
      this.maxPitch = 96;
      this.rowH = 18;
      this.beatW = 56;
      this.scrollX = 0;
      this.scrollY = 0;

      this.snapBeats = 0.25;
      this.defaultDurMode = "grid";
      this.scaleGuide = true;
      this.auditionEnabled = true;

      this.selectedIndices = new Set();
      this.activeKeyPitch = null;
      this.hoveredPitch = null;
      this.hoveredBeat = null;
      this.playheadBeat = null;

      this.lastClipKey = null;
      this.drag = null;
      this.cssWidth = 900;
      this.cssHeight = 380;

      this._bindEvents();
      this.resize();
    }

    _isDrums() {
      return Boolean(this.track && this.track.instrument === "drums");
    }

    _gridWidth() {
      return Math.max(80, this.cssWidth - this.KEYS_W);
    }

    _gridHeight() {
      return Math.max(80, this.cssHeight - this.RULER_H - this.VEL_H);
    }

    _totalRows() {
      return this.maxPitch - this.minPitch + 1;
    }

    _clampScroll() {
      const totalH = this._totalRows() * this.rowH;
      const maxSY = Math.max(0, totalH - this._gridHeight());
      this.scrollY = Math.max(0, Math.min(maxSY, this.scrollY));

      const clipBeats = this.clip ? Math.max(4, this.clip.length_beats) : 16;
      const totalW = Math.max(clipBeats * this.beatW + 40, this._gridWidth());
      const maxSX = Math.max(0, totalW - this._gridWidth());
      this.scrollX = Math.max(0, Math.min(maxSX, this.scrollX));
    }

    _centerVerticalScroll() {
      const gridH = this._gridHeight();
      let targetPitch = this._isDrums() ? 39 : 60;
      if (this.notes.length > 0) {
        const sortedPitches = this.notes.map((n) => n.pitch).sort((a, b) => a - b);
        targetPitch = sortedPitches[Math.floor(sortedPitches.length / 2)];
      }
      const rowFromTop = this.maxPitch - targetPitch;
      this.scrollY = rowFromTop * this.rowH - gridH * 0.5 + this.rowH * 0.5;
      this._clampScroll();
    }

    setContext({ project, track, clip, scaleIntervals, rootSemitone }) {
      this.project = project || null;
      this.track = track || null;
      this.clip = clip || null;
      this.notes = clip ? (clip.notes || []).map((n) => ({ ...n })) : [];

      if (Array.isArray(scaleIntervals) && typeof rootSemitone === "number") {
        this.rootSemitone = ((rootSemitone % 12) + 12) % 12;
        this.scaleSet = new Set(scaleIntervals.map((iv) => (this.rootSemitone + iv) % 12));
      }

      if (this._isDrums()) {
        let minP = 32;
        let maxP = 56;
        for (const n of this.notes) {
          if (n.pitch < minP) minP = n.pitch;
          if (n.pitch > maxP) maxP = n.pitch;
        }
        this.minPitch = Math.max(0, minP);
        this.maxPitch = Math.min(127, maxP);
      } else {
        let minP = 24;
        let maxP = 96;
        for (const n of this.notes) {
          if (n.pitch < minP) minP = n.pitch;
          if (n.pitch > maxP) maxP = n.pitch;
        }
        this.minPitch = Math.max(0, minP);
        this.maxPitch = Math.min(127, maxP);
      }

      const clipKey = track && clip ? `${track.id}:${clip.id}` : null;
      if (clipKey !== this.lastClipKey) {
        this.lastClipKey = clipKey;
        this.selectedIndices.clear();
        this.scrollX = 0;
        this.rowH = this._isDrums() ? 22 : 18;
        this._centerVerticalScroll();
      } else {
        const nextSel = new Set();
        for (const idx of this.selectedIndices) {
          if (idx >= 0 && idx < this.notes.length) nextSel.add(idx);
        }
        this.selectedIndices = nextSel;
        this._clampScroll();
      }

      this._emitHover();
      this.render();
    }

    setSnap(beats) {
      this.snapBeats = Math.max(0.0625, Number(beats) || 0.25);
      this.render();
    }

    setDefaultDuration(mode) {
      this.defaultDurMode = mode;
    }

    setScaleGuide(enabled) {
      this.scaleGuide = Boolean(enabled);
      this.render();
    }

    setAudition(enabled) {
      this.auditionEnabled = Boolean(enabled);
    }

    zoomX(factor) {
      this.beatW = Math.max(24, Math.min(160, Math.round(this.beatW * factor)));
      this._clampScroll();
      this.render();
    }

    zoomY(factor) {
      this.rowH = Math.max(11, Math.min(34, Math.round(this.rowH * factor)));
      this._clampScroll();
      this.render();
    }

    setPlayheadBeat(beat) {
      this.playheadBeat = typeof beat === "number" && Number.isFinite(beat) ? beat : null;
      this.render();
    }

    getSelectedCount() {
      return this.selectedIndices.size;
    }

    deleteSelectedNotes() {
      if (!this.clip || this.selectedIndices.size === 0) return false;
      this.notes = this.notes.filter((_, idx) => !this.selectedIndices.has(idx));
      this.selectedIndices.clear();
      this._commit();
      this.render();
      return true;
    }

    nudgeSelected(dPitch, dBeat) {
      if (!this.clip || this.selectedIndices.size === 0) return false;
      const clipLen = this.clip.length_beats;
      let changed = false;
      for (const idx of this.selectedIndices) {
        const note = this.notes[idx];
        if (!note) continue;
        const nextPitch = Math.max(0, Math.min(127, note.pitch + dPitch));
        const maxStart = Math.max(0, clipLen - 0.0625);
        const nextStart = Math.max(0, Math.min(maxStart, roundBeat(note.start_beat + dBeat)));
        if (nextPitch !== note.pitch || nextStart !== note.start_beat) {
          note.pitch = nextPitch;
          note.start_beat = nextStart;
          changed = true;
        }
      }
      if (changed) {
        this._commit();
        this.render();
      }
      return changed;
    }

    resize() {
      const parent = this.canvas.parentElement;
      if (!parent) return;
      const rect = parent.getBoundingClientRect();
      const w = Math.max(320, Math.floor(rect.width));
      const h = Math.max(260, Math.floor(rect.height));
      const dpr = window.devicePixelRatio || 1;
      this.cssWidth = w;
      this.cssHeight = h;
      this.canvas.width = Math.floor(w * dpr);
      this.canvas.height = Math.floor(h * dpr);
      this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      this._clampScroll();
      this.render();
    }

    _pitchToY(pitch) {
      return this.RULER_H + (this.maxPitch - pitch) * this.rowH - this.scrollY;
    }

    _yToPitch(y) {
      const row = Math.floor((y - this.RULER_H + this.scrollY) / this.rowH);
      return Math.max(this.minPitch, Math.min(this.maxPitch, this.maxPitch - row));
    }

    _beatToX(beat) {
      return this.KEYS_W + beat * this.beatW - this.scrollX;
    }

    _xToBeat(x) {
      return (x - this.KEYS_W + this.scrollX) / this.beatW;
    }

    _defaultDuration() {
      if (this.defaultDurMode === "grid") return this.snapBeats;
      const parsed = Number(this.defaultDurMode);
      return Number.isFinite(parsed) && parsed > 0 ? parsed : this.snapBeats;
    }

    _audition(pitch) {
      if (!this.auditionEnabled) return;
      let ctx;
      try {
        ctx = this.getAudioContext();
      } catch {
        return;
      }
      if (!ctx) return;
      if (ctx.state === "suspended") {
        ctx.resume().catch(() => {});
      }

      const now = ctx.currentTime;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      if (this._isDrums()) {
        osc.type = pitch <= 37 ? "sine" : "triangle";
        const baseFreq = pitch <= 37 ? 130 : pitch <= 40 ? 220 : 620;
        osc.frequency.setValueAtTime(baseFreq, now);
        osc.frequency.exponentialRampToValueAtTime(Math.max(45, baseFreq * 0.45), now + 0.09);
        gain.gain.setValueAtTime(0.2, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.12);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now);
        osc.stop(now + 0.13);
      } else {
        const inst = this.track ? this.track.instrument : "poly_saw";
        osc.type = inst === "sub_bass" || inst === "sine_keys" ? "sine" : inst === "pluck_square" ? "square" : "triangle";
        osc.frequency.setValueAtTime(midiToHz(pitch), now);
        gain.gain.setValueAtTime(0.14, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.19);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now);
        osc.stop(now + 0.2);
      }
    }

    _hitTestNote(x, y) {
      for (let i = this.notes.length - 1; i >= 0; i -= 1) {
        const n = this.notes[i];
        const nx = this._beatToX(n.start_beat);
        const nw = Math.max(8, n.duration_beats * this.beatW);
        const ny = this._pitchToY(n.pitch);
        if (x >= nx && x <= nx + nw && y >= ny && y <= ny + this.rowH) {
          const isResize = x >= nx + nw - 7 && nw >= 12;
          return { index: i, isResize };
        }
      }
      return null;
    }

    _hitTestVelocityNote(x) {
      let bestIdx = -1;
      let bestDist = 14;
      for (let i = 0; i < this.notes.length; i += 1) {
        const nx = this._beatToX(this.notes[i].start_beat);
        const dist = Math.abs(nx - x);
        if (dist <= bestDist) {
          if (
            bestIdx === -1 ||
            dist < bestDist - 0.5 ||
            (this.selectedIndices.has(i) && !this.selectedIndices.has(bestIdx))
          ) {
            bestDist = dist;
            bestIdx = i;
          }
        }
      }
      return bestIdx;
    }

    _commit() {
      const sorted = this.notes
        .map((n) => ({
          pitch: Math.max(0, Math.min(127, Math.round(n.pitch))),
          start_beat: Math.max(0, roundBeat(n.start_beat)),
          duration_beats: Math.max(0.03125, roundBeat(n.duration_beats)),
          velocity: Math.max(1, Math.min(127, Math.round(n.velocity))),
        }))
        .sort((a, b) => a.start_beat - b.start_beat || a.pitch - b.pitch);
      this.notes = sorted;
      this.onCommitNotes(sorted);
    }

    _emitHover() {
      const pLabel =
        this.hoveredPitch !== null
          ? this._isDrums()
            ? DRUM_LABELS[this.hoveredPitch] || `Drum ${this.hoveredPitch}`
            : `${formatNoteName(this.hoveredPitch)} (${this.hoveredPitch})`
          : "--";
      const bLabel = this.hoveredBeat !== null ? this.hoveredBeat.toFixed(2) : "--";
      this.onHoverInfo({
        pitchLabel: pLabel,
        beatLabel: bLabel,
        selectedCount: this.selectedIndices.size,
      });
    }

    _canvasCoords(evt) {
      const rect = this.canvas.getBoundingClientRect();
      return {
        x: evt.clientX - rect.left,
        y: evt.clientY - rect.top,
      };
    }

    _bindEvents() {
      if (typeof ResizeObserver !== "undefined" && this.canvas.parentElement) {
        this._ro = new ResizeObserver(() => this.resize());
        this._ro.observe(this.canvas.parentElement);
      }
      window.addEventListener("resize", () => this.resize());

      this.canvas.addEventListener("contextmenu", (evt) => {
        evt.preventDefault();
      });

      this.canvas.addEventListener("pointerdown", (evt) => {
        if (!this.track || !this.clip) return;
        const { x, y } = this._canvasCoords(evt);
        const gridH = this._gridHeight();
        const velTop = this.RULER_H + gridH;

        // 1. Piano keys column
        if (x < this.KEYS_W && y >= this.RULER_H && y < velTop) {
          if (evt.button === 0) {
            const pitch = this._yToPitch(y);
            this.activeKeyPitch = pitch;
            this._audition(pitch);
            this.render();
          }
          return;
        }

        // 2. Main note grid
        if (x >= this.KEYS_W && y >= this.RULER_H && y < velTop) {
          const hit = this._hitTestNote(x, y);

          // Right-click deletes hovered note immediately
          if (evt.button === 2) {
            if (hit) {
              this.notes.splice(hit.index, 1);
              this.selectedIndices.clear();
              this._commit();
              this._emitHover();
              this.render();
            }
            return;
          }

          if (evt.button !== 0) return;

          if (hit) {
            if (evt.shiftKey) {
              if (this.selectedIndices.has(hit.index)) {
                this.selectedIndices.delete(hit.index);
              } else {
                this.selectedIndices.add(hit.index);
              }
            } else if (!this.selectedIndices.has(hit.index)) {
              this.selectedIndices = new Set([hit.index]);
            }

            const anchor = this.notes[hit.index];
            this._audition(anchor.pitch);
            const snapshot = this.notes.map((n) => ({ ...n }));
            this.canvas.setPointerCapture(evt.pointerId);
            this.drag = {
              mode: hit.isResize ? "resize" : "move",
              anchorIndex: hit.index,
              startX: x,
              startY: y,
              startBeat: this._xToBeat(x),
              startPitch: this._yToPitch(y),
              lastAuditionPitch: anchor.pitch,
              snapshot,
              dirty: false,
            };
            this._emitHover();
            this.render();
            return;
          }

          // Click empty cell -> create note & allow drag-to-stretch duration
          const rawBeat = Math.max(0, this._xToBeat(x));
          const minDur = Math.min(0.125, this.snapBeats);
          const maxStart = Math.max(0, this.clip.length_beats - minDur);
          const snappedStart = Math.max(
            0,
            Math.min(maxStart, roundBeat(Math.floor(rawBeat / this.snapBeats) * this.snapBeats))
          );
          const pitch = this._yToPitch(y);
          const initDur = Math.max(
            minDur,
            Math.min(this._defaultDuration(), Math.max(minDur, this.clip.length_beats - snappedStart))
          );

          const newNote = {
            pitch,
            start_beat: snappedStart,
            duration_beats: roundBeat(initDur),
            velocity: 100,
          };
          this.notes.push(newNote);
          const newIdx = this.notes.length - 1;
          this.selectedIndices = new Set([newIdx]);
          this._audition(pitch);
          this.canvas.setPointerCapture(evt.pointerId);
          this.drag = {
            mode: "create",
            anchorIndex: newIdx,
            startBeat: snappedStart,
            minDur,
            dirty: true,
          };
          this._emitHover();
          this.render();
          return;
        }

        // 3. Velocity lane
        if (x >= this.KEYS_W && y >= velTop && y <= this.cssHeight && evt.button === 0) {
          const hitVelIdx = this._hitTestVelocityNote(x);
          if (hitVelIdx === -1) return;
          this.canvas.setPointerCapture(evt.pointerId);
          this.drag = {
            mode: "velocity",
            dirty: true,
          };
          this._applyVelocityDrag(x, y, velTop);
          this.render();
        }
      });

      this.canvas.addEventListener("pointermove", (evt) => {
        if (!this.track || !this.clip) return;
        const { x, y } = this._canvasCoords(evt);
        const gridH = this._gridHeight();
        const velTop = this.RULER_H + gridH;

        if (x >= this.KEYS_W && y >= this.RULER_H && y < velTop) {
          this.hoveredPitch = this._yToPitch(y);
          this.hoveredBeat = Math.max(0, this._xToBeat(x));
        } else {
          this.hoveredPitch = null;
          this.hoveredBeat = x >= this.KEYS_W ? Math.max(0, this._xToBeat(x)) : null;
        }
        this._emitHover();

        if (!this.drag) {
          if (x >= this.KEYS_W && y >= this.RULER_H && y < velTop) {
            const hit = this._hitTestNote(x, y);
            this.canvas.style.cursor = hit ? (hit.isResize ? "ew-resize" : "grab") : "crosshair";
          } else if (x >= this.KEYS_W && y >= velTop) {
            this.canvas.style.cursor = "ns-resize";
          } else if (x < this.KEYS_W && y >= this.RULER_H && y < velTop) {
            this.canvas.style.cursor = "pointer";
          } else {
            this.canvas.style.cursor = "default";
          }
          return;
        }

        const clipLen = this.clip.length_beats;

        if (this.drag.mode === "create") {
          const curBeat = this._xToBeat(x);
          const targetEnd = Math.ceil(curBeat / this.snapBeats) * this.snapBeats;
          const note = this.notes[this.drag.anchorIndex];
          if (note) {
            const nextDur = Math.max(
              this.drag.minDur,
              Math.min(clipLen - note.start_beat, roundBeat(targetEnd - note.start_beat))
            );
            if (curBeat > note.start_beat + this.drag.minDur) {
              note.duration_beats = Math.max(this.drag.minDur, nextDur);
            }
          }
          this.render();
          return;
        }

        if (this.drag.mode === "move") {
          const curBeat = this._xToBeat(x);
          const curPitch = this._yToPitch(y);
          const rawDBeat = curBeat - this.drag.startBeat;
          const dBeat = roundBeat(Math.round(rawDBeat / this.snapBeats) * this.snapBeats);
          const dPitch = curPitch - this.drag.startPitch;

          for (const idx of this.selectedIndices) {
            const orig = this.drag.snapshot[idx];
            const note = this.notes[idx];
            if (!orig || !note) continue;
            const maxStart = Math.max(0, clipLen - 0.0625);
            note.start_beat = Math.max(0, Math.min(maxStart, roundBeat(orig.start_beat + dBeat)));
            note.pitch = Math.max(0, Math.min(127, orig.pitch + dPitch));
          }
          const anchorNow = this.notes[this.drag.anchorIndex];
          if (anchorNow && anchorNow.pitch !== this.drag.lastAuditionPitch) {
            this.drag.lastAuditionPitch = anchorNow.pitch;
            this._audition(anchorNow.pitch);
          }
          if (dBeat !== 0 || dPitch !== 0) {
            this.drag.dirty = true;
          }
          this.canvas.style.cursor = "grabbing";
          this.render();
          return;
        }

        if (this.drag.mode === "resize") {
          const curBeat = this._xToBeat(x);
          const deltaBeat = roundBeat(
            Math.round((curBeat - this.drag.startBeat) / this.snapBeats) * this.snapBeats
          );
          const minDur = Math.min(0.125, this.snapBeats);
          for (const idx of this.selectedIndices) {
            const orig = this.drag.snapshot[idx];
            const note = this.notes[idx];
            if (!orig || !note) continue;
            note.duration_beats = Math.max(minDur, roundBeat(orig.duration_beats + deltaBeat));
          }
          if (deltaBeat !== 0) {
            this.drag.dirty = true;
          }
          this.render();
          return;
        }

        if (this.drag.mode === "velocity") {
          this._applyVelocityDrag(x, y, velTop);
          this.render();
        }
      });

      const endPointer = (evt) => {
        if (this.activeKeyPitch !== null) {
          this.activeKeyPitch = null;
          this.render();
        }
        if (this.drag) {
          const shouldCommit = this.drag.dirty;
          this.drag = null;
          if (this.canvas.hasPointerCapture && this.canvas.hasPointerCapture(evt.pointerId)) {
            this.canvas.releasePointerCapture(evt.pointerId);
          }
          if (shouldCommit) {
            this.selectedIndices.clear();
            this._commit();
          }
          this._emitHover();
          this.render();
        }
      };

      this.canvas.addEventListener("pointerup", endPointer);
      this.canvas.addEventListener("pointercancel", endPointer);

      this.canvas.addEventListener(
        "wheel",
        (evt) => {
          if (!this.clip) return;
          evt.preventDefault();
          if (evt.ctrlKey) {
            this.zoomX(evt.deltaY < 0 ? 1.15 : 0.87);
          } else if (evt.shiftKey || Math.abs(evt.deltaX) > Math.abs(evt.deltaY)) {
            const delta = Math.abs(evt.deltaX) > Math.abs(evt.deltaY) ? evt.deltaX : evt.deltaY;
            this.scrollX += delta * 0.6;
            this._clampScroll();
            this.render();
          } else {
            this.scrollY += evt.deltaY * 0.6;
            this._clampScroll();
            this.render();
          }
        },
        { passive: false }
      );
    }

    _applyVelocityDrag(x, y, velTop) {
      const padTop = 8;
      const padBot = 8;
      const laneH = Math.max(20, this.VEL_H - padTop - padBot);
      const ratio = 1 - (y - (velTop + padTop)) / laneH;
      const vel = Math.max(1, Math.min(127, Math.round(ratio * 127)));
      const hitIdx = this._hitTestVelocityNote(x);
      if (hitIdx === -1) return;
      const targetBeat = this.notes[hitIdx].start_beat;
      let updatedAny = false;
      for (let i = 0; i < this.notes.length; i += 1) {
        const sameCol = Math.abs(this.notes[i].start_beat - targetBeat) < 0.02;
        if (sameCol && (this.selectedIndices.size === 0 || this.selectedIndices.has(i) || i === hitIdx)) {
          this.notes[i].velocity = vel;
          updatedAny = true;
        }
      }
      if (!updatedAny) {
        this.notes[hitIdx].velocity = vel;
      }
    }

    render() {
      const ctx = this.ctx;
      const w = this.cssWidth;
      const h = this.cssHeight;
      const gridW = this._gridWidth();
      const gridH = this._gridHeight();
      const velTop = this.RULER_H + gridH;
      const isDrums = this._isDrums();

      ctx.clearRect(0, 0, w, h);
      ctx.fillStyle = "#070b11";
      ctx.fillRect(0, 0, w, h);

      if (!this.track || !this.clip) {
        ctx.fillStyle = "#0f1724";
        ctx.fillRect(0, 0, this.KEYS_W, h);
        ctx.fillRect(0, 0, w, this.RULER_H);
        ctx.strokeStyle = "#243247";
        ctx.beginPath();
        ctx.moveTo(this.KEYS_W + 0.5, 0);
        ctx.lineTo(this.KEYS_W + 0.5, h);
        ctx.moveTo(0, this.RULER_H + 0.5);
        ctx.lineTo(w, this.RULER_H + 0.5);
        ctx.stroke();

        ctx.fillStyle = "#8ca0bd";
        ctx.font = "13px ui-monospace, monospace";
        ctx.fillText(
          "Select or create a track and clip to compose MIDI notes in the Piano Roll.",
          this.KEYS_W + 24,
          this.RULER_H + 46
        );
        return;
      }

      const clipLen = this.clip.length_beats;
      const beatsPerBar =
        this.project && Array.isArray(this.project.time_signature)
          ? this.project.time_signature[0] || 4
          : 4;

      // 1. Main Grid Background
      ctx.save();
      ctx.beginPath();
      ctx.rect(this.KEYS_W, this.RULER_H, gridW, gridH);
      ctx.clip();

      for (let p = this.maxPitch; p >= this.minPitch; p -= 1) {
        const py = this._pitchToY(p);
        if (py + this.rowH < this.RULER_H || py > velTop) continue;
        const pc = p % 12;
        const isBlack = BLACK_PC.has(pc);

        if (isDrums) {
          ctx.fillStyle = DRUM_LABELS[p] ? "#0d1522" : "#090e17";
        } else {
          ctx.fillStyle = isBlack ? "#080d14" : "#0c131e";
        }
        ctx.fillRect(this.KEYS_W, py, gridW, this.rowH);

        if (!isDrums && this.scaleGuide && this.scaleSet.has(pc)) {
          ctx.fillStyle =
            pc === this.rootSemitone ? "rgba(20, 184, 166, 0.14)" : "rgba(59, 130, 246, 0.07)";
          ctx.fillRect(this.KEYS_W, py, gridW, this.rowH);
        }

        ctx.strokeStyle = pc === 0 ? "#24344d" : "#131c2b";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(this.KEYS_W, Math.floor(py) + 0.5);
        ctx.lineTo(w, Math.floor(py) + 0.5);
        ctx.stroke();
      }

      // Shade beyond clip length
      const clipEndX = this._beatToX(clipLen);
      if (clipEndX < w) {
        ctx.fillStyle = "rgba(3, 5, 9, 0.52)";
        ctx.fillRect(Math.max(this.KEYS_W, clipEndX), this.RULER_H, w - clipEndX, gridH);
      }

      // Vertical grid lines
      const maxVisibleBeat = Math.ceil(this._xToBeat(w) + 1);
      const startBeatVis = Math.max(0, Math.floor(this._xToBeat(this.KEYS_W)));
      const step = this.beatW >= 36 ? this.snapBeats : Math.max(0.5, this.snapBeats);
      for (let b = startBeatVis; b <= maxVisibleBeat; b += step) {
        const bx = Math.round(this._beatToX(b)) + 0.5;
        if (bx < this.KEYS_W || bx > w) continue;
        const isBar = Math.abs(b % beatsPerBar) < 1e-6;
        const isBeat = Math.abs(b % 1) < 1e-6;
        ctx.strokeStyle = isBar ? "#2e4361" : isBeat ? "#1c2a3e" : "#111927";
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(bx, this.RULER_H);
        ctx.lineTo(bx, velTop);
        ctx.stroke();
      }

      // Notes (unselected first, selected on top)
      const drawOrder = [];
      for (let i = 0; i < this.notes.length; i += 1) {
        if (!this.selectedIndices.has(i)) drawOrder.push(i);
      }
      for (let i = 0; i < this.notes.length; i += 1) {
        if (this.selectedIndices.has(i)) drawOrder.push(i);
      }

      for (const idx of drawOrder) {
        const n = this.notes[idx];
        const nx = this._beatToX(n.start_beat);
        const nw = Math.max(6, n.duration_beats * this.beatW);
        const ny = this._pitchToY(n.pitch);
        if (ny + this.rowH < this.RULER_H || ny > velTop || nx + nw < this.KEYS_W || nx > w) {
          continue;
        }
        const selected = this.selectedIndices.has(idx);
        const velAlpha = 0.45 + 0.55 * (n.velocity / 127);

        ctx.fillStyle = selected ? "#2dd4bf" : `rgba(59, 130, 246, ${velAlpha.toFixed(3)})`;
        ctx.fillRect(nx + 0.5, ny + 1.5, Math.max(4, nw - 1), Math.max(4, this.rowH - 3));

        ctx.strokeStyle = selected ? "#f8fafc" : "#93c5fd";
        ctx.lineWidth = selected ? 1.5 : 1;
        ctx.strokeRect(nx + 0.5, ny + 1.5, Math.max(4, nw - 1), Math.max(4, this.rowH - 3));

        if (nw >= 26 && this.rowH >= 13) {
          ctx.fillStyle = selected ? "#06201d" : "#eef6ff";
          ctx.font = "10px ui-monospace, monospace";
          const label = isDrums
            ? (DRUM_LABELS[n.pitch] || `${n.pitch}`).replace(/^\d+\s+/, "")
            : formatNoteName(n.pitch);
          ctx.fillText(label, nx + 4, ny + this.rowH - 5);
        }
      }

      // Live playhead
      if (this.playheadBeat !== null) {
        const localBeat = this.playheadBeat - this.clip.start_beat;
        if (localBeat >= 0 && localBeat <= clipLen) {
          const px = Math.round(this._beatToX(localBeat)) + 0.5;
          ctx.strokeStyle = "#f59e0b";
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.moveTo(px, this.RULER_H);
          ctx.lineTo(px, velTop);
          ctx.stroke();
        }
      }
      ctx.restore();

      // 2. Piano Keys Sidebar
      ctx.save();
      ctx.beginPath();
      ctx.rect(0, this.RULER_H, this.KEYS_W, gridH);
      ctx.clip();

      for (let p = this.maxPitch; p >= this.minPitch; p -= 1) {
        const py = this._pitchToY(p);
        if (py + this.rowH < this.RULER_H || py > velTop) continue;
        const pc = p % 12;
        const isBlack = BLACK_PC.has(pc);
        const isActive = this.activeKeyPitch === p || this.hoveredPitch === p;

        if (isActive) {
          ctx.fillStyle = "#1d4ed8";
        } else if (isDrums) {
          ctx.fillStyle = DRUM_LABELS[p] ? "#162235" : "#0e1522";
        } else {
          ctx.fillStyle = isBlack ? "#101722" : "#1c2738";
        }
        ctx.fillRect(0, py, this.KEYS_W - 1, this.rowH);

        ctx.strokeStyle = "#243247";
        ctx.beginPath();
        ctx.moveTo(0, Math.floor(py) + 0.5);
        ctx.lineTo(this.KEYS_W, Math.floor(py) + 0.5);
        ctx.stroke();

        if (!isDrums && this.scaleGuide && this.scaleSet.has(pc)) {
          ctx.fillStyle = pc === this.rootSemitone ? "#14b8a6" : "#3b82f6";
          ctx.fillRect(2, py + 2, 3, Math.max(3, this.rowH - 4));
        }

        const showLabel = isDrums || pc === 0 || isActive || this.rowH >= 16;
        if (showLabel) {
          ctx.fillStyle = isActive ? "#ffffff" : pc === 0 || DRUM_LABELS[p] ? "#e2e8f0" : "#8ca0bd";
          ctx.font = "10px ui-monospace, monospace";
          const label = isDrums
            ? DRUM_LABELS[p] || `Note ${p}`
            : formatNoteName(p);
          ctx.fillText(label, 8, py + Math.min(this.rowH - 4, 13));
        }
      }
      ctx.restore();

      // 3. Top Ruler & Corner
      ctx.fillStyle = "#0f1724";
      ctx.fillRect(0, 0, w, this.RULER_H);
      ctx.save();
      ctx.beginPath();
      ctx.rect(this.KEYS_W, 0, gridW, this.RULER_H);
      ctx.clip();

      const totalRulerBeats = Math.max(clipLen, Math.ceil(this._xToBeat(w)));
      for (let b = 0; b <= totalRulerBeats; b += 1) {
        const bx = Math.round(this._beatToX(b)) + 0.5;
        if (bx < this.KEYS_W || bx > w) continue;
        const isBar = b % beatsPerBar === 0;
        ctx.strokeStyle = isBar ? "#4b6588" : "#243247";
        ctx.beginPath();
        ctx.moveTo(bx, isBar ? 4 : 15);
        ctx.lineTo(bx, this.RULER_H);
        ctx.stroke();
        if (isBar) {
          const barNum = Math.floor(b / beatsPerBar) + 1;
          ctx.fillStyle = "#cbd5e1";
          ctx.font = "11px ui-monospace, monospace";
          ctx.fillText(`Bar ${barNum}`, bx + 4, 15);
        }
      }

      if (this.playheadBeat !== null) {
        const localBeat = this.playheadBeat - this.clip.start_beat;
        if (localBeat >= 0 && localBeat <= clipLen) {
          const px = this._beatToX(localBeat);
          ctx.fillStyle = "#f59e0b";
          ctx.beginPath();
          ctx.moveTo(px - 5, 2);
          ctx.lineTo(px + 5, 2);
          ctx.lineTo(px, 12);
          ctx.closePath();
          ctx.fill();
        }
      }
      ctx.restore();

      ctx.fillStyle = "#162030";
      ctx.fillRect(0, 0, this.KEYS_W, this.RULER_H);
      ctx.fillStyle = "#8ca0bd";
      ctx.font = "10px ui-monospace, monospace";
      ctx.fillText(isDrums ? "DRUMS" : "PITCH", 10, 16);

      // 4. Velocity Lane
      ctx.fillStyle = "#0a1019";
      ctx.fillRect(0, velTop, w, this.VEL_H);
      ctx.fillStyle = "#101722";
      ctx.fillRect(0, velTop, this.KEYS_W, this.VEL_H);
      ctx.fillStyle = "#8ca0bd";
      ctx.font = "10px ui-monospace, monospace";
      ctx.fillText("VEL", 10, velTop + 18);
      ctx.fillText("127", 42, velTop + 15);
      ctx.fillText("1", 48, velTop + this.VEL_H - 8);

      const padTop = 8;
      const padBot = 8;
      const laneH = Math.max(20, this.VEL_H - padTop - padBot);

      ctx.save();
      ctx.beginPath();
      ctx.rect(this.KEYS_W, velTop, gridW, this.VEL_H);
      ctx.clip();

      ctx.strokeStyle = "#162030";
      ctx.beginPath();
      ctx.moveTo(this.KEYS_W, velTop + padTop + laneH * 0.5);
      ctx.lineTo(w, velTop + padTop + laneH * 0.5);
      ctx.stroke();

      for (let i = 0; i < this.notes.length; i += 1) {
        const n = this.notes[i];
        const nx = this._beatToX(n.start_beat);
        if (nx < this.KEYS_W - 6 || nx > w + 6) continue;
        const selected = this.selectedIndices.has(i);
        const norm = Math.max(0.02, Math.min(1, n.velocity / 127));
        const topY = velTop + padTop + (1 - norm) * laneH;
        const botY = velTop + this.VEL_H - padBot;

        ctx.strokeStyle = selected ? "#2dd4bf" : "#3b82f6";
        ctx.lineWidth = selected ? 2.5 : 2;
        ctx.beginPath();
        ctx.moveTo(nx, botY);
        ctx.lineTo(nx, topY);
        ctx.stroke();

        ctx.fillStyle = selected ? "#99f6e4" : "#93c5fd";
        ctx.beginPath();
        ctx.arc(nx, topY, selected ? 4 : 3, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();

      // Structural borders
      ctx.strokeStyle = "#243247";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(this.KEYS_W + 0.5, 0);
      ctx.lineTo(this.KEYS_W + 0.5, h);
      ctx.moveTo(0, this.RULER_H + 0.5);
      ctx.lineTo(w, this.RULER_H + 0.5);
      ctx.moveTo(0, velTop + 0.5);
      ctx.lineTo(w, velTop + 0.5);
      ctx.stroke();
    }
  }

  window.PianoRollEditor = PianoRollEditor;
})();
