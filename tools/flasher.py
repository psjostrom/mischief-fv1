"""The Mischief flasher: arrange and flash the chip, read every patch, and rate it.

Flashing by hand means building an image with make and running ch341eeprom
with the right flags. This server is one site with two tabs. Flash has eight
slots, a button for each bank in banks/, and a Flash button. It lists every
patch by category, and each patch has a menu that puts it in a slot, so no
patch has to be dragged up the page. On the chip shows the eight patches
last flashed from this site, in Mode order. Every patch card carries a 1 to
5 star rating and a notes box, saved to notes.json. git ignores notes.json,
so the notes stay private. Every card also plays a clip through the patch at
the knob settings chosen on it, rendered by tools/listen.py.

A rating stores a hash of the patch's code, without its comments. When the
code changes, the hash no longer matches, and the site marks the rating as
changed since rated. The patch list filters to the patches to rate, the ones
rated 3 stars or more, or all of them.

Flashing builds the image with the Makefile's own rule, probes the chip,
writes it, verifies it and reads it back. Only a flash that reads back right
is saved to build/chip.txt, which git ignores.

Run it with `make gui`. It listens on localhost only.
"""
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tools'))
import guide
import listen

PORT = 8737
HOSTS = {'localhost:%d' % PORT, '127.0.0.1:%d' % PORT}
CHIP = Path('build/chip.txt')
NOTES = Path('notes.json')
NOTE_MAX = 2000
WRITING = threading.Lock()  # one flash or note save at a time


class FlashError(Exception):
    pass


def sh(*cmd):
    """Run a command and return the last line it printed."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        raise FlashError('%s is not installed. See the README.' % cmd[0])
    lines = (r.stdout + r.stderr).replace('\r', '\n').strip().splitlines()
    last = lines[-1].strip() if lines else ''
    if r.returncode:
        raise FlashError('%s failed: %s' % (cmd[0], last or 'exit code %d' % r.returncode))
    return last


def read_eeprom(path):
    """The chip's 4096 bytes. ch341eeprom exits with 0 when it finds no programmer and writes
    no file, and when it writes only a part of the file."""
    said = sh('ch341eeprom', '-s', '24c32', '-r', str(path))
    if not path.exists():
        raise FlashError('The programmer did not read the chip. Is it plugged in? ch341eeprom said: %s' % said)
    data = path.read_bytes()
    if len(data) != 4096:
        raise FlashError('The programmer read %d of the chip\'s 4096 bytes. Flash it again.' % len(data))
    return data


def flash(keys):
    """Flash the patches. Returns the log and the hash of each patch's flashed code."""
    flashed = {k: guide.code_hash(k) for k in keys}
    with tempfile.TemporaryDirectory() as tmp:
        # make in a terminal can rebuild build/bank.bin at any time, so each
        # flash builds an image of its own.
        image = Path(tmp, 'bank.bin')
        sh('make', str(image), 'IMAGE=%s' % image, 'PATCHES=' + ' '.join(keys))
        log = ['Built the image: ' + ' '.join(keys)]
        # With no chip in the clip, the programmer reads one byte value over
        # and over. A blank chip reads the same, so neither gets written.
        if len(set(read_eeprom(Path(tmp, 'before.bin')))) == 1:
            raise FlashError('The chip reads as one repeated byte, so it is missing, badly seated, or blank. '
                             'Nothing was written.')
        log.append(sh('ch341eeprom', '-s', '24c32', '-w', str(image)))
        log.append(sh('ch341eeprom', '-s', '24c32', '-V', str(image)))
        if read_eeprom(Path(tmp, 'after.bin')) != image.read_bytes():
            raise FlashError('The chip does not read back as written. Flash it again.')
    log.append('Read back 4096 bytes, identical to the image')
    replace(CHIP, ''.join('%s %s\n' % (k, flashed[k]) for k in keys))
    return log, flashed


def replace(path, text):
    """Write a new file and move it into place, so a crash never leaves half a file.
    notes.json can be a link to a file kept outside the repo. Replacing the link's
    target keeps the link."""
    target = path.resolve()
    tmp = target.with_name(target.name + '.tmp')
    tmp.write_text(text)
    tmp.replace(target)


def read_chip():
    """The last flash in Mode order, as (patch, hash of the code that was flashed)."""
    try:
        return [tuple(line.split()) for line in CHIP.read_text().splitlines()]
    except FileNotFoundError:
        return []


def read_notes():
    try:
        return json.loads(NOTES.read_text())
    except FileNotFoundError:
        return {}


def save_note(key, fields):
    """Save the fields that the page edited: the note, or the stars and the hash of the
    code they rate. The other fields stay, because another tab may have changed them."""
    notes = read_notes()
    entry = {'stars': 0, 'note': '', **notes.get(key, {}), **fields}
    if not entry['stars']:
        entry.pop('code', None)
    if entry['stars'] or entry['note'].strip():
        notes[key] = entry
    else:
        notes.pop(key, None)
    replace(NOTES, json.dumps(notes, indent=2, sort_keys=True, ensure_ascii=False) + '\n')


def valid(fields):
    """Whether the fields can go into notes.json. Stars need the code they rate."""
    stars, note, code = fields.get('stars', 0), fields.get('note', ''), fields.get('code', '')
    return (bool(fields) and type(stars) is int and 0 <= stars <= 5
            and isinstance(note, str) and len(note) <= NOTE_MAX
            and isinstance(code, str) and bool(re.fullmatch('[0-9a-f]{12}' if stars else '([0-9a-f]{12})?', code)))


def page():
    e = html.escape
    every = guide.patches()
    known = {p['key'] for p in every}
    modes = ''.join('<option value="%d"></option>' % i for i in range(8))  # renderTiles() labels them
    tiles = ''.join(
        '<div class="shelf"><h3 class="label">%s</h3><div class="tiles">%s</div></div>' % (e(g), ''.join(
            '<div class="tile" data-key="%s"><button class="pick" type="button" draggable="true">'
            '<b>%s</b><span>%s</span><span class="rate"></span></button>'
            '<select aria-label="Mode for %s"><option value="">No slot</option>%s</select></div>'
            % (e(p['key']), e(p['name']), e(p['kind']), e(p['name']), modes)
            for p in every if p['group'] == g))
        for g, _ in guide.GROUPS)
    slots = ''.join(
        '<li class="slot" data-slot="%d" tabindex="0"><span class="label">Mode %d</span>'
        '<b class="slot-name"></b><span class="slot-kind"></span>'
        '<button class="clear" type="button" aria-label="Empty Mode %d">&times;</button></li>' % (i, i + 1, i + 1)
        for i in range(8))
    data = json.dumps({
        'patches': {p['key']: {'name': p['name'], 'kind': p['kind'],
                               'card': guide.card(p, guide.places(p['key'])),
                               'presets': [[n, guide.knob(r), guide.knob(t), guide.knob(a), guide.knob(m)]
                                           for n, r, a, t, m in p['presets']]}
                    for p in every},
        'clips': listen.clips(),
        # A patch that has left the catalogue since the flash shows as an empty slot.
        'chip': [k if k in known else None for k, _ in read_chip()],
        'flashed': dict(read_chip()),
        'banks': [[title, keys] for _, title, _, keys in guide.banks()],
        'notes': read_notes(),
        'code': {p['key']: guide.code_hash(p['key']) for p in every},
    }).replace('</', '<\\/')
    return (TEMPLATE.replace('{head}', guide.FONTS).replace('{slots}', slots)
            .replace('{tiles}', tiles).replace('{data}', data))


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, kind, body):
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        # Another site could frame this page and trick a visitor into pressing Flash chip.
        self.send_header('Content-Security-Policy', "frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def answer(self, ok, message, log=(), **more):
        self.reply(200, 'application/json', json.dumps({'ok': ok, 'message': message, 'log': list(log), **more}).encode())

    def do_GET(self):
        if self.headers.get('Host') not in HOSTS:
            return self.reply(403, 'text/plain', b'forbidden')
        if self.path == '/':
            self.reply(200, 'text/html; charset=utf-8', page().encode())
        elif self.path == '/guide.css':
            self.reply(200, 'text/css', Path('docs/guide.css').read_bytes())
        else:
            self.reply(404, 'text/plain', b'not found')

    def do_POST(self):
        # A JSON body needs a CORS preflight from any other origin, and this
        # server never answers one, so only its own page can post. The Host
        # check stops a rebound DNS name from posting as that page.
        if (self.path not in ('/flash', '/notes', '/listen') or self.headers.get('Host') not in HOSTS
                or self.headers.get('Content-Type') != 'application/json'):
            return self.reply(403, 'text/plain', b'forbidden')
        try:
            body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
        except ValueError:
            return self.answer(False, 'The request was not understood.')
        known = {p['key'] for p in guide.patches()}
        if self.path == '/notes':
            key, fields = body.get('key'), {k: body[k] for k in ('stars', 'note', 'code') if k in body}
            if key not in known or not valid(fields):
                return self.answer(False, 'Not saved: the note was not understood.')
            with WRITING:
                save_note(key, fields)
            return self.answer(True, 'Saved')
        if self.path == '/listen':
            key, clip, knobs = body.get('key'), body.get('clip'), body.get('knobs')
            if (key not in known or clip not in listen.clips() or not isinstance(knobs, list) or len(knobs) != 4
                    or not all(type(k) in (int, float) and 0 <= k <= 1 for k in knobs)):
                return self.answer(False, 'The clip was not understood.')
            try:
                wav = listen.render(key, clip, *knobs)
            except (ValueError, subprocess.CalledProcessError) as err:
                return self.answer(False, str(err))
            return self.reply(200, 'audio/wav', wav)
        keys = body.get('patches') if isinstance(body, dict) else None
        if not isinstance(keys, list) or len(keys) != 8 or not all(isinstance(k, str) and k in known for k in keys):
            return self.answer(False, 'Fill all eight slots first.')
        try:
            with WRITING:
                log, flashed = flash(keys)
        except FlashError as err:
            return self.answer(False, str(err))
        self.answer(True, 'Flashed and verified. Move the chip back to the pedal.', log, flashed=flashed)

    def log_message(self, *args):
        pass


TEMPLATE = '''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Mischief flasher</title>
<link rel="icon" href="data:,">
{head}<style>
main, .hero { max-width: 1120px; }
.hero { padding-bottom: 0; }
.hero h1 { font-size: clamp(3rem, 10vw, 4.5rem); }
.label { font: 500 0.72rem var(--mono); letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted); }
button { font: inherit; color: inherit; }
.tabs { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px; border-bottom: 3px solid var(--fg); }
.tabs [role="tab"] { min-height: 48px; padding: 6px 8px; border: 0; border-radius: 6px 6px 0 0; background: transparent; color: var(--muted); font: 800 1.35rem/1 var(--display); text-transform: uppercase; letter-spacing: 0.02em; cursor: pointer; }
.tabs [role="tab"][aria-selected="true"] { background: var(--fg); color: var(--bg); }
[role="tabpanel"] { display: grid; gap: 22px; }
[role="tabpanel"][hidden] { display: none; }
.cards { display: grid; gap: 18px; }
.slotbox { display: grid; gap: 14px; }
.slotbox-head { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
.slotbox-head h2 { margin-right: auto; }
#bank-buttons { display: flex; flex-wrap: wrap; gap: 10px; }
.btn { min-height: 44px; padding: 8px 16px; border: 2px solid var(--fg); border-radius: 6px; background: var(--face); font-weight: 700; cursor: pointer; }
.btn.primary { background: var(--fg); color: var(--bg); }
.btn.armed { background: var(--ink-7); border-color: var(--ink-7); color: #fff; }
.btn:disabled { opacity: 0.4; cursor: not-allowed; }
.btn:focus-visible, .close:focus-visible, .pick:focus-visible, .tile select:focus-visible, .slot:focus-visible, .clear:focus-visible, [role="tab"]:focus-visible, .star:focus-visible { outline: 3px solid var(--ink-5); outline-offset: 2px; }
.modes { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.slot { position: relative; min-height: 92px; min-width: 0; padding: 10px 34px 10px 12px; border: 2px dashed var(--line); border-radius: 6px; background: var(--face); display: grid; align-content: start; gap: 3px; }
.slot.filled { border-style: solid; border-color: var(--fg); cursor: grab; }
.slot.changed .label::after { content: " · new"; color: var(--ink-8); }
.slot.over { border-color: var(--ink-5); background: var(--dial); }
.slot-name { font-family: var(--display); font-size: 1.45rem; text-transform: uppercase; line-height: 1; overflow-wrap: anywhere; }
.slot:not(.filled) .slot-name::before { content: "Empty"; color: var(--muted); }
.slot-kind { font-size: 0.82rem; color: var(--muted); }
.clear, .close { position: absolute; top: 6px; right: 6px; width: 28px; height: 28px; border: 0; border-radius: 50%; background: transparent; color: var(--muted); font-size: 1.2rem; line-height: 1; cursor: pointer; }
.clear:hover, .close:hover { background: var(--dial); color: var(--fg); }
.slot:not(.filled) .clear { display: none; }
.status { min-height: 1.5em; font-weight: 700; }
.status.ok { color: var(--ink-1); }
.status.err { color: var(--ink-7); }
.log { margin: 0; padding: 10px 12px; border-radius: 6px; background: var(--face); border: 1px solid var(--line); font: 0.8rem/1.5 var(--mono); white-space: pre-wrap; overflow-wrap: anywhere; }
.library { display: grid; gap: 10px; border-radius: 8px; }
.library.over { outline: 3px dashed var(--ink-5); outline-offset: 6px; }
.hint { color: var(--muted); font-size: 0.92rem; }
.tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 8px; }
.library h3 { margin-top: 8px; }
.tile { display: grid; gap: 8px; align-content: start; min-width: 0; padding: 10px 12px; border: 1px solid var(--line); border-radius: 6px; background: var(--face); }
.tile.on { border-color: var(--fg); }
.pick { text-align: left; display: grid; gap: 2px; min-width: 0; padding: 0; border: 0; background: transparent; cursor: grab; }
.pick b { font-family: var(--display); font-size: 1.2rem; text-transform: uppercase; line-height: 1.05; }
.pick span { font-size: 0.78rem; color: var(--muted); }
.pick .rate { color: var(--ink-8); font-size: 0.9rem; letter-spacing: 1px; }
.tile.stale .rate::after, .stale-note { font: 500 0.68rem var(--mono); letter-spacing: 0.06em; text-transform: uppercase; color: var(--warn); }
.tile.stale .rate::after { content: " Changed"; }
.filters { display: flex; flex-wrap: wrap; gap: 8px; }
.filters .btn[aria-pressed="true"] { background: var(--fg); color: var(--bg); }
.filters .btn span { font: 0.8rem var(--mono); margin-left: 4px; opacity: 0.8; }
.shelf[hidden], .tile[hidden] { display: none; }
.tile select { width: 100%; min-height: 36px; padding: 4px 6px; border: 1px solid var(--line); border-radius: 4px; background: var(--bg); color: var(--fg); font: 0.85rem var(--body); cursor: pointer; }
.tile.on select { border-color: var(--fg); font-weight: 700; }
.sheet { width: min(760px, calc(100% - 32px)); max-width: none; max-height: calc(100% - 32px); padding: 0; border: 0; background: transparent; color: var(--fg); overflow: auto; overscroll-behavior: contain; }
.sheet::backdrop { background: rgb(0 0 0 / 0.6); }
.sheet .close { top: 10px; right: 10px; }
.sheet .head { padding-right: 28px; }
.rating { display: grid; gap: 6px; }
.stars { display: flex; flex-wrap: wrap; gap: 2px; }
.star { min-width: 40px; min-height: 40px; padding: 0; border: 0; border-radius: 6px; background: transparent; color: var(--line); font-size: 1.6rem; line-height: 1; cursor: pointer; }
.star.on { color: var(--ink-8); }
.rating textarea { width: 100%; box-sizing: border-box; min-height: 3.4em; padding: 8px 10px; border: 1px solid var(--line); border-radius: 6px; background: var(--bg); color: var(--fg); font: 0.95rem/1.45 var(--body); resize: vertical; }
.rating textarea:focus-visible { outline: 3px solid var(--ink-5); outline-offset: 1px; }
.saved { min-height: 1.1em; font: 0.72rem var(--mono); color: var(--muted); }
.listen { display: grid; gap: 10px; padding: 12px; border: 1px solid var(--line); border-radius: 6px; background: var(--face); }
.listen-row { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.listen select { min-height: 36px; padding: 4px 6px; border: 1px solid var(--line); border-radius: 4px; background: var(--bg); color: var(--fg); font: 0.85rem var(--body); }
.btn.small { min-height: 36px; padding: 4px 10px; font-size: 0.85rem; }
.knobs { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.knobs label { display: grid; gap: 2px; min-width: 0; font-size: 0.85rem; font-weight: 700; }
.knobs input { width: 100%; accent-color: var(--fg); }
.knobs output { font: 0.75rem var(--mono); color: var(--muted); }
.listen audio { width: 100%; }
.listen select:focus-visible, .knobs input:focus-visible { outline: 3px solid var(--ink-5); outline-offset: 2px; }
@media (max-width: 820px) {
  .modes, .knobs { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .tabs [role="tab"] { font-size: 1.1rem; }
}
</style>
</head>
<body>
<header class="hero">
  <p class="eyebrow">Mischief</p>
  <h1>Flasher</h1>
</header>
<main>

  <nav class="tabs" role="tablist" aria-label="Views">
    <button role="tab" type="button" id="tab-flash" aria-controls="flash">Flash</button>
    <button role="tab" type="button" id="tab-chip" aria-controls="chip">On the chip</button>
  </nav>

  <section id="flash" role="tabpanel" aria-labelledby="tab-flash">
    <p class="lede">Fill the eight Mode slots with a bank or with your own picks, put the EEPROM in the programmer, and flash.</p>
    <section class="slotbox" aria-labelledby="bank-h">
      <div class="slotbox-head">
        <h2 id="bank-h">Slots</h2>
        <span id="bank-buttons"></span>
        <button class="btn" id="reset" type="button">Undo changes</button>
        <button class="btn primary" id="flash-btn" type="button">Flash chip</button>
      </div>
      <ol class="modes">{slots}</ol>
      <p class="status" id="status" role="status" aria-live="polite"></p>
      <pre class="log" id="log" hidden></pre>
    </section>
    <section class="library" id="library" aria-labelledby="lib-h">
      <h2 id="lib-h">Patches</h2>
      <p class="hint">Pick a Mode in a patch's menu, or drag the patch onto a slot. Drag a slot back here, or use its &times;, to empty it. Select a patch or a slot to read and rate it.</p>
      <div class="filters" role="group" aria-label="Show">
        <button class="btn small" type="button" data-filter="rate">To rate<span></span></button>
        <button class="btn small" type="button" data-filter="picks">My picks<span></span></button>
        <button class="btn small" type="button" data-filter="all">All<span></span></button>
      </div>
      <p class="hint" id="empty" hidden></p>
      {tiles}
    </section>
  </section>

  <section id="chip" role="tabpanel" aria-labelledby="tab-chip" hidden>
    <p class="lede" id="chip-lede"></p>
    <div class="cards" id="chip-cards"></div>
  </section>

  <dialog class="sheet" id="sheet" aria-label="About the patch">
    <button class="close" type="button" aria-label="Close">&times;</button>
  </dialog>
</main>
<script>
const DATA = {data};
const NOTES = DATA.notes;
const TABS = ['flash', 'chip'];
const slotEls = [...document.querySelectorAll('.slot')];
const tiles = [...document.querySelectorAll('.tile')];
const library = document.getElementById('library');
const sheet = document.getElementById('sheet');
const closeBtn = sheet.querySelector('.close');
const flashBtn = document.getElementById('flash-btn');
const resetBtn = document.getElementById('reset');
const statusEl = document.getElementById('status');
const logEl = document.getElementById('log');
let chip = DATA.chip.slice(0, 8);
while (chip.length < 8) chip.push(null);
let slots = chip.slice();
let armed = null;
let busy = false;
let clipChoice = Object.keys(DATA.clips)[0];
const saveTimers = {};
const unsaved = {};  // the edited fields of each patch that the server has not saved yet

function name(key) { return DATA.patches[key] ? DATA.patches[key].name : key; }
function note(key) { return NOTES[key] || { stars: 0, note: '' }; }
// A rating is changed when the patch's code no longer matches the code it rated.
function changed(key) { const n = note(key); return n.stars > 0 && !!n.code && n.code !== DATA.code[key]; }
const FILTERS = {
  rate: key => !note(key).stars || changed(key),
  picks: key => note(key).stars >= 3 && !changed(key),
  all: () => true,
};
const EMPTY = { rate: 'Every patch has a current rating.', picks: 'No patch has 3 stars or more yet.', all: '' };
let filter = FILTERS[localStorage.getItem('filter')] ? localStorage.getItem('filter') : 'all';

// A card from the catalogue, tagged with its Mode when it is on the chip,
// and the rating and notes box under its title.
function cardEl(key) {
  const wrap = document.createElement('div');
  wrap.innerHTML = DATA.patches[key].card;
  const card = wrap.firstElementChild;
  const mode = chip.indexOf(key) + 1;
  if (mode) {
    const head = card.querySelector('.head');
    let tags = head.querySelector('.tags');
    if (!tags) { tags = document.createElement('div'); tags.className = 'tags'; head.append(tags); }
    const tag = document.createElement('span');
    tag.className = 'tag';
    tag.textContent = 'On the chip · Mode ' + mode;
    tags.prepend(tag);
  }
  const rating = ratingEl(key);
  card.querySelector('.head').after(rating);
  rating.after(listenEl(key));
  return card;
}

// A knob position from 0 to 1 as the clock hour it points at, 7:00 to 5:00.
function clock(p) {
  const h = 7 + 10 * p;
  if (Math.abs(h - 12) < 0.01) return 'noon';
  const hour = Math.floor(h);
  return ((hour - 1) % 12 + 1) + ':' + String(Math.round((h - hour) * 60)).padStart(2, '0');
}

function stopAudio() { document.querySelectorAll('audio').forEach(a => a.pause()); }

// Plays the chosen clip through the patch. The server renders it with the
// simulator, which takes about as long as the clip. Mix is applied after the
// patch, so a Mix change on the same settings plays at once.
function listenEl(key) {
  const box = document.createElement('div');
  box.className = 'listen';
  const head = document.createElement('span');
  head.className = 'label';
  head.textContent = 'Listen in the simulator';
  const row = document.createElement('div');
  row.className = 'listen-row';
  const menu = document.createElement('select');
  menu.setAttribute('aria-label', 'Clip for ' + name(key));
  Object.entries(DATA.clips).forEach(([id, label]) => menu.add(new Option(label, id)));
  menu.value = clipChoice;
  menu.addEventListener('change', () => { clipChoice = menu.value; });
  row.append(menu);
  const knobs = document.createElement('div');
  knobs.className = 'knobs';
  const inputs = ['Rate', 'X', 'Amount', 'Mix'].map(label => {
    const wrap = document.createElement('label');
    const input = document.createElement('input');
    input.type = 'range';
    input.min = 0;
    input.max = 1;
    input.step = 0.05;
    const out = document.createElement('output');
    input.addEventListener('input', () => { out.textContent = clock(Number(input.value)); });
    wrap.append(label, input, out);
    knobs.append(wrap);
    return input;
  });
  function set(values) {
    inputs.forEach((input, i) => { input.value = values[i]; input.dispatchEvent(new Event('input')); });
  }
  DATA.patches[key].presets.forEach(([label, ...values]) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn small';
    b.textContent = label;
    b.addEventListener('click', () => set(values));
    row.append(b);
  });
  set(DATA.patches[key].presets[0].slice(1));
  const play = document.createElement('button');
  play.type = 'button';
  play.className = 'btn primary small';
  play.textContent = 'Play';
  const msg = document.createElement('span');
  msg.className = 'saved';
  msg.setAttribute('aria-live', 'polite');
  const audio = document.createElement('audio');
  audio.controls = true;
  audio.hidden = true;
  play.addEventListener('click', async () => {
    play.disabled = true;
    msg.textContent = 'Rendering. This takes about as long as the clip.';
    try {
      const r = await fetch('/listen', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key, clip: menu.value, knobs: inputs.map(i => Number(i.value)) }) });
      if (r.headers.get('Content-Type') === 'audio/wav') {
        const wav = await r.blob();
        if (!box.offsetParent) return;  // the card was closed during the render
        if (audio.src) URL.revokeObjectURL(audio.src);
        audio.src = URL.createObjectURL(wav);
        audio.hidden = false;
        stopAudio();
        audio.play();
        msg.textContent = '';
      } else {
        msg.textContent = (await r.json()).message;
      }
    } catch (err) {
      msg.textContent = 'The flasher is not running. Start it again with make gui.';
    }
    play.disabled = false;
  });
  const go = document.createElement('div');
  go.className = 'listen-row';
  go.append(play, msg);
  box.append(head, row, knobs, go, audio);
  return box;
}

function ratingEl(key) {
  const box = document.createElement('div');
  box.className = 'rating';
  box.dataset.key = key;
  const stars = document.createElement('div');
  stars.className = 'stars';
  stars.setAttribute('role', 'radiogroup');
  stars.setAttribute('aria-label', 'Rating for ' + name(key));
  for (let n = 1; n <= 5; n++) {
    const star = document.createElement('button');
    star.type = 'button';
    star.className = 'star';
    star.dataset.n = n;
    star.textContent = '\\u2605';
    star.setAttribute('role', 'radio');
    star.setAttribute('aria-label', n + (n === 1 ? ' star' : ' stars'));
    star.addEventListener('click', () => rate(key, n));
    stars.append(star);
  }
  const text = document.createElement('textarea');
  text.rows = 2;
  text.maxLength = 2000;
  text.placeholder = 'Notes';
  text.setAttribute('aria-label', 'Notes on ' + name(key));
  text.value = note(key).note;
  text.addEventListener('input', () => {
    NOTES[key] = { ...note(key), note: text.value };
    save(key, 600, { note: text.value });
  });
  const stale = document.createElement('p');
  stale.className = 'stale-note';
  stale.textContent = 'Changed since you rated it. Rate it again.';
  const saved = document.createElement('span');
  saved.className = 'saved';
  saved.setAttribute('aria-live', 'polite');
  box.append(stale, stars, text, saved);
  paintStars(box, key);
  return box;
}

function paintStars(box, key) {
  const stars = note(key).stars;
  box.querySelector('.stale-note').hidden = !changed(key);
  box.querySelectorAll('.star').forEach(b => {
    const n = Number(b.dataset.n);
    b.classList.toggle('on', n <= stars);
    b.setAttribute('aria-checked', String(n === stars));
  });
}

// Selecting the rating a patch already has clears it, unless the rating is
// changed since rated: then the same rating confirms it for the new code.
function rate(key, n) {
  const stars = note(key).stars === n && !changed(key) ? 0 : n;
  const rated = stars ? { stars, code: DATA.flashed[key] || DATA.code[key] } : { stars };
  NOTES[key] = { note: note(key).note, ...rated };
  document.querySelectorAll('.rating[data-key="' + key + '"]').forEach(box => paintStars(box, key));
  renderTiles();
  save(key, 0, rated);
}

function save(key, delay, fields) {
  unsaved[key] = { ...unsaved[key], ...fields };
  clearTimeout(saveTimers[key]);
  saveTimers[key] = setTimeout(async () => {
    const sent = unsaved[key];
    delete unsaved[key];
    let text;
    try {
      const r = await fetch('/notes', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key, ...sent }) });
      text = (await r.json()).message;
    } catch (err) {
      unsaved[key] = { ...sent, ...unsaved[key] };
      text = 'Not saved: the flasher is not running.';
    }
    document.querySelectorAll('.rating[data-key="' + key + '"] .saved').forEach(s => { s.textContent = text; });
  }, delay);
}

// Frees the clips of the cards in el, which are about to be replaced.
function dropClips(el) { el.querySelectorAll('audio[src]').forEach(a => URL.revokeObjectURL(a.src)); }

function showTab(tab) {
  if (!TABS.includes(tab)) tab = 'flash';
  stopAudio();
  TABS.forEach(t => {
    document.getElementById(t).hidden = t !== tab;
    document.getElementById('tab-' + t).setAttribute('aria-selected', String(t === tab));
  });
  if (tab === 'chip') {
    const keys = chip.filter(Boolean);
    document.getElementById('chip-lede').textContent = keys.length
      ? 'The eight patches last flashed from this site, in Mode order.'
      : 'Nothing has been flashed from this site yet.';
    const cards = document.getElementById('chip-cards');
    dropClips(cards);
    cards.replaceChildren(...keys.map(cardEl));
  }
  history.replaceState(null, '', '#' + tab);
}

// A patch's card opens over the page, so a long card scrolls on its own.
function show(key) {
  stopAudio();
  dropClips(sheet);
  sheet.replaceChildren(closeBtn, cardEl(key));
  sheet.showModal();
  sheet.scrollTop = 0;
}

function disarm() {
  clearTimeout(armed);
  armed = null;
  flashBtn.classList.remove('armed');
  flashBtn.textContent = 'Flash chip';
}

// Each Mode in a patch's menu names the patch in that slot now.
function renderTiles() {
  const labels = slots.map((k, i) => (i + 1) + ' - ' + (k ? name(k) : 'Empty'));
  tiles.forEach(t => {
    const key = t.dataset.key;
    const i = slots.indexOf(key);
    const stars = note(key).stars;
    const menu = t.querySelector('select');
    labels.forEach((label, j) => { menu.options[j + 1].textContent = label; });
    t.classList.toggle('on', i >= 0);
    menu.value = i >= 0 ? String(i) : '';
    t.querySelector('.rate').textContent = '\\u2605'.repeat(stars);
    t.querySelector('.rate').setAttribute('aria-label', !stars ? '' : stars + ' of 5 stars' + (changed(key) ? ', changed since rated' : ''));
    t.classList.toggle('stale', changed(key));
    t.hidden = !FILTERS[filter](key);
  });
  document.querySelectorAll('.shelf').forEach(s => { s.hidden = !s.querySelector('.tile:not([hidden])'); });
  document.querySelectorAll('[data-filter]').forEach(b => {
    b.setAttribute('aria-pressed', String(b.dataset.filter === filter));
    b.querySelector('span').textContent = tiles.filter(t => FILTERS[b.dataset.filter](t.dataset.key)).length;
  });
  const empty = document.getElementById('empty');
  empty.textContent = EMPTY[filter];
  empty.hidden = tiles.some(t => !t.hidden);
}

function render() {
  slotEls.forEach((el, i) => {
    const key = slots[i];
    el.classList.toggle('filled', !!key);
    el.classList.toggle('changed', key !== chip[i]);
    el.draggable = !!key;
    el.querySelector('.slot-name').textContent = key ? name(key) : '';
    el.querySelector('.slot-kind').textContent = key ? DATA.patches[key].kind : 'Drop a patch here';
    el.setAttribute('aria-label', 'Mode ' + (i + 1) + ': ' + (key ? name(key) : 'empty'));
  });
  renderTiles();
  flashBtn.disabled = busy || !slots.every(Boolean);
  resetBtn.disabled = busy || slots.every((key, i) => key === chip[i]);
  disarm();
}

// A patch already in another slot swaps places with the one it replaces.
function place(i, key) {
  const j = slots.indexOf(key);
  if (j >= 0) slots[j] = slots[i];
  slots[i] = key;
  render();
}

function status(text, kind) {
  statusEl.textContent = text;
  statusEl.className = 'status ' + (kind || '');
}

function dragged(e) {
  const [kind, value] = e.dataTransfer.getData('text/plain').split(':');
  return { kind, value };
}

document.querySelectorAll('[role="tab"]').forEach(b => b.addEventListener('click', () => showTab(b.getAttribute('aria-controls'))));

tiles.forEach(t => {
  const key = t.dataset.key;
  const pick = t.querySelector('.pick');
  pick.addEventListener('dragstart', e => {
    e.dataTransfer.setData('text/plain', 'tile:' + key);
    e.dataTransfer.effectAllowed = 'move';
  });
  pick.addEventListener('click', () => show(key));
  t.querySelector('select').addEventListener('change', e => {
    if (e.target.value) return place(Number(e.target.value), key);
    slots[slots.indexOf(key)] = null;
    render();
  });
});

slotEls.forEach((el, i) => {
  el.addEventListener('dragstart', e => {
    if (!slots[i]) return e.preventDefault();
    e.dataTransfer.setData('text/plain', 'slot:' + i);
    e.dataTransfer.effectAllowed = 'move';
  });
  el.addEventListener('dragover', e => { e.preventDefault(); el.classList.add('over'); });
  el.addEventListener('dragleave', () => el.classList.remove('over'));
  el.addEventListener('drop', e => {
    e.preventDefault();
    e.stopPropagation();
    el.classList.remove('over');
    const d = dragged(e);
    if (d.kind === 'tile') place(i, d.value);
    if (d.kind === 'slot') {
      const j = Number(d.value);
      [slots[i], slots[j]] = [slots[j], slots[i]];
      render();
    }
  });
  el.addEventListener('click', e => {
    if (e.target.closest('.clear')) return;
    if (slots[i]) show(slots[i]);
  });
  el.addEventListener('keydown', e => {
    if (e.target !== el || (e.key !== 'Enter' && e.key !== ' ')) return;
    e.preventDefault();
    el.click();
  });
  el.querySelector('.clear').addEventListener('click', () => { slots[i] = null; render(); });
});

library.addEventListener('dragover', e => { e.preventDefault(); library.classList.add('over'); });
library.addEventListener('dragleave', e => { if (!library.contains(e.relatedTarget)) library.classList.remove('over'); });
library.addEventListener('drop', e => {
  e.preventDefault();
  library.classList.remove('over');
  const d = dragged(e);
  if (d.kind === 'slot') { slots[Number(d.value)] = null; render(); }
});

closeBtn.addEventListener('click', () => sheet.close());
sheet.addEventListener('close', stopAudio);
sheet.addEventListener('click', e => { if (e.target === sheet) sheet.close(); });

document.querySelectorAll('[data-filter]').forEach(b => b.addEventListener('click', () => {
  filter = b.dataset.filter;
  localStorage.setItem('filter', filter);
  renderTiles();
}));

resetBtn.addEventListener('click', () => { slots = chip.slice(); status(''); render(); });

DATA.banks.forEach(([title, keys]) => {
  const b = document.createElement('button');
  b.type = 'button';
  b.className = 'btn';
  b.textContent = 'Load ' + title;
  b.addEventListener('click', () => { slots = keys.slice(); status(''); render(); });
  document.getElementById('bank-buttons').append(b);
});

flashBtn.addEventListener('click', async () => {
  if (!armed) {
    flashBtn.classList.add('armed');
    flashBtn.textContent = 'Click again to flash';
    armed = setTimeout(disarm, 5000);
    return;
  }
  busy = true;
  const sent = slots.slice();
  render();
  status('Flashing. Leave the programmer plugged in.');
  logEl.hidden = true;
  try {
    const r = await fetch('/flash', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ patches: sent }) });
    const res = await r.json();
    if (res.ok) {
      chip = sent;
      DATA.flashed = res.flashed;
      Object.assign(DATA.code, res.flashed);
      if (!document.getElementById('chip').hidden) showTab('chip');
    }
    status(res.message, res.ok ? 'ok' : 'err');
    logEl.textContent = res.log.join('\\n');
    logEl.hidden = !res.log.length;
  } catch (err) {
    status('The flasher is not running. Start it again with make gui.', 'err');
  }
  busy = false;
  render();
});

render();
showTab(location.hash.slice(1));
</script>
</body>
</html>
'''


def main():
    os.chdir(ROOT)
    page()  # a broken bank file stops the flasher here, with its name
    server = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    url = 'http://localhost:%d/' % PORT
    print('The Arachnid site is running at %s. Stop it with Ctrl-C.' % url)
    if '--no-browser' not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
