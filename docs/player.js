// The Listen controls on the cards, on the site and in the flasher. One FV-1
// plays for the whole page, so a new patch stops the one before it. A page
// names its first clip in data-clip on the body, or gets the built-in guitar.

const SECONDS = 60;        // how much of a recording plays
const MAX_BYTES = 20e6;    // the browser decodes the whole file, which a phone has no memory for when it is long

let ctx, node, live;       // made at the first Play, because a browser allows sound only after a tap
let card = null;           // the card that plays
const FIRST = document.body.dataset.clip ?? 'guitar.wav';
let wanted = FIRST;        // the URL of the clip to play
let loaded = null;         // the URL of the clip that the worklet has
const status = document.createElement('p');
status.className = 'status';
status.setAttribute('role', 'status');

const cardOf = el => el.closest('.patch');
const sliders = c => [...c.querySelectorAll('.turn input')];
const knobs = c => sliders(c).map(i => Number(i.value));

// A knob position from 0 to 1 as the clock hour it points at, 7:00 to 5:00.
function clock(p) {
  const minutes = Math.round((7 + 10 * p) * 60);
  if (minutes === 720) return 'noon';
  return ((Math.floor(minutes / 60) - 1) % 12 + 1) + ':' + String(minutes % 60).padStart(2, '0');
}

function show(c) {
  const at = knobs(c);
  sliders(c).forEach((input, i) => {
    input.nextElementSibling.textContent = clock(at[i]);
    input.setAttribute('aria-valuetext', clock(at[i]));
  });
  c.querySelectorAll('.set').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.knobs === at.join(' '))));
}

function sync() {
  const on = card && ctx.state === 'running' ? card : null;
  document.querySelectorAll('.play').forEach(b => { b.textContent = cardOf(b) === on ? 'Stop' : 'Play'; });
}

export function say(c, text) {
  status.textContent = text;
  c.querySelector('.hear').append(status);
}

// Every clip is mixed to mono and scaled to the level a guitar has at the FV-1.
async function decode(bytes) {
  const audio = await ctx.decodeAudioData(bytes);
  const clip = new Float32Array(Math.min(audio.length, SECONDS * audio.sampleRate));
  for (let ch = 0; ch < audio.numberOfChannels; ch++) {
    const channel = audio.getChannelData(ch);
    for (let i = 0; i < clip.length; i++) clip[i] += channel[i];
  }
  const peak = clip.reduce((m, v) => Math.max(m, Math.abs(v)), 0);
  if (!peak) throw new Error('the clip is silent');
  return clip.map(v => v * live.peak / peak);
}

async function get(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(url + ' ' + r.status);
  return r;
}

let ready;
async function start() {
  if (!ctx) {
    // Safari mutes web audio when the phone is on silent, unless the page plays media.
    if (navigator.audioSession) navigator.audioSession.type = 'playback';
    ctx = new AudioContext({ sampleRate: 32768 });  // the FV-1's own rate
    ctx.addEventListener('statechange', sync);
  }
  ctx.resume();
  ready ??= (async () => {
    [live] = await Promise.all([get('live.json').then(r => r.json()), ctx.audioWorklet.addModule('fv1.js')]);
    node = new AudioWorkletNode(ctx, 'fv1', { numberOfInputs: 0, outputChannelCount: [1] });
    node.port.postMessage({ gain: live.gain });
    node.connect(ctx.destination);
  })().catch(err => { ready = null; throw err; });
  await ready;
  const url = wanted;
  if (url === loaded) return;
  const clip = await decode(await (await get(url)).arrayBuffer());
  if (url !== wanted) return;  // a newer choice replaces this one
  node.port.postMessage({ clip });
  loaded = url;
}

// Plays every patch on another clip. A clip that fails leaves the one before it.
export async function useClip(url) {
  wanted = url;
  try {
    await start();
  } catch (err) {
    if (wanted === url) wanted = loaded ?? FIRST;
    throw err;
  } finally {
    if (!card) ctx.suspend();
  }
}

async function play(c) {
  card = c;
  say(c, '');
  try {
    await start();
    if (card !== c) return;  // another card, or Stop, was pressed during the load
    node.port.postMessage({ knobs: knobs(c), words: live.patches[c.id] });
  } catch (err) {
    if (card !== c) return;
    card = null;
    say(c, 'Could not start the sound. Try again.');
  }
  sync();
}

export function stop() {
  card = null;
  node?.port.postMessage({ stop: true });
  ctx?.suspend();
  sync();
}

document.addEventListener('click', ({ target }) => {
  const c = cardOf(target);
  if (target.matches('.play')) {
    if (c === card && ctx.state === 'running') stop();
    else play(c);
  } else if (target.matches('.set')) {
    target.dataset.knobs.split(' ').forEach((v, i) => { sliders(c)[i].value = v; });
    show(c);
    if (c === card && ctx.state === 'running') node?.port.postMessage({ knobs: knobs(c) });
    else play(c);
  }
});

document.addEventListener('input', ({ target }) => {
  if (!target.matches('.turn input')) return;
  const c = cardOf(target);
  show(c);
  if (c === card) node?.port.postMessage({ knobs: knobs(c) });
});

const file = document.getElementById('own');  // the flasher has a menu of clips instead
const note = document.getElementById('own-status');
file?.addEventListener('change', async () => {
  const picked = file.files[0];
  if (!picked) return;
  if (picked.size > MAX_BYTES) {
    note.textContent = 'That file is too big. Pick one under 20 MB.';
    return;
  }
  note.textContent = 'Loading.';
  const url = URL.createObjectURL(picked);
  try {
    await useClip(url);
    if (file.files[0] === picked) note.textContent = 'Every patch now plays ' + picked.name + '.';
  } catch (err) {
    if (file.files[0] === picked) note.textContent = 'Could not read that file. Try a WAV, MP3 or M4A.';
  }
  URL.revokeObjectURL(url);
});
