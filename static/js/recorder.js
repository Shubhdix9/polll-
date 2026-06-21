/**
 * recorder.js — Room 76 Recorder Page
 * Handles recording controls, waveform visualization via Web Audio API,
 * real-time transcript display, and stats updates.
 */

'use strict';

// ── State ─────────────────────────────────────────────────────────────────────
let isRecording   = false;
let isPaused      = false;
let sessionId     = null;
let startTime     = null;
let timerInterval = null;
let wordCount     = 0;
let pollCount     = 0;
let segmentCount  = 0;

// Web Audio
let audioContext  = null;
let analyser      = null;
let mediaStream   = null;
let animFrameId   = null;

// Canvas
const canvas  = document.getElementById('waveform-canvas');
const ctx2d   = canvas ? canvas.getContext('2d') : null;

// ── Waveform ──────────────────────────────────────────────────────────────────

function initWaveform(stream) {
  audioContext = new (window.AudioContext || window.webkitAudioContext)();
  analyser     = audioContext.createAnalyser();
  analyser.fftSize = 256;
  analyser.smoothingTimeConstant = 0.8;

  const source = audioContext.createMediaStreamSource(stream);
  source.connect(analyser);

  document.getElementById('waveform-idle').style.display = 'none';
  drawWaveform();
}

function drawWaveform() {
  if (!analyser || !ctx2d) return;

  animFrameId = requestAnimationFrame(drawWaveform);

  const bufferLength = analyser.frequencyBinCount;
  const dataArray    = new Uint8Array(bufferLength);
  analyser.getByteTimeDomainData(dataArray);

  const w = canvas.width  = canvas.offsetWidth;
  const h = canvas.height = canvas.offsetHeight;

  ctx2d.clearRect(0, 0, w, h);

  // Background
  ctx2d.fillStyle = 'rgba(10, 11, 18, 0)';
  ctx2d.fillRect(0, 0, w, h);

  // Gradient line
  const gradient = ctx2d.createLinearGradient(0, 0, w, 0);
  gradient.addColorStop(0,   '#7c3aed');
  gradient.addColorStop(0.5, '#4f46e5');
  gradient.addColorStop(1,   '#0ea5e9');

  ctx2d.lineWidth   = 2.5;
  ctx2d.strokeStyle = gradient;
  ctx2d.shadowColor = '#7c3aed';
  ctx2d.shadowBlur  = 8;
  ctx2d.beginPath();

  const sliceW = w / bufferLength;
  let x = 0;

  for (let i = 0; i < bufferLength; i++) {
    const v = dataArray[i] / 128.0;
    const y = (v * h) / 2;
    if (i === 0) ctx2d.moveTo(x, y);
    else         ctx2d.lineTo(x, y);
    x += sliceW;
  }

  ctx2d.lineTo(w, h / 2);
  ctx2d.stroke();
  ctx2d.shadowBlur = 0;

  // Level meter
  analyser.getByteFrequencyData(dataArray);
  const avg = dataArray.reduce((a, b) => a + b, 0) / bufferLength;
  const pct = Math.min(100, (avg / 255) * 100 * 2.5);
  const dbVal = avg === 0 ? '—' : Math.round(-60 + (avg / 255) * 60) + ' dB';

  const levelBar = document.getElementById('level-bar');
  const levelDb  = document.getElementById('level-db');
  if (levelBar) levelBar.style.width = pct + '%';
  if (levelDb)  levelDb.textContent  = dbVal;
}

function stopWaveform() {
  if (animFrameId) cancelAnimationFrame(animFrameId);
  if (mediaStream)  mediaStream.getTracks().forEach(t => t.stop());
  if (audioContext) audioContext.close();
  analyser = null;

  if (ctx2d && canvas) {
    ctx2d.clearRect(0, 0, canvas.width, canvas.height);
  }
  const idle = document.getElementById('waveform-idle');
  if (idle) idle.style.display = 'flex';

  const levelBar = document.getElementById('level-bar');
  if (levelBar) levelBar.style.width = '0%';
}

// ── Recording controls ────────────────────────────────────────────────────────

async function toggleRecording() {
  if (isRecording) {
    await stopRecording();
  } else {
    await startRecording();
  }
}

async function startRecording() {
  const btn        = document.getElementById('rec-btn');
  const btnLabel   = document.getElementById('rec-btn-label');
  const deviceIdx  = document.getElementById('rec-device-select').value;
  const meetingId  = document.getElementById('rec-meeting-id').value.replace(/\s/g, '');

  btn.innerHTML = '<div class="spinner" style="border-top-color:#fff;"></div>';

  try {
    // Request mic access for waveform visualization
    mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
    initWaveform(mediaStream);

    // Tell server to start
    const res = await fetch('/api/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        device_index:    deviceIdx ? parseInt(deviceIdx) : null,
        meeting_id:      meetingId,
        auto_post_polls: true,
      }),
    });

    const data = await res.json();
    if (!data.ok) throw new Error(data.error || 'Start failed');

    sessionId  = data.session_id;
    isRecording = true;
    isPaused    = false;
    startTime   = Date.now();

    // Update UI
    btn.classList.add('recording');
    btn.innerHTML = '<svg viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>';
    btnLabel.textContent = 'Click to stop recording';
    setStatus('Recording 🔴', 'live');
    document.getElementById('secondary-controls').style.display = 'flex';

    startTimer();
    document.getElementById('manual-poll-footer') && (document.getElementById('manual-poll-footer').style.display = 'block');

  } catch (e) {
    stopWaveform();
    alert('Failed to start recording: ' + e.message);
    btn.classList.remove('recording');
    btn.innerHTML = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/></svg>';
    btnLabel.textContent = 'Click to start recording';
  }
}

async function stopRecording() {
  if (!isRecording) return;

  try {
    const res = await fetch('/api/stop', { method: 'POST' });
    const data = await res.json();

    isRecording = false;
    isPaused    = false;
    stopWaveform();
    clearInterval(timerInterval);

    const btn   = document.getElementById('rec-btn');
    btn.classList.remove('recording');
    btn.innerHTML = '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8"/></svg>';
    document.getElementById('rec-btn-label').textContent = 'Click to start recording';
    document.getElementById('secondary-controls').style.display = 'none';
    setStatus('Session complete ✓', 'idle');

  } catch (e) {
    alert('Error stopping: ' + e.message);
  }
}

async function togglePause() {
  const res  = await fetch('/api/pause', { method: 'POST' });
  const data = await res.json();
  isPaused = data.paused;

  const btn = document.getElementById('pause-btn');
  btn.textContent = isPaused ? '▶️ Resume' : '⏸️ Pause';
  setStatus(isPaused ? 'Paused ⏸️' : 'Recording 🔴', isPaused ? 'paused' : 'live');
}

// ── UI Initialization ───────────────────────────────────────────────────────────

document.addEventListener('DOMContentLoaded', () => {
  const recBtn   = document.getElementById('rec-btn');
  const pauseBtn = document.getElementById('pause-btn');

  if (recBtn)   recBtn.addEventListener('click', toggleRecording);
  if (pauseBtn) pauseBtn.addEventListener('click', togglePause);

  syncServerState();
});

async function syncServerState() {
  try {
    const res = await fetch('/api/status');
    const status = await res.json();
    
    if (status.is_recording) {
      isRecording = true;
      isPaused = status.is_paused;
      sessionId = status.session_id;
      
      const btn = document.getElementById('rec-btn');
      const btnLabel = document.getElementById('rec-btn-label');
      if (btn) {
        btn.classList.add('recording');
        btnLabel.textContent = 'Stop Recording';
      }
      
      const pBtn = document.getElementById('pause-btn');
      if (pBtn) pBtn.style.display = 'flex';
      if (isPaused && pBtn) pBtn.classList.add('paused');

      setStatus('Live', 'live');
    }
  } catch (e) {
    console.error('Failed to sync state:', e);
  }
}

// ── Status helper ─────────────────────────────────────────────────────────────
function setStatus(msg, state) {
  const dot  = document.getElementById('rec-status-dot');
  const text = document.getElementById('rec-status-text');
  if (dot)  dot.className  = `status-dot ${state}`;
  if (text) text.textContent = msg;
}

// ── Timer ─────────────────────────────────────────────────────────────────────
function startTimer() {
  timerInterval = setInterval(() => {
    if (isPaused) return;
    const elapsed = Math.floor((Date.now() - startTime) / 1000);
    const m = String(Math.floor(elapsed / 60)).padStart(2, '0');
    const s = String(elapsed % 60).padStart(2, '0');
    const el = document.getElementById('rec-timer');
    if (el) el.textContent = `${m}:${s}`;
    document.getElementById('stat-duration').textContent = `${elapsed}s`;
  }, 1000);
}

// ── WebSocket & Polling Fallback ──────────────────────────────────────────────────────────
let lastTranscriptWords = 0;

if (typeof Room76Socket !== 'undefined') {
  Room76Socket.on('transcript', (data) => {
    addTranscriptLine(data.text, data.timestamp);
    wordCount += (data.text || '').split(/\s+/).length;
    segmentCount++;
    document.getElementById('stat-words').textContent    = wordCount;
    document.getElementById('stat-segments').textContent = segmentCount;
  });

  Room76Socket.on('poll', (data) => {
    showLatestPoll(data);
    pollCount++;
    document.getElementById('stat-polls').textContent = pollCount;
  });

  Room76Socket.on('status', (data) => {
    setStatus(data.message, isRecording ? 'live' : 'idle');
  });

  Room76Socket.on('error', (data) => {
    console.error('Server error:', data.message);
    setStatus('Error — ' + data.message.substring(0, 40), 'error');
  });
}

// Bulletproof Fallback: Poll the API every 3 seconds
setInterval(async () => {
  if (!isRecording || isPaused) return;
  try {
    const ts = Date.now();
    const res = await fetch(`/api/transcript?t=${ts}`);
    const data = await res.json();
    const segments = data.segments || [];
    
    // If we have more segments than we've displayed, update UI
    if (segments.length > segmentCount) {
      clearTranscript();
      segments.forEach(seg => {
        addTranscriptLine(seg.text, seg.timestamp);
      });
      segmentCount = segments.length;
      wordCount = data.transcript.split(/\s+/).length;
      document.getElementById('stat-words').textContent = wordCount;
      document.getElementById('stat-segments').textContent = segmentCount;
    }

    // Also poll for polls
    const pRes = await fetch(`/api/polls?t=${ts}`);
    const pData = await pRes.json();
    const polls = pData.polls || [];
    if (polls.length > pollCount) {
      showLatestPoll(polls[polls.length - 1]);
      pollCount = polls.length;
      document.getElementById('stat-polls').textContent = pollCount;
    }
  } catch (e) {
    // silently ignore network errors during polling
  }
}, 3000);

// ── Transcript ────────────────────────────────────────────────────────────────
function addTranscriptLine(text, ts) {
  const feed  = document.getElementById('transcript-feed');
  const empty = document.getElementById('transcript-empty');
  if (empty) empty.remove();

  const seg = document.createElement('div');
  seg.className = 'transcript-segment';
  seg.innerHTML = `
    <span class="transcript-ts">${ts || ''}</span>
    <span class="transcript-text">${escapeHtml(text)}</span>
  `;
  feed.appendChild(seg);
  feed.scrollTop = feed.scrollHeight;
}

function clearTranscript() {
  const feed = document.getElementById('transcript-feed');
  feed.innerHTML = '';
  wordCount = 0;
  segmentCount = 0;
  document.getElementById('stat-words').textContent    = 0;
  document.getElementById('stat-segments').textContent = 0;
}

// ── Poll display ──────────────────────────────────────────────────────────────
function showLatestPoll(poll) {
  const container = document.getElementById('latest-poll-container');
  if (!container) return;
  container.innerHTML = `
    <div class="card poll-card" id="latest-poll-card">
      <div class="card-header" style="padding:0.875rem 1rem;">
        <div class="poll-card-title" style="margin:0;">🗳️ Latest Poll</div>
        ${poll.posted
          ? '<span class="badge badge-green">Posted ✓</span>'
          : '<span class="badge badge-amber">Pending</span>'}
      </div>
      <div class="card-body" style="padding:1rem;">
        <div class="poll-question">${escapeHtml(poll.question || poll.title)}</div>
        <div class="poll-options mt-2">
          ${(poll.options || []).map(o => `<div class="poll-option">${escapeHtml(o)}</div>`).join('')}
        </div>
      </div>
    </div>
  `;
}

// ── Device refresh ────────────────────────────────────────────────────────────
async function refreshDevices() {
  const btn = document.getElementById('refresh-btn');
  btn.textContent = '…';
  btn.disabled = true;
  try {
    const res  = await fetch('/api/devices');
    const data = await res.json();
    const sel  = document.getElementById('rec-device-select');
    sel.innerHTML = '<option value="">System Default</option>';
    (data.devices || []).forEach(d => {
      const opt = document.createElement('option');
      opt.value = d.index;
      opt.textContent = d.name.substring(0, 40);
      sel.appendChild(opt);
    });
  } catch(e) {
    console.error(e);
  }
  btn.textContent = '↻';
  btn.disabled = false;
}

// ── Utility ───────────────────────────────────────────────────────────────────
function escapeHtml(str) {
  const d = document.createElement('div');
  d.textContent = str;
  return d.innerHTML;
}
