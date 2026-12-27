// Regression test for the 3Dmol viewer cameras + local close-up.
// Extracts the REAL <script> from viewer.html and runs it with a faithful
// mock viewer whose mutating calls trigger viewChangeCallback exactly like
// 3Dmol's show() does. This catches the old bug where clearing shapes/labels
// during a tab switch overwrote the target view's camera slot.
const fs = require('fs');
const path = require('path');

const html = fs.readFileSync(path.join(__dirname, '..', 'web', 'viewer.html'), 'utf8');
const m = html.match(/<script>([\s\S]*?)<\/script>\s*<\/body>/);
if (!m) { console.error('NO SCRIPT FOUND'); process.exit(2); }
const code = m[1];

const CALLS = [];
function clone(v) { return JSON.parse(JSON.stringify(v)); }
function makeAtoms(prefix, coords, resi, resn, chain) {
  return coords.map(function (p, i) {
    return {index: prefix + i, serial: prefix + i, x: p[0], y: p[1], z: p[2],
            resi: resi || '1', resn: resn || 'ALA', chain: chain || 'A'};
  });
}
// Receptor: mostly far away + a THR212 near the ligand.
const REC = [];
for (let i = 0; i < 24; i++) {
  REC.push.apply(REC, makeAtoms(1000 + i * 10,
    [[-70 + (i % 6) * 14, -75 + Math.floor(i / 6) * 12, 15 + (i % 3) * 4]],
    String(100 + i), 'ALA', 'A'));
}
REC.push.apply(REC, makeAtoms(5000,
  [[-39.4, -64.5, -0.9], [-38.5, -65.7, -0.9], [-39.0, -62.8, 0.2], [-37.8, -66.1, 0.4]],
  '212', 'THR', 'A'));
REC.push.apply(REC, makeAtoms(5100,
  [[-36.1, -60.4, 1.5], [-35.2, -59.8, 1.9]], '382', 'ASN', 'A'));
// Ligand near (-40, -62, 1)
const LIG = makeAtoms(9000, [
  [-38.98, -62.65, 1.28], [-41.2, -61.9, 2.4], [-43.4, -61.9, 3.9],
  [-40.5, -63.0, 2.0], [-42.2, -60.8, 3.1], [-39.6, -62.1, 1.5]
], '1', 'LIG', 'L');

let labels = [];
let cylinders = 0;
let styleCalls = [];
const mockViewer = {
  WIDTH: 1600, HEIGHT: 1000,
  _cam: {pos: [0, 0, 0], rotZ: 0, quat: [0, 0, 0, 1]},
  _cb: null,
  _models: [],
  addModel(data, fmt) {
    const atoms = fmt === 'pdbqt' ? LIG : REC;
    const model = {
      _atoms: atoms,
      selectedAtoms(sel) { return this._atoms.slice(); },
      setStyle(sel, style) {
        styleCalls.push({sel: clone(sel || {}), style: clone(style || {})});
      }
    };
    this._models.push(model);
    return model;
  },
  clear() { this._models = []; },
  removeAllSurfaces() { this._show(); },
  removeAllShapes() { cylinders = 0; },
  removeAllLabels() { labels = []; this._show(); },
  addCylinder(o) { cylinders += 1; CALLS.push('addCylinder'); this._show(); },
  addLine(o) { cylinders += 1; CALLS.push('addLine'); this._show(); },
  addLabel(t, o) { labels.push(t); CALLS.push('addLabel'); this._show(); },
  setSlab(near, far) { this._slab = [near, far]; },
  setStyle() {},
  render() { this._show(); },
  setViewChangeCallback(cb) { this._cb = cb; },
  _show() { if (this._cb) this._cb(this.getView()); },
  getView() {
    const c = this._cam;
    return c.pos.concat([c.rotZ], c.quat);
  },
  setView(v) {
    this._cam = {pos: v.slice(0, 3), rotZ: v[3], quat: v.slice(4, 8)};
    CALLS.push('setView');
    this._show();
  },
  zoom(f) {
    CALLS.push('zoom:' + f);
    const CAMERA_Z = 150;
    this._cam.rotZ = CAMERA_Z - (CAMERA_Z - this._cam.rotZ) / f;
    this._show();
  },
  zoomTo(sel) {
    // Not expected to be used by the fixed code; keep a minimal equivalent.
    CALLS.push('zoomTo');
    if (sel && sel.model) { this._cam.pos = [40, 62, -1]; }
    this._show();
  },
  getCanvas() { return {toDataURL() { return 'data:image/png;base64,'; }}; }
};
global.$3Dmol = {createViewer() { return mockViewer; }};
global.window = {bridge: null};

// The script references document only inside guarded try/catch in viewportAspect.
global.document = undefined;

eval(code + '\nglobal.__S = STATE; global.__applyView = applyView; global.__load = loadStructures;' +
     '\nglobal.__getAllCameras = getAllCameras; global.__zoomIn = zoomIn;' +
     'global.__zoomOut = zoomOut; global.__resetView = resetView;');

const S = global.__S;
function distOf(cam) { return 150 - cam.view[3]; }
function same(a, b) { return JSON.stringify(a) === JSON.stringify(b); }
function fail(msg) { console.log('FAIL:', msg); process.exit(1); }

const contacts = [
  {residue: 'THR212', chain: 'A', distance: 2.87, key: 'hbond',
   ligand_xyz: [-38.98, -62.65, 1.28], protein_xyz: [-39.39, -64.53, -0.86]}
];
global.__load('PDB', 'LIG', contacts, 'overview_wire', {}, {center: [-40, -62, 1], size: [30, 30, 30]});

if (!S.camWire) fail('initial wire camera missing');
if (S.camCartoon !== null || S.camInteraction !== null) fail('non-active cameras should start null');
const wireInitial = clone(S.camWire.view);
const wireDist = distOf(S.camWire);
console.log('wire initial distance =', wireDist.toFixed(1));
if (!(wireDist > 80)) fail('overview camera unexpectedly close: ' + wireDist);

// User drags wire: rotate + shift model. 3Dmol calls viewChangeCallback on show.
mockViewer._cam = {pos: [12, -7, 3], rotZ: 70, quat: [0, 0.2, 0.1, 0.97]};
mockViewer._show();
if (!same(S.camWire.view, [12, -7, 3, 70, 0, 0.2, 0.1, 0.97])) fail('drag did not update camWire');
if (S.camCartoon !== null) fail('dragging wire wrote camCartoon');

// Switch to cartoon: programmatic removeAllSurfaces/Labels trigger show, but
// the guarded switch must NOT copy the wire camera into camCartoon.
global.__applyView('overview_cartoon');
if (!S.camCartoon) fail('camCartoon missing after switch');
const wireAfter = clone(S.camWire.view);
if (!same(wireAfter, [12, -7, 3, 70, 0, 0.2, 0.1, 0.97])) fail('switching cartoon changed camWire');
const cartoonView = mockViewer.getView();
if (same(cartoonView, wireAfter)) fail('cartoon inherited wire camera on first switch (slot leak)');
if (Math.abs(cartoonView[4]) > 1e-9) fail('cartoon should start from an unrotated fit camera');
if (!(distOf(S.camCartoon) > 80)) fail('cartoon overview camera unexpectedly close');

// Drag cartoon; wire must remain untouched.
mockViewer._cam = {pos: [5, 6, 7], rotZ: 44, quat: [0.1, 0, 0, 0.995]};
mockViewer._show();
if (!same(S.camWire.view, wireAfter)) fail('dragging cartoon changed camWire');
const cartoonDragged = clone(S.camCartoon.view);

// Back to wire: its own camera restored.
mockViewer.CALLS = [];
global.__applyView('overview_wire');
if (!same(mockViewer.getView(), wireAfter)) fail('wire camera was not restored');
if (!same(S.camCartoon.view, cartoonDragged)) fail('switching to wire changed camCartoon');

// Local view: must zoom in close to ligand + contact residue, not the whole protein.
styleCalls = [];
global.__applyView('interaction');
if (!S.camInteraction) fail('camInteraction missing');
const localDist = distOf(S.camInteraction);
console.log('local distance =', localDist.toFixed(1), 'wire =', wireDist.toFixed(1));
if (!(localDist < wireDist * 0.8)) fail('local camera is not a close-up: ' + localDist + ' vs ' + wireDist);
if (!same(S.camWire.view, wireAfter) || !same(S.camCartoon.view, cartoonDragged)) fail('first local switch changed overview cameras');
if (labels.length < 1) fail('interaction view should have labels');
if (labels[0].indexOf('THR-212') < 0) fail('label text wrong: ' + labels[0]);
if (cylinders < 1) fail('interaction view should draw a dashed contact cylinder');
if (CALLS.some(function (x) { return x === 'zoom:0.5' || x === 'zoom:2'; })) fail('local view used magic zoom factor');
const greenStyle = styleCalls.some(function (c) {
  return c.sel && c.sel.resi && c.sel.resi.indexOf('212') >= 0 &&
         c.style && c.style.stick;
});
if (!greenStyle) fail('contact residue THR212 was not styled as green sticks');
const localCylinders = cylinders;
const localLabels = labels.slice();
const localView = clone(mockViewer.getView());

// Clean local: same shared camera + same shapes/green style, only no labels.
global.__applyView('interaction_clean');
if (!same(mockViewer.getView(), localView)) fail('clean view changed local camera');
if (!same(S.camInteraction.view, localView)) fail('clean view overwrote shared camera slot');
if (labels.length !== 0) fail('clean view still has text labels');
if (cylinders !== localCylinders) fail('clean view should keep the same dashed lines');
if (!same(mockViewer.getView(), S.camInteraction.view)) fail('clean view camera does not match interaction');
if (localLabels.length < 1) fail('labelled local had no labels');

// Switching back to labelled restores labels and shares camera.
global.__applyView('interaction');
if (!same(S.camCartoon.view, cartoonDragged) || !same(S.camWire.view, wireAfter)) fail('local switch changed overview cameras');
if (labels.length < 1) fail('labels missing when returning to interaction');

// Toolbar zoom direction: zoomIn must decrease perceived distance.
const beforeIn = distOf(S.camInteraction);
global.__zoomIn();
const afterIn = distOf(S.camInteraction);
console.log('zoomIn distance', beforeIn.toFixed(1), '->', afterIn.toFixed(1));
if (!(afterIn < beforeIn)) fail('zoomIn moved farther away');
global.__zoomOut();
const afterOut = distOf(S.camInteraction);
if (!(afterOut > afterIn)) fail('zoomOut moved closer');

// Reset re-fits the active view to a close-up.
global.__resetView();
if (!(distOf(S.camInteraction) < wireDist * 0.8)) fail('resetView did not restore local close-up');

// getAllCameras returns three populated structured cameras and leaves the
// active camera in sync.
const all = global.__getAllCameras();
if (!all.camWire || !all.camCartoon || !all.camInteraction) fail('getAllCameras missing a slot');
['camWire', 'camCartoon', 'camInteraction'].forEach(function (k) {
  if (!Array.isArray(all[k].view) || all[k].view.length !== 8) fail(k + ' view malformed');
  if (!(all[k].aspect > 0) || !(all[k].fov > 0)) fail(k + ' aspect/fov malformed');
});
if (all.camWire.view[3] !== wireAfter[3]) fail('getAllCameras lost wire camera');

console.log('calls sample:', CALLS.slice(-12).join(','));
console.log('RESULT: GREEN');
