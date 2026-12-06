//! The scene: objects, each a base mesh with live modifiers (booleans by
//! other objects, then one bevel), evaluated into the mesh on screen.
//!
//! The modifiers name what they act on by face ids (an edge is the pair of
//! ids of its two faces), so moving a boolean's tool or changing the base
//! evaluates again and the bevel still finds its edges: the ids are what
//! Maya's and Max's cores lose (Romain, 3 Dec.: "il est incapable d'avoir
//! des modifieurs ou de maintenir l'historique des ID").

use crate::bevel::{bevel, BevelOptions};
use crate::history::{band, EditMod, Made};
use crate::mesh::{ekey, Mesh};
use crate::{boolean, Op};
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct BoolMod {
    pub op: Op,
    pub tool: u32,
    pub on: bool,
    /// Snap close points (Romain, 4 Dec.): the part's points nearer than
    /// this fraction of the tool's spacing are snapped onto the tool's
    /// (`crate::boolean::snap_to_tool`); 0 = off (files of before).
    #[serde(default)]
    pub snap: f64,
    /// Its step's key: the band its new face ids come from (0: none,
    /// files of before).
    #[serde(default)]
    pub key: u32,
}

/// What a new boolean's Snap starts at.
pub const SNAP: f64 = 0.5;

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct BevelMod {
    /// Each edge as the ids of its two faces (low, high).
    pub edges: Vec<(u32, u32)>,
    pub opt: BevelOptions,
    /// How many of the object's booleans were there when it was made: it
    /// is applied after those and before the others (the history's order,
    /// Maya's: a box rounded then holed is cut through its rounds, not
    /// rounded again round the hole). None (files of before): before them
    /// all when all its edges are the base's own, else after them all.
    #[serde(default)]
    pub at: Option<usize>,
    /// The boolean (its tool object) whose seam the bevel takes by rule,
    /// with `mode` (Romain, 4 Dec.: the bevel follows the boolean moved).
    #[serde(default)]
    pub seam: Option<u32>,
    #[serde(default)]
    pub mode: SeamMode,
    /// Local: the seam's edges bevelled when last let go (segments, world
    /// mm); None: all of the seam (taken at the next release).
    #[serde(default)]
    pub near: Option<Vec<[[f64; 3]; 2]>>,
    /// Its step's key (see `BoolMod::key`).
    #[serde(default)]
    pub key: u32,
    /// Off: left out of the evaluation (kept in the history).
    #[serde(default = "yes")]
    pub on: bool,
}

/// How a bevel takes a boolean's seam.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub enum SeamMode {
    /// Its own edges only, named by their faces (as before).
    #[default]
    Edges,
    /// The whole seam, read again at every evaluation.
    Follow,
    /// The seam's edges near where they were when last let go.
    Local,
}

/// Local: how far a seam edge may move and stay bevelled, in the tool's
/// half size (its bounds' smallest half extent).
pub const LOCAL_REACH: f64 = 0.5;

impl BevelMod {
    /// Where it goes among the booleans (see `at`).
    pub fn place(&self, base: &Mesh, bools: usize) -> usize {
        match self.at {
            Some(n) => n.min(bools),
            None => {
                let own: HashSet<(u32, u32)> = pairs_of_edges(base, &base.edges()).into_iter().collect();
                if self.edges.iter().all(|p| own.contains(p)) {
                    0
                } else {
                    bools
                }
            }
        }
    }
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Object {
    pub id: u32,
    pub name: String,
    pub base: Mesh,
    #[serde(default)]
    pub bools: Vec<BoolMod>,
    /// Bevels one after another, each on what the one before made.
    #[serde(default)]
    pub bevels: Vec<BevelMod>,
    #[serde(default = "yes")]
    pub visible: bool,
    /// A boolean's tool: drawn as a wire, the object it cuts.
    #[serde(default)]
    pub tool_of: Option<u32>,
    /// Component edits after the modifiers (the dynamic history).
    #[serde(default)]
    pub edits: Vec<EditMod>,
    /// The next step's key.
    #[serde(default)]
    pub next_key: u32,
    /// The history's marker: the steps after the first `n` are left out
    /// (kept); None: all of them (the Sub Outliner's "Back to here").
    #[serde(default)]
    pub marker: Option<usize>,
}

/// A step of an object's history, in order (`Object::steps`).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Step {
    Bool(usize),
    Bevel(usize),
    Edit(usize),
}

impl Object {
    /// A key for a new step: past every key given and the base's ids.
    pub fn new_key(&mut self) -> u32 {
        let used = self.bools.iter().map(|b| b.key).chain(self.bevels.iter().map(|b| b.key)).chain(self.edits.iter().map(|e| e.key)).max().unwrap_or(0);
        let k = self.next_key.max(used + 1).max((self.base.next_id >> crate::history::BAND) + 1).max(1);
        self.next_key = k + 1;
        k
    }

    /// Its steps in the history's order: at each boolean's place the
    /// bevels and edits made there (an edit before the bevels made after
    /// it), then the boolean.
    pub fn steps(&self) -> Vec<Step> {
        let nb = self.bools.len();
        let places: Vec<usize> = self.bevels.iter().map(|b| b.place(&self.base, nb)).collect();
        let mut out = Vec::new();
        for step in 0..=nb {
            // (time, kind, index): an edit made with k bevels there goes
            // before bevel k
            let mut here: Vec<(usize, u8, usize)> = Vec::new();
            for (k, _) in self.bevels.iter().enumerate().filter(|(k, _)| places[*k] == step) {
                here.push((k, 1, k));
            }
            for (i, e) in self.edits.iter().enumerate() {
                if e.at.0.min(nb) == step {
                    here.push((e.at.1.min(self.bevels.len()), 0, i));
                }
            }
            here.sort_unstable();
            for (_, kind, i) in here {
                out.push(if kind == 1 { Step::Bevel(i) } else { Step::Edit(i) });
            }
            if step < nb {
                out.push(Step::Bool(step));
            }
        }
        out
    }

    /// A step's name in the history.
    pub fn step_name(&self, s: Step) -> String {
        match s {
            Step::Bool(i) => self.bools.get(i).map(|b| format!("{:?}", b.op)).unwrap_or_default(),
            Step::Bevel(k) => self.bevels.get(k).map(|b| if b.opt.chamfer { "Chamfer" } else { "Bevel" }).unwrap_or_default().to_string(),
            Step::Edit(i) => self.edits.get(i).map(|e| e.op.name()).unwrap_or_default().to_string(),
        }
    }

    pub fn step_on(&self, s: Step) -> bool {
        match s {
            Step::Bool(i) => self.bools.get(i).map(|b| b.on).unwrap_or(false),
            Step::Bevel(k) => self.bevels.get(k).map(|b| b.on).unwrap_or(false),
            Step::Edit(i) => self.edits.get(i).map(|e| e.on).unwrap_or(false),
        }
    }

    pub fn set_step_on(&mut self, s: Step, on: bool) {
        match s {
            Step::Bool(i) => {
                if let Some(b) = self.bools.get_mut(i) {
                    b.on = on
                }
            }
            Step::Bevel(k) => {
                if let Some(b) = self.bevels.get_mut(k) {
                    b.on = on
                }
            }
            Step::Edit(i) => {
                if let Some(e) = self.edits.get_mut(i) {
                    e.on = on
                }
            }
        }
    }

    /// A component step added: at the end of the history, or with the
    /// marker back, at the marker (the steps left out stay after it, as an
    /// operation made in the NURBS tab with its element's marker back).
    /// `edits` is kept in the history's order. Returns its key.
    pub fn add_edit(&mut self, op: crate::history::EditOp) -> u32 {
        let key = self.new_key();
        let order = self.steps();
        let nb = self.bools.len();
        let (at, idx) = match self.marker {
            Some(m) if m < order.len() => {
                let at = if m == 0 {
                    (0, 0)
                } else {
                    match order[m - 1] {
                        Step::Edit(j) => self.edits[j].at,
                        Step::Bevel(k) => (self.bevels[k].place(&self.base, nb), k + 1),
                        Step::Bool(i) => (i + 1, 0),
                    }
                };
                let idx = order[..m].iter().filter(|s| matches!(s, Step::Edit(_))).count();
                self.marker = Some(m + 1);
                (at, idx)
            }
            _ => {
                self.marker = None;
                ((nb, self.bevels.len()), self.edits.len())
            }
        };
        self.edits.insert(idx, EditMod { key, op, on: true, at });
        key
    }

    /// A component step put just before the edit at `idx` of `edits`,
    /// made where that one is in the history (an edit on an Array's copy
    /// goes before the Array: made on the source, every copy following).
    pub fn add_edit_before(&mut self, op: crate::history::EditOp, idx: usize) -> u32 {
        if idx >= self.edits.len() {
            return self.add_edit(op);
        }
        let key = self.new_key();
        let at = self.edits[idx].at;
        if let Some(mk) = self.marker {
            let order = self.steps();
            if order.iter().position(|&s| s == Step::Edit(idx)).map(|p| p < mk).unwrap_or(false) {
                self.marker = Some(mk + 1);
            }
        }
        self.edits.insert(idx, EditMod { key, op, on: true, at });
        key
    }

    /// The edit of this key (its place in `edits`).
    pub fn edit_at(&self, key: u32) -> Option<usize> {
        self.edits.iter().position(|e| e.key == key)
    }

    /// A step taken out of the history: the steps after it keep their
    /// places (a bevel's `at`, an edit's `at`, the marker).
    pub fn remove_step(&mut self, s: Step) {
        let order = self.steps();
        let pos = order.iter().position(|&x| x == s);
        match s {
            Step::Bool(i) => {
                if i >= self.bools.len() {
                    return;
                }
                self.bools.remove(i);
                for bv in &mut self.bevels {
                    if let Some(n) = bv.at.as_mut() {
                        if *n > i {
                            *n -= 1;
                        }
                    }
                }
                for e in &mut self.edits {
                    if e.at.0 > i {
                        e.at.0 -= 1;
                    }
                }
            }
            Step::Bevel(k) => {
                if k >= self.bevels.len() {
                    return;
                }
                self.bevels.remove(k);
                for e in &mut self.edits {
                    if e.at.1 > k {
                        e.at.1 -= 1;
                    }
                }
            }
            Step::Edit(i) => {
                if i < self.edits.len() {
                    self.edits.remove(i);
                }
            }
        }
        if let (Some(m), Some(p)) = (self.marker, pos) {
            if p < m {
                self.marker = Some(m - 1);
            }
        }
    }

    /// A boolean whose tool is gone taken out (its place kept for the
    /// steps after it, as `remove_step`).
    pub fn drop_tools(&mut self, gone: &dyn Fn(u32) -> bool) {
        while let Some(i) = self.bools.iter().position(|b| gone(b.tool)) {
            self.remove_step(Step::Bool(i));
        }
    }

    /// The whole object moved, turned or scaled (`f` a point, `lin` a
    /// way): its base and the places its steps name.
    pub fn transform(&mut self, f: &dyn Fn(glam::DVec3) -> glam::DVec3, lin: glam::DMat3) {
        for q in &mut self.base.pos {
            *q = f(*q);
        }
        for e in &mut self.edits {
            e.op.transform(f, lin);
        }
        for b in &mut self.bevels {
            if let Some(near) = &mut b.near {
                for s in near.iter_mut() {
                    for p in s.iter_mut() {
                        *p = f(glam::DVec3::from_array(*p)).to_array();
                    }
                }
            }
        }
    }

    /// The edits (and modifiers) on: whether this object has any history.
    pub fn has_history(&self) -> bool {
        !self.bools.is_empty() || !self.bevels.is_empty() || !self.edits.is_empty()
    }

    /// The last bevel (the one the middle button and the window change).
    pub fn bevel(&self) -> Option<&BevelMod> {
        self.bevels.last()
    }

    pub fn bevel_mut(&mut self) -> Option<&mut BevelMod> {
        self.bevels.last_mut()
    }

    /// Its clay colour (sRGB 0..1); a cutter is drawn as a wire.
    pub fn colour(&self) -> [f32; 3] {
        [0.50, 0.50, 0.49]
    }
}

fn yes() -> bool {
    true
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct Scene {
    pub objects: Vec<Object>,
    pub next_obj: u32,
}

/// An object as evaluated: its mesh, and what went wrong.
#[derive(Clone, Debug, Default)]
pub struct Eval {
    pub mesh: Mesh,
    pub error: Option<String>,
    /// The bevel's width made (clamped) when it has one.
    pub bevel_made: Option<(f64, bool)>,
    /// Edges the bevels left sharp (where no width works).
    pub left_sharp: usize,
    /// Each face id's object: the object's own, or the boolean's tool it
    /// came from (faces a bevel made are not listed).
    pub origin: HashMap<u32, u32>,
    /// Each bevel taking a seam: the seam edges it bevelled (segments).
    pub seam_used: HashMap<usize, Vec<[[f64; 3]; 2]>>,
    /// Each face a bevel made (by its id): that bevel's place in the
    /// object's list (the faces still there in the result only).
    pub bevel_of: HashMap<u32, usize>,
    /// Each bevel's width made (clamped), by its place in the list.
    pub made_at: HashMap<usize, (f64, bool)>,
    /// Each edit made (by its key): what it made, in the mesh it gave.
    pub edit_made: HashMap<u32, Made>,
    /// Each step that failed (left out, the steps after it made on what
    /// was there): the step and why.
    pub failed: Vec<(Step, String)>,
    /// The mesh before the last step when that step is an edit (a change
    /// of that edit alone makes it again from there: a drag is quick).
    pub pre_last: Option<std::sync::Arc<Mesh>>,
    /// The tools' faces by id (the booleans'), for the steps after.
    pub tool_faces: HashMap<u32, u32>,
    /// Each face a boolean's tool brought whose tool made it by a bevel
    /// (a shared bevel): that tool object and its bevel's place.
    pub shared_bevel: HashMap<u32, (u32, usize)>,
    pub ms: f64,
}

impl Scene {
    pub fn add(&mut self, name: &str, base: Mesh) -> u32 {
        self.next_obj = self.next_obj.max(1);
        let id = self.next_obj;
        self.next_obj += 1;
        let n = self.objects.iter().filter(|o| o.name.starts_with(name)).count();
        let name = if n == 0 { name.to_string() } else { format!("{name} {}", n + 1) };
        self.objects.push(Object { id, name, base, bools: vec![], bevels: vec![], visible: true, tool_of: None, edits: vec![], next_key: 0, marker: None });
        id
    }

    pub fn get(&self, id: u32) -> Option<&Object> {
        self.objects.iter().find(|o| o.id == id)
    }

    pub fn get_mut(&mut self, id: u32) -> Option<&mut Object> {
        self.objects.iter_mut().find(|o| o.id == id)
    }

    /// Every object evaluated (tools first, as their users need them).
    pub fn evaluate(&self) -> HashMap<u32, Eval> {
        self.evaluate_after(None)
    }

    /// The same, an object that did not change since `prev` (nor any of
    /// its tools) keeping what it gave then: a drag evaluates what it
    /// moves, not the whole scene.
    pub fn evaluate_after(&self, prev: Option<(&Scene, &HashMap<u32, Eval>)>) -> HashMap<u32, Eval> {
        let mut out: HashMap<u32, Eval> = HashMap::new();
        let mut kept: HashSet<u32> = HashSet::new();
        let mut guard = 0;
        while out.len() < self.objects.len() && guard < self.objects.len() + 2 {
            guard += 1;
            for o in &self.objects {
                if out.contains_key(&o.id) {
                    continue;
                }
                // its tools done (or missing, or a loop: then left out)
                let ready = o.bools.iter().all(|b| out.contains_key(&b.tool) || self.get(b.tool).is_none() || b.tool == o.id);
                if !ready && guard <= self.objects.len() {
                    continue;
                }
                if let Some((ps, pe)) = prev {
                    let same = ps.get(o.id).is_some_and(|po| po == o) && o.bools.iter().all(|b| kept.contains(&b.tool) || (self.get(b.tool).is_none() && ps.get(b.tool).is_none()));
                    if let (true, Some(e)) = (same, pe.get(&o.id)) {
                        out.insert(o.id, e.clone());
                        kept.insert(o.id);
                        continue;
                    }
                    // only its last edit changed: made again from the mesh before it
                    let tools_kept = o.bools.iter().all(|b| kept.contains(&b.tool) || (self.get(b.tool).is_none() && ps.get(b.tool).is_none()));
                    if let (true, Some(po), Some(e)) = (tools_kept, ps.get(o.id), pe.get(&o.id)) {
                        if let Some(x) = self.eval_last(o, po, e) {
                            out.insert(o.id, x);
                            continue;
                        }
                    }
                }
                let e = self.eval_one(o, &out);
                out.insert(o.id, e);
            }
        }
        out
    }

    fn eval_one(&self, o: &Object, done: &HashMap<u32, Eval>) -> Eval {
        let t0 = std::time::Instant::now();
        let mut m = o.base.clone();
        let mut error = None;
        let mut failed: Vec<(Step, String)> = Vec::new();
        let mut tool_faces: HashMap<u32, u32> = HashMap::new();
        let mut bevel_made = None;
        let mut left_sharp = 0;
        let mut seam_used = HashMap::new();
        let mut bevel_of: HashMap<u32, usize> = HashMap::new();
        let mut made_at: HashMap<usize, (f64, bool)> = HashMap::new();
        let mut shared_bevel: HashMap<u32, (u32, usize)> = HashMap::new();
        let mut edit_made: HashMap<u32, Made> = HashMap::new();
        let mut pre_last = None;
        // the last boolean's result before its snap
        let mut unsnapped: Option<Mesh> = None;
        let steps = o.steps();
        let upto = o.marker.unwrap_or(steps.len()).min(steps.len());
        let in_band = |m: &mut Mesh, key: u32| {
            m.next_id = m.next_id.max(band(key));
        };
        for (si, &st) in steps.iter().enumerate().take(upto) {
            match st {
                Step::Bevel(k) => {
                    let bm = &o.bevels[k];
                    if !bm.on {
                        continue;
                    }
                    in_band(&mut m, bm.key);
                    let name = if o.bevels.len() > 1 { format!("bevel {}", k + 1) } else { "bevel".to_string() };
                    let rule = bm.mode != SeamMode::Edges && bm.seam.is_some();
                    // the edges asked on a mesh: its own, and the seam's when it follows one
                    let edges_on = |m: &Mesh| -> (Vec<(u32, u32)>, Option<Vec<[[f64; 3]; 2]>>) {
                        let mut edges = edges_of_pairs(m, &bm.edges);
                        let mut used = None;
                        if let (true, Some(tool)) = (rule, bm.seam) {
                            let mut seam = seam_edges(m, &tool_faces, tool);
                            // its own edges on the seam are the rule's to take
                            let all: HashSet<(u32, u32)> = seam.iter().map(|&(a, b)| ekey(a, b)).collect();
                            edges.retain(|&(a, b)| !all.contains(&ekey(a, b)));
                            if bm.mode == SeamMode::Local {
                                if let Some(near) = &bm.near {
                                    let half = done.get(&tool).and_then(|t| t.mesh.bounds()).map(|(l, h)| {
                                        let e = (h - l) * 0.5;
                                        e.x.min(e.y).min(e.z)
                                    });
                                    let reach = LOCAL_REACH * half.unwrap_or(1.0);
                                    seam.retain(|&(a, b)| {
                                        let c = (m.pos[a as usize] + m.pos[b as usize]) * 0.5;
                                        near.iter().any(|s| seg_dist(c, s) <= reach)
                                    });
                                }
                            }
                            used = Some(seam.iter().map(|&(a, b)| [m.pos[a as usize].to_array(), m.pos[b as usize].to_array()]).collect());
                            let have: HashSet<(u32, u32)> = edges.iter().map(|&(a, b)| ekey(a, b)).collect();
                            edges.extend(seam.into_iter().filter(|&(a, b)| !have.contains(&ekey(a, b))));
                        }
                        (edges, used)
                    };
                    let run_on = |m: &Mesh, edges: &[(u32, u32)]| std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| bevel(m, edges, bm.opt))).unwrap_or_else(|_| Err("the bevel crashed (internal error, see crash.log)".into()));
                    let (edges, used) = edges_on(&m);
                    if let Some(u) = used {
                        seam_used.insert(k, u);
                    }
                    let mut fail = None;
                    if rule && edges.is_empty() {
                        // the seam moved away: the hole is cut sharp, no error
                    } else if !edges.is_empty() {
                        let mut run = run_on(&m, &edges);
                        // the boolean's snap is kept only when the bevel after it
                        // does no worse than on the boolean as it came
                        let worse = |r: &Result<crate::bevel::BevelOut, String>| r.as_ref().map(|r| r.left_sharp).unwrap_or(usize::MAX);
                        if worse(&run) > 0 {
                            if let Some(raw) = unsnapped.take() {
                                let (e2, u2) = edges_on(&raw);
                                if !e2.is_empty() {
                                    let r2 = run_on(&raw, &e2);
                                    if worse(&r2) < worse(&run) {
                                        run = r2;
                                        if let Some(u) = u2 {
                                            seam_used.insert(k, u);
                                        }
                                    }
                                }
                            }
                        }
                        match run {
                            Ok(r) => {
                                for id in &r.new_faces {
                                    bevel_of.insert(*id, k);
                                }
                                bevel_made = Some((r.width, r.clamped));
                                made_at.insert(k, (r.width, r.clamped));
                                left_sharp += r.left_sharp;
                                m = r.mesh;
                            }
                            Err(e) => fail = Some(format!("{name}: {e}")),
                        }
                    } else {
                        fail = Some(format!("{name}: its edges are gone"));
                    }
                    if let Some(f) = fail {
                        error.get_or_insert(f.clone());
                        failed.push((st, f));
                    }
                    unsnapped = None;
                }
                Step::Bool(i) => {
                    let b = &o.bools[i];
                    if !b.on {
                        continue;
                    }
                    let Some(t) = done.get(&b.tool) else { continue };
                    in_band(&mut m, b.key);
                    let run = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| boolean(&m, &t.mesh, b.op))).unwrap_or_else(|_| Err("the boolean crashed (internal error, see crash.log)".into()));
                    match run {
                        Ok(mut r) => {
                            for id in &r.from_tool {
                                tool_faces.insert(*id, b.tool);
                            }
                            for &(new, old) in &r.tool_id {
                                let src = t.bevel_of.get(&old).map(|&k| (b.tool, k)).or_else(|| t.shared_bevel.get(&old).copied());
                                if let Some(src) = src {
                                    shared_bevel.insert(new, src);
                                }
                            }
                            unsnapped = None;
                            if b.snap > 0.0 {
                                let raw = r.mesh.clone();
                                if crate::boolean::snap_to_tool(&mut r.mesh, &t.mesh, b.snap) > 0 {
                                    unsnapped = Some(raw);
                                }
                            }
                            m = r.mesh
                        }
                        Err(e) => {
                            error.get_or_insert(e.clone());
                            failed.push((st, e));
                        }
                    }
                }
                Step::Edit(i) => {
                    let e = &o.edits[i];
                    if si + 1 == upto {
                        pre_last = Some(std::sync::Arc::new(m.clone()));
                    }
                    if !e.on {
                        continue;
                    }
                    unsnapped = None;
                    match run_edit(&m, e) {
                        Ok((x, made)) => {
                            m = x;
                            edit_made.insert(e.key, made);
                        }
                        Err(err) => failed.push((st, format!("{}: {err}", e.op.name()))),
                    }
                }
            }
        }
        let origin: HashMap<u32, u32> = m.faces.iter().map(|f| (f.id, tool_faces.get(&f.id).copied().unwrap_or(o.id))).collect();
        let ids: HashSet<u32> = m.faces.iter().map(|f| f.id).collect();
        bevel_of.retain(|id, _| ids.contains(id));
        shared_bevel.retain(|id, _| ids.contains(id) && !bevel_of.contains_key(id));
        Eval { mesh: m, error, bevel_made, left_sharp, origin, seam_used, bevel_of, made_at, shared_bevel, edit_made, failed, pre_last, tool_faces, ms: t0.elapsed().as_secs_f64() * 1000.0 }
    }

    /// Only the object's last step changed (an edit made or set again: a
    /// drag, the middle button), the rest as in `prev`: that step made
    /// again from the mesh before it.
    fn eval_last(&self, o: &Object, po: &Object, pe: &Eval) -> Option<Eval> {
        if o.marker.is_some() || po.marker.is_some() || o.id != po.id || o.bools != po.bools || o.bevels != po.bevels || o.tool_of != po.tool_of {
            return None;
        }
        let n = o.edits.len();
        if n == 0 || o.steps().last() != Some(&Step::Edit(n - 1)) {
            return None;
        }
        let from: std::sync::Arc<Mesh> = if po.edits.len() == n && o.edits[..n - 1] == po.edits[..n - 1] && o.edits[n - 1].key == po.edits[n - 1].key && po.steps().last() == Some(&Step::Edit(n - 1)) {
            pe.pre_last.clone()?
        } else if po.edits.len() + 1 == n && o.edits[..n - 1] == po.edits[..] && po.steps().last() != Some(&Step::Edit(n - 1)) {
            std::sync::Arc::new(pe.mesh.clone())
        } else {
            return None;
        };
        if o.base != po.base {
            return None;
        }
        let t0 = std::time::Instant::now();
        let e = &o.edits[n - 1];
        let mut out = pe.clone();
        out.edit_made.remove(&e.key);
        out.failed.retain(|(s, _)| *s != Step::Edit(n - 1));
        out.mesh = (*from).clone();
        if e.on {
            match run_edit(&from, e) {
                Ok((x, made)) => {
                    out.mesh = x;
                    out.edit_made.insert(e.key, made);
                }
                Err(err) => out.failed.push((Step::Edit(n - 1), format!("{}: {err}", e.op.name()))),
            }
        }
        out.pre_last = Some(from);
        out.origin = out.mesh.faces.iter().map(|f| (f.id, out.tool_faces.get(&f.id).copied().unwrap_or(o.id))).collect();
        let ids: HashSet<u32> = out.mesh.faces.iter().map(|f| f.id).collect();
        let (bo, sb) = (&mut out.bevel_of, &mut out.shared_bevel);
        bo.retain(|id, _| ids.contains(id));
        sb.retain(|id, _| ids.contains(id));
        out.ms = t0.elapsed().as_secs_f64() * 1000.0;
        Some(out)
    }

    /// The object's evaluated mesh made its base: modifiers applied, its
    /// tools taken away (Maya's Delete History).
    pub fn collapse(&mut self, id: u32, evals: &HashMap<u32, Eval>) {
        let Some(e) = evals.get(&id) else { return };
        let tools: Vec<u32> = self.get(id).map(|o| o.bools.iter().map(|b| b.tool).collect()).unwrap_or_default();
        if let Some(o) = self.get_mut(id) {
            if !o.has_history() {
                return;
            }
            o.base = e.mesh.clone();
            o.bools.clear();
            o.bevels.clear();
            o.edits.clear();
            o.marker = None;
        }
        // a tool used by nothing else goes
        for t in tools {
            let used = self.objects.iter().any(|o| o.bools.iter().any(|b| b.tool == t));
            if !used {
                self.objects.retain(|o| o.id != t);
            }
        }
    }
}

/// An edit made on a copy of `m`, its new faces' ids from its band (a
/// crash inside is an error, not the app's end).
pub fn run_edit(m: &Mesh, e: &EditMod) -> Result<(Mesh, Made), String> {
    let mut x = m.clone();
    x.next_id = x.next_id.max(band(e.key));
    let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| crate::history::apply(&mut x, &e.op))).unwrap_or_else(|_| Err("crashed (internal error, see crash.log)".into()));
    r.map(|made| (x, made))
}

/// Edges (vertex pairs) given as their faces' id pairs.
pub fn edges_of_pairs(m: &Mesh, pairs: &[(u32, u32)]) -> Vec<(u32, u32)> {
    let want: HashSet<(u32, u32)> = pairs.iter().copied().collect();
    let t = m.topo();
    let mut out = Vec::new();
    for &(a, b) in &t.edges {
        if let (Some(c), Some(d)) = (t.half.get(&(a, b)), t.half.get(&(b, a))) {
            let k = ekey(m.faces[c.face as usize].id, m.faces[d.face as usize].id);
            if want.contains(&k) {
                out.push((a, b));
            }
        }
    }
    out
}

/// The seam of a boolean: edges between a face its tool made and one it
/// did not (`tool_faces`: face id → tool).
pub fn seam_edges(m: &Mesh, tool_faces: &HashMap<u32, u32>, tool: u32) -> Vec<(u32, u32)> {
    let t = m.topo();
    let mut out = Vec::new();
    for &(a, b) in &t.edges {
        if let (Some(c), Some(d)) = (t.half.get(&(a, b)), t.half.get(&(b, a))) {
            let x = tool_faces.get(&m.faces[c.face as usize].id) == Some(&tool);
            let y = tool_faces.get(&m.faces[d.face as usize].id) == Some(&tool);
            if x != y {
                out.push((a, b));
            }
        }
    }
    out
}

fn seg_dist(p: glam::DVec3, s: &[[f64; 3]; 2]) -> f64 {
    let (a, b) = (glam::DVec3::from_array(s[0]), glam::DVec3::from_array(s[1]));
    let ab = b - a;
    let t = ((p - a).dot(ab) / ab.length_squared().max(1e-300)).clamp(0.0, 1.0);
    (a + ab * t - p).length()
}

/// Vertex-pair edges named by their faces' ids.
pub fn pairs_of_edges(m: &Mesh, edges: &[(u32, u32)]) -> Vec<(u32, u32)> {
    let t = m.topo();
    let mut out: Vec<(u32, u32)> = edges
        .iter()
        .filter_map(|&(a, b)| {
            let c = t.half.get(&(a, b))?;
            let d = t.half.get(&(b, a))?;
            Some(ekey(m.faces[c.face as usize].id, m.faces[d.face as usize].id))
        })
        .collect();
    out.sort_unstable();
    out.dedup();
    out
}
