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
}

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
}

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
    /// Full quad mesh (Romain, 4 déc.): the n-gons of what the modifiers
    /// made filled with quads, last of all (`forme_poly::quad`).
    #[serde(default)]
    pub quad: bool,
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
    /// What Full quad mesh did, when on.
    pub quad: Option<forme_poly::quad::QuadReport>,
    pub ms: f64,
}

impl Scene {
    pub fn add(&mut self, name: &str, base: Mesh) -> u32 {
        self.next_obj = self.next_obj.max(1);
        let id = self.next_obj;
        self.next_obj += 1;
        let n = self.objects.iter().filter(|o| o.name.starts_with(name)).count();
        let name = if n == 0 { name.to_string() } else { format!("{name} {}", n + 1) };
        self.objects.push(Object { id, name, base, bools: vec![], bevels: vec![], visible: true, tool_of: None, quad: false });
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
        // the bevels in the history's order among the booleans
        let nb = o.bools.len();
        let places: Vec<usize> = o.bevels.iter().map(|b| b.place(&o.base, nb)).collect();
        for step in 0..=nb {
            for (k, bm) in o.bevels.iter().enumerate().filter(|(k, _)| places[*k] == step) {
                if error.is_some() {
                    break;
                }
                let edges = edges_of_pairs(&m, &bm.edges);
                let name = if o.bevels.len() > 1 { format!("bevel {}", k + 1) } else { "bevel".to_string() };
                if !edges.is_empty() {
                    let run = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| bevel(&m, &edges, bm.opt))).unwrap_or_else(|_| Err("the bevel crashed (internal error, see crash.log)".into()));
                    match run {
                        Ok(r) => {
                            bevel_made = Some((r.width, r.clamped));
                            left_sharp += r.left_sharp;
                            m = r.mesh;
                        }
                        Err(e) => error = Some(format!("{name}: {e}")),
                    }
                } else {
                    error = Some(format!("{name}: its edges are gone"));
                }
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
                Ok(r) => {
                    for id in &r.from_tool {
                        tool_faces.insert(*id, b.tool);
                    }
                    m = r.mesh
                }
                Err(e) => {
                    error = Some(e);
                    break;
                }
            }
        }
        let mut quad_report = None;
        if o.quad && error.is_none() {
            let run = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| forme_poly::quad::full_quad(&m)));
            match run {
                Ok((q, r)) => {
                    m = q;
                    quad_report = Some(r);
                }
                Err(_) => error = Some("full quad mesh crashed (internal error, see crash.log)".into()),
            }
        }
        let origin: HashMap<u32, u32> = m.faces.iter().map(|f| (f.id, tool_faces.get(&f.id).copied().unwrap_or(o.id))).collect();
        Eval { mesh: m, error, bevel_made, left_sharp, origin, quad: quad_report, ms: t0.elapsed().as_secs_f64() * 1000.0 }
    }

    /// The object's evaluated mesh made its base: modifiers applied, its
    /// tools taken away (Maya's Delete History).
    pub fn collapse(&mut self, id: u32, evals: &HashMap<u32, Eval>) {
        let Some(e) = evals.get(&id) else { return };
        let tools: Vec<u32> = self.get(id).map(|o| o.bools.iter().map(|b| b.tool).collect()).unwrap_or_default();
        if let Some(o) = self.get_mut(id) {
            if o.bools.is_empty() && o.bevels.is_empty() && !o.quad {
                return;
            }
            o.base = e.mesh.clone();
            o.bools.clear();
            o.bevels.clear();
            o.quad = false;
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
