//! The scene: objects, each a base mesh with live modifiers (booleans by
//! other objects, then one bevel), evaluated into the mesh on screen.
//!
//! The modifiers name what they act on by face ids (an edge is the pair of
//! ids of its two faces), so moving a boolean's tool or changing the base
//! evaluates again and the bevel still finds its edges: the ids are what
//! Maya's and Max's cores lose (Romain, 3 Dec.: "il est incapable d'avoir
//! des modifieurs ou de maintenir l'historique des ID").

use forme_poly::bevel::{bevel, BevelOptions};
use forme_poly::mesh::{ekey, Mesh};
use forme_poly::{boolean, Op};
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct BoolMod {
    pub op: Op,
    pub tool: u32,
    pub on: bool,
    /// Snap close points (Romain, 4 Dec.): the part's points nearer than
    /// this fraction of the tool's spacing are snapped onto the tool's
    /// (`forme_poly::boolean::snap_to_tool`); 0 = off (files of before).
    #[serde(default)]
    pub snap: f64,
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
}

impl Object {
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
        self.objects.push(Object { id, name, base, bools: vec![], bevels: vec![], visible: true, tool_of: None });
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
        let mut tool_faces: HashMap<u32, u32> = HashMap::new();
        let mut bevel_made = None;
        let mut left_sharp = 0;
        let mut seam_used = HashMap::new();
        let mut bevel_of: HashMap<u32, usize> = HashMap::new();
        let mut made_at: HashMap<usize, (f64, bool)> = HashMap::new();
        let mut shared_bevel: HashMap<u32, (u32, usize)> = HashMap::new();
        // the last boolean's result before its snap
        let mut unsnapped: Option<Mesh> = None;
        // the bevels in the history's order among the booleans
        let nb = o.bools.len();
        let places: Vec<usize> = o.bevels.iter().map(|b| b.place(&o.base, nb)).collect();
        for step in 0..=nb {
            for (k, bm) in o.bevels.iter().enumerate().filter(|(k, _)| places[*k] == step) {
                if error.is_some() {
                    break;
                }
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
                if rule && edges.is_empty() {
                    // the seam moved away: the hole is cut sharp, no error
                } else if !edges.is_empty() {
                    let mut run = run_on(&m, &edges);
                    // the boolean's snap is kept only when the bevel after it
                    // does no worse than on the boolean as it came
                    let worse = |r: &Result<forme_poly::bevel::BevelOut, String>| r.as_ref().map(|r| r.left_sharp).unwrap_or(usize::MAX);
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
                        Err(e) => error = Some(format!("{name}: {e}")),
                    }
                } else {
                    error = Some(format!("{name}: its edges are gone"));
                }
                unsnapped = None;
            }
            if error.is_some() || step == nb {
                break;
            }
            let b = &o.bools[step];
            if !b.on {
                continue;
            }
            let Some(t) = done.get(&b.tool) else { continue };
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
                        if forme_poly::boolean::snap_to_tool(&mut r.mesh, &t.mesh, b.snap) > 0 {
                            unsnapped = Some(raw);
                        }
                    }
                    m = r.mesh
                }
                Err(e) => {
                    error = Some(e);
                    break;
                }
            }
        }
        let origin: HashMap<u32, u32> = m.faces.iter().map(|f| (f.id, tool_faces.get(&f.id).copied().unwrap_or(o.id))).collect();
        let ids: HashSet<u32> = m.faces.iter().map(|f| f.id).collect();
        bevel_of.retain(|id, _| ids.contains(id));
        shared_bevel.retain(|id, _| ids.contains(id) && !bevel_of.contains_key(id));
        Eval { mesh: m, error, bevel_made, left_sharp, origin, seam_used, bevel_of, made_at, shared_bevel, ms: t0.elapsed().as_secs_f64() * 1000.0 }
    }

    /// The object's evaluated mesh made its base: modifiers applied, its
    /// tools taken away (Maya's Delete History).
    pub fn collapse(&mut self, id: u32, evals: &HashMap<u32, Eval>) {
        let Some(e) = evals.get(&id) else { return };
        let tools: Vec<u32> = self.get(id).map(|o| o.bools.iter().map(|b| b.tool).collect()).unwrap_or_default();
        if let Some(o) = self.get_mut(id) {
            if o.bools.is_empty() && o.bevels.is_empty() {
                return;
            }
            o.base = e.mesh.clone();
            o.bools.clear();
            o.bevels.clear();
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
